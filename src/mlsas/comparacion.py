"""Paso 8: ¿conviene cambiar el modelo en producción por el nuevo?

Los dos se miden en los mismos períodos y casos, y ninguno vio esos períodos:

- Si ya pasaron períodos desde que se entrenó el campeón, compite **tal como está**. Eso mide
  lo que de verdad se ganaría al cambiarlo.
- Si no han pasado, se vuelve a entrenar su receta en cada corte y se comparan las recetas.

La diferencia se pone a prueba de dos maneras, y cuenta la más exigente:

- con otras mezclas de los mismos casos (remuestreo): si el nuevo gana sólo por unos pocos
  clientes o productos, la certeza baja;
- entre cortes: si gana mucho en un período y pierde en los demás, también baja.

Dos cosas harían ver mejoras donde no las hay, y se corrigen:

- El nuevo ya es el mejor de varios candidatos, elegido con parte de estos mismos períodos. El
  mejor de varios iguales siempre parece un poco mejor, así que se pide más certeza mientras más
  candidatos compitieron: 90% con uno, 95% con dos, 97% con tres.
- Dos cortes que comparten períodos cuentan dos veces la misma suerte. Los cortes se separan
  para que no compartan ninguno, aunque ``validacion.paso`` diga otra cosa.

Con dos modelos iguales, así se recomienda cambiar cerca de una vez de cada diez o menos. Elegir
«el de menor error» lo haría la mitad de las veces.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd

from . import campeon, datos, metricas, salida, validacion
from .config import Proyecto
from .entrenamiento import (
    MAX_SEGMENTOS,
    con_real,
    evaluar_base,
    evaluar_receta,
    grupo_chico,
    medir,
    preparar,
    promedio,
)
from .errores import ErrorMLSAS, ErrorModelo
from .modelo import Modelo
from .periodos import Periodo
from .promocion import por_que_no_cumple

CERTEZA = 0.90  # con un solo candidato; ver certeza_pedida
_EMPEORA = 0.05
_REPETICIONES = 1000
_REPETICIONES_LENTAS = 200
_MAX_FILAS = 20_000
# numerador y denominador por fila; la métrica es la razón de las sumas
_ADITIVAS: dict[str, tuple[Callable, Callable]] = {
    "wape": (lambda y, f: np.abs(f - y), lambda y: np.abs(y)),
    "mae": (lambda y, f: np.abs(f - y), np.ones_like),
    "mase": (lambda y, f: np.abs(f - y), np.ones_like),
    "rmse": (lambda y, f: (f - y) ** 2, np.ones_like),
    "r2": (lambda y, f: (f - y) ** 2, np.ones_like),
    "brier": (lambda y, f: (f - y) ** 2, np.ones_like),
    "logloss": (
        lambda y, f: -np.where(y > 0, np.log(np.clip(f, 1e-6, 1)), np.log(np.clip(1 - f, 1e-6, 1))),
        np.ones_like,
    ),
}


def comparar(
    p: Proyecto,
    version: str,
    corte: Periodo | None = None,
    anotar: Callable[[str], None] = lambda _: None,
) -> dict[str, Any]:
    """Compara el candidato ``version`` contra el campeón y recomienda. No cambia nada."""
    from . import reportes

    ficha_actual = campeon.exigir(p)
    nuevo, ficha_nueva, _ = campeon.abrir_candidato(p, version)
    if ficha_actual["version"] == version:
        raise ErrorModelo(f"El candidato {version} ya es el modelo en producción.")
    listos = preparar(p, corte)
    base, ultimo = listos.base.df, listos.ultimo
    with _si_no_se_puede(p, version, ficha_actual):
        actual, _ = campeon.cargar(p)
        if nuevo.receta.llave != actual.receta.llave:
            raise ErrorModelo(
                f"el actual predice por {', '.join(actual.receta.llave)} y el nuevo por "
                f"{', '.join(nuevo.receta.llave)}."
            )
        prep_actual = actual.receta.preparar(base)
    con_objetivo = base.loc[base[p.datos.objetivo].notna(), p.datos.fecha]
    primero = datos.periodo_de(p.datos, con_objetivo.min())
    cortes = cortes_separados(p, primero, ultimo, listos.medibles)
    # Se mira el origen y no el período evaluado: con maduración, lo que pasó con un corte recién
    # posterior al entrenamiento ya estaba, en parte, en lo que el modelo actual aprendió.
    sin_ver = [c for c in cortes if c.origen and c.origen >= actual.entrenado_hasta]
    congelado = len(sin_ver) >= min(2, len(cortes))
    usados = sin_ver if congelado else cortes
    anotar(
        f"Comparando en {len(usados)} cortes; el actual "
        + ("compite tal como está." if congelado else "se vuelve a entrenar en cada corte.")
    )

    prep_nueva = nuevo.receta.preparar(base)
    tablas = []
    for numero, c in enumerate(usados, 1):
        with _si_no_se_puede(p, version, ficha_actual):
            if congelado:
                del_actual = _predecir_congelado(p, actual, prep_actual, c, ultimo)
            else:
                del_actual, _ = evaluar_receta(p, actual.receta, prep_actual, c, ultimo)
        del_nuevo, _ = evaluar_receta(p, nuevo.receta, prep_nueva, c, ultimo)
        de_base = evaluar_base(p, nuevo.receta, prep_nueva, c, ultimo)
        tablas.append(_unir(p, c, del_actual, del_nuevo, de_base))
        anotar(f"  {numero} de {len(usados)}: {c.descripcion}")
    unida = pd.concat(tablas, ignore_index=True)
    if unida.empty:
        raise ErrorModelo("Los dos modelos no tienen ninguna fila en común para comparar.")

    probados = int(ficha_nueva.get("candidatos_probados") or len(set(p.modelo.candidatos)))
    resultado = _resumir(p, unida, usados, congelado, probados)
    if not congelado and nuevo.receta == actual.receta:
        resultado["motivos"].append(
            "Los dos modelos son la misma receta y todavía no hay períodos nuevos suficientes "
            "para ver si al actual ya le hace falta actualizarse: repite la comparación más "
            "adelante."
        )
    resultado["por_segmento"] = _por_segmento(p, base, unida)
    for x in resultado["por_segmento"]:
        if x["filas"] >= 0.1 * len(unida) and x["mejora"] < -_EMPEORA:
            resultado["motivos"].append(
                f"Ojo: en {x['columna']} = {x['valor']} el nuevo es {-x['mejora']:.0%} peor "
                f"({x['filas']:,} filas)."
            )
    resultado["campeon"] |= {
        "version": ficha_actual["version"],
        "candidato": actual.receta.candidato,
        "entrenado_hasta": str(actual.entrenado_hasta),
    }
    resultado["retador"] |= {
        "version": version,
        "candidato": nuevo.receta.candidato,
        "entrenado_hasta": str(nuevo.entrenado_hasta),
        "veredicto": ficha_nueva.get("veredicto"),
    }
    if motivo := por_que_no_cumple(p, ficha_nueva):
        resultado["motivos"].append(f"El nuevo no cumple lo acordado en proyecto.yaml: {motivo}.")
    resultado |= {
        "caso": p.nombre,
        "corte": str(listos.base.corte),
        "evaluado_hasta": str(ultimo),
        "datos_simulados": listos.base.simulada,
    }
    carpeta = p.carpeta_reporte("comparacion", version)
    carpeta.mkdir(parents=True, exist_ok=True)
    salida.volcar_json(resultado, carpeta / "comparacion.json")
    reportes.comparacion(p, resultado, carpeta)
    resultado["carpeta"] = carpeta
    return resultado


@contextmanager
def _si_no_se_puede(p: Proyecto, version: str, actual: dict[str, Any]) -> Iterator[None]:
    """Deja constancia de que el modelo actual ya no se puede medir, y por qué.

    Pasa cuando cambió la llave, una columna de SAS o la versión de scikit-learn. Justo entonces
    hace falta cambiar de modelo: sin esta constancia, ``proponer`` pediría para siempre una
    comparación imposible.
    """
    try:
        yield
    except ErrorMLSAS as error:
        carpeta = p.carpeta_reporte("comparacion", version)
        salida.volcar_json(
            {
                "caso": p.nombre,
                "campeon": {"version": actual["version"]},
                "retador": {"version": version},
                "recomendacion": campeon.SIN_COMPARACION,
                "motivos": [error.mensaje],
            },
            carpeta / "comparacion.json",
        )
        salida.escribir_texto(
            carpeta / "resumen.md",
            f"# {p.nombre}: modelo actual contra nuevo\n\n"
            f"**No se pudieron comparar** el nuevo ({version}) y el actual "
            f"({actual['version']}): {error.mensaje}\n\n"
            "Quien aprueba decide con el reporte de entrenamiento, que mide el nuevo contra la "
            "línea base.\n",
        )
        (carpeta / "reporte.html").unlink(missing_ok=True)
        que_hacer = (
            f"{error.que_hacer}\nSi no tiene arreglo, quien aprueba puede decidir con el reporte "
            f'de entrenamiento y escribir por qué: mlsas proponer {version} --motivo "..."'
        )
        raise ErrorModelo(
            f"No se puede comparar con el modelo en producción: {error.mensaje}",
            que_hacer.lstrip(),
        ) from error


def cortes_separados(
    p: Proyecto, primero: Periodo, ultimo: Periodo, medibles: Collection[Periodo] = ()
) -> list[validacion.Corte]:
    """Cortes de comparación que no comparten ningún período con resultado."""
    if p.validacion.esquema == "por_entidad":
        return validacion.cortes_de_comparacion(p, primero, ultimo)
    ventana = p.validacion.horizonte if p.es_pronostico else max(1, p.datos.maduracion)
    paso = max(p.validacion.paso or 1, ventana)
    separada = replace(p.validacion, paso=paso, cortes=1, prueba=1)
    separado = replace(p, validacion=separada)
    cortes = validacion.cortes_de_comparacion(separado, primero, ultimo, medibles)
    # Al separarlos, el más antiguo puede quedar sin historia con qué entrenar.
    minimo = max(4, ventana + 2) if p.es_pronostico else 2
    return [c for c in cortes if primero.distancia(c.origen) + 1 >= minimo] or cortes[-1:]


def _predecir_congelado(
    p: Proyecto, modelo: Modelo, df: pd.DataFrame, corte: validacion.Corte, ultimo: Periodo
) -> pd.DataFrame:
    if modelo.receta.es_pronostico:
        tabla = modelo.predecir(df, corte.origen)
    else:
        _, evalua = validacion.separar(p, df, corte)
        tabla = modelo.estimador.predecir(df[evalua])
    return con_real(modelo.receta, df, ultimo, tabla, corte)


def _unir(
    p: Proyecto,
    corte: validacion.Corte,
    actual: pd.DataFrame,
    nuevo: pd.DataFrame,
    base: pd.DataFrame,
) -> pd.DataFrame:
    """Sólo las filas que los tres pudieron predecir."""
    llave = [*p.llave, "horizonte"]
    unida = nuevo[[*llave, "real", "prediccion"]].rename(columns={"prediccion": "retador"})
    for tabla, nombre in ((actual, "campeon"), (base, "base")):
        unida = unida.merge(
            tabla[[*llave, "prediccion"]].rename(columns={"prediccion": nombre}),
            on=llave,
            how="inner",
            validate="1:1",
        )
    if "ingenuo" in base:
        unida["ingenuo"] = float(base["ingenuo"].iloc[0]) if len(base) else math.nan
    unida["corte"] = corte.nombre
    return unida


def _por_segmento(p: Proyecto, base: pd.DataFrame, unida: pd.DataFrame) -> list[dict[str, Any]]:
    """Dónde gana y dónde pierde el nuevo. Un promedio mejor puede esconder un grupo peor."""
    principal, d = p.metrica.principal, p.datos
    ultimas = base.drop_duplicates(d.entidad, keep="last")
    salida_ = []
    for columna in dict.fromkeys([*d.categoricas, *(d.entidad if len(d.entidad) > 1 else [])]):
        if columna in d.sensibles or columna not in base or base[columna].nunique() > MAX_SEGMENTOS:
            continue
        if columna not in unida:
            unida = unida.merge(ultimas[[*d.entidad, columna]], on=d.entidad, how="left")
        for valor, filas in unida.groupby(columna):
            if grupo_chico(p, filas):
                continue
            medidas = {
                q: medir(filas.assign(prediccion=filas[q]), [principal], filas)[principal]
                for q in ("campeon", "retador")
            }
            mejora = metricas.mejora(principal, medidas["retador"], medidas["campeon"])
            if math.isfinite(mejora):
                salida_.append(
                    {"columna": columna, "valor": str(valor), "filas": len(filas), "mejora": mejora}
                    | medidas
                )
    return salida_


def _resumir(
    p: Proyecto,
    unida: pd.DataFrame,
    cortes: list[validacion.Corte],
    congelado: bool,
    probados: int = 1,
) -> dict[str, Any]:
    principal, m = p.metrica.principal, p.metrica
    quienes = ("campeon", "retador", "base")

    def valor(filas: pd.DataFrame, quien: str) -> float:
        return medir(filas.assign(prediccion=filas[quien]), [principal], filas)[principal]

    por_corte = []
    for c in cortes:
        filas = unida[unida["corte"] == c.nombre]
        if filas.empty:
            continue
        nombre = c.nombre
        if c.periodos:
            nombre = str(c.periodos[0])
            if len(c.periodos) > 1:
                nombre += f" a {c.periodos[-1]}"
        por_corte.append(
            {"corte": c.nombre, "periodos": nombre, "filas": len(filas)}
            | {q: valor(filas, q) for q in quienes}
        )
    # Sin venta no hay WAPE: ese corte no dice cuál acierta más.
    medidos = [x for x in por_corte if all(math.isfinite(x[q]) for q in ("campeon", "retador"))]
    if medidos:
        por_corte = medidos
        unida = unida[unida["corte"].isin([x["corte"] for x in medidos])]
    medias = {
        q: promedio([{principal: x[q]} for x in por_corte]).get(principal, math.nan)
        for q in quienes
    }
    mejora = metricas.mejora(principal, medias["retador"], medias["campeon"])
    ganados = sum(metricas.es_mejor(principal, x["retador"], x["campeon"]) for x in por_corte)
    entre_cortes = certeza_entre_cortes(
        [
            x["campeon"] - x["retador"]
            if principal in metricas.MENOR_ES_MEJOR
            else x["retador"] - x["campeon"]
            for x in por_corte
        ]
    )
    certeza = min(entre_cortes, probabilidad(unida, principal, p.datos.entidad, p.datos.fecha))

    pedida = certeza_pedida(probados)

    motivos = []
    alcanza = math.isfinite(mejora) and mejora >= m.mejora_minima
    if not math.isfinite(mejora):
        motivos.append("No se pudo medir la diferencia.")
    elif mejora <= 0:
        motivos.append(f"El nuevo no es mejor que el actual ({mejora:+.1%}).")
    elif not alcanza:
        motivos.append(
            # Se redondea hacia abajo: 1.96% no debe leerse como «2.0% no llega a 2%».
            f"La diferencia ({math.floor(mejora * 1000) / 10:+.1f}%) no llega a la mejora mínima "
            f"acordada ({m.mejora_minima * 100:g}%)."
        )
    if certeza < pedida and mejora > 0:
        motivos.append(
            f"La certeza de que mejora es {math.floor(certeza * 100)}% y se pide "
            f"{math.ceil(round(pedida * 100, 6))}%: puede ser casualidad."
        )
        if alcanza and len(por_corte) < 5:
            cuantos = "un solo corte" if len(por_corte) == 1 else f"sólo {len(por_corte)} cortes"
            motivos.append(
                f"Con {cuantos} es difícil distinguir una mejora real: repite la comparación "
                "cuando haya más períodos."
            )
    mayoria = ganados * 2 > len(por_corte)
    if not mayoria:
        motivos.append(f"El nuevo gana en {ganados} de {len(por_corte)} cortes: no es la mayoría.")
    cambiar = alcanza and certeza >= pedida and mayoria
    if cambiar:
        motivos.append(
            f"Mejora {mejora:.1%}, con una certeza de {certeza:.0%} (se pide {pedida:.0%}), y gana "
            f"en {ganados} de {len(por_corte)} cortes."
        )
    if metricas.cumple(principal, medias["retador"], m.aceptable) is False:
        motivos.append(
            f"El nuevo no alcanza el valor aceptable en estos períodos "
            f"({metricas.texto(principal, m.aceptable)})."
        )
    if metricas.es_mejor(principal, medias["base"], medias["retador"]):
        motivos.append("Ojo: la línea base acierta más que el modelo nuevo en estos períodos.")
    explicacion = (
        "El modelo actual compite tal como está en producción, en períodos posteriores a su "
        "entrenamiento. El nuevo se entrena en cada corte sólo con lo que se sabía entonces."
        if congelado
        else "Desde que se entrenó el modelo actual no han pasado suficientes períodos para "
        "probarlo tal como está. Se comparan las dos recetas, entrenadas igual en cada corte."
    )
    if probados > 1:
        explicacion += (
            f" El nuevo es el mejor de {probados} candidatos, y el mejor de varios siempre parece "
            f"un poco mejor de lo que es: por eso se pide una certeza de {pedida:.0%} y no de "
            f"{CERTEZA:.0%}."
        )
    return {
        "metrica": principal,
        "modo": "congelado" if congelado else "receta",
        "explicacion": explicacion,
        "campeon": {"valor": medias["campeon"]},
        "retador": {"valor": medias["retador"]},
        "base": {"valor": medias["base"]},
        "mejora": mejora,
        "mejora_minima": m.mejora_minima,
        "probabilidad": certeza,
        "certeza_pedida": pedida,
        "candidatos_probados": probados,
        "cortes_ganados": int(ganados),
        "por_corte": por_corte,
        "filas": len(unida),
        "recomendacion": "cambiar" if cambiar else "mantener",
        "motivos": motivos,
    }


def certeza_pedida(probados: int) -> float:
    """Certeza que se exige para cambiar cuando el nuevo ganó entre ``probados`` candidatos."""
    return 1 - (1 - CERTEZA) / max(1, probados)


def certeza_entre_cortes(diferencias: list[float]) -> float:
    """Certeza de que el nuevo mejora, contando cada corte como una sola observación.

    Las filas de un mismo corte comparten lo que pasó en esos días, así que no son pruebas
    independientes. Es una prueba t de una cola sobre la diferencia por corte.
    """
    from scipy.stats import t

    d = np.array([x for x in diferencias if math.isfinite(x)])
    if len(d) < 2:
        return 0.5
    media, dispersion = float(d.mean()), float(d.std(ddof=1))
    if dispersion < 1e-12:
        return 1.0 if media > 0 else 0.5 if media == 0 else 0.0
    return float(t.cdf(media / (dispersion / math.sqrt(len(d))), len(d) - 1))


def probabilidad(
    unida: pd.DataFrame, nombre: str, entidad: list[str], fecha: str, semilla: int = 0
) -> float:
    """Parte de los remuestreos en que ``retador`` es mejor que ``campeon``.

    Se remuestrean casos completos, no filas: las filas de un mismo cliente o producto se
    parecen y contarlas como independientes daría una certeza falsa. Con menos de 10 casos se
    remuestrean períodos.
    """
    azar = np.random.default_rng(semilla)
    grupo = unida.groupby(entidad, sort=False).ngroup()
    if grupo.nunique() < 10:
        grupo = unida.groupby([*entidad, fecha], sort=False).ngroup()
    if nombre not in _ADITIVAS and len(unida) > _MAX_FILAS:
        orden = azar.permutation(int(grupo.max()) + 1)
        limite = np.searchsorted(np.cumsum(np.bincount(grupo)[orden]), _MAX_FILAS)
        elegidos = grupo.isin(orden[: limite + 1])
        unida, grupo = unida[elegidos], grupo[elegidos]
    g = pd.factorize(grupo)[0]
    corte = pd.factorize(unida["corte"])[0]
    y = unida["real"].to_numpy(dtype=float)
    a, b = (unida[c].to_numpy(dtype=float) for c in ("campeon", "retador"))
    n_grupos, n_cortes = int(g.max()) + 1, int(corte.max()) + 1

    if nombre in _ADITIVAS:
        arriba, abajo = _ADITIVAS[nombre]
        forma = (n_grupos, n_cortes)

        def sumar(valores: np.ndarray) -> np.ndarray:
            total = np.zeros(forma)
            np.add.at(total, (g, corte), valores)
            return total

        pesos = azar.multinomial(n_grupos, np.full(n_grupos, 1 / n_grupos), size=_REPETICIONES)
        denominador = np.maximum(pesos @ sumar(abajo(y)), 1e-12)
        error_a = pesos @ sumar(arriba(y, a)) / denominador
        error_b = pesos @ sumar(arriba(y, b)) / denominador
        if nombre in ("rmse",):
            error_a, error_b = np.sqrt(error_a), np.sqrt(error_b)
        diferencia = error_a.mean(axis=1) - error_b.mean(axis=1)
        return float((diferencia > 0).mean() + 0.5 * (diferencia == 0).mean())

    filas_de = [np.flatnonzero(g == k) for k in range(n_grupos)]
    ganadas = 0.0
    for _ in range(_REPETICIONES_LENTAS):
        elegidas = np.concatenate([filas_de[k] for k in azar.integers(0, n_grupos, n_grupos)])
        de_a, de_b = [], []
        for c in range(n_cortes):
            propias = elegidas[corte[elegidas] == c]
            if len(propias):
                de_a.append(metricas.calcular(y[propias], a[propias], [nombre])[nombre])
                de_b.append(metricas.calcular(y[propias], b[propias], [nombre])[nombre])
        media_a, media_b = np.nanmean(de_a), np.nanmean(de_b)
        if media_a == media_b:
            ganadas += 0.5
        else:
            ganadas += metricas.es_mejor(nombre, media_b, media_a)
    return ganadas / _REPETICIONES_LENTAS


def necesita(p: Proyecto) -> bool:
    """¿Hay campeón contra el cual comparar?"""
    return campeon.leer(p) is not None


def ultimo_disponible(p: Proyecto) -> Periodo | None:
    """Corte más reciente ya extraído para entrenar."""
    cortes = datos.cortes_disponibles(p, p.sas.entrenamiento)
    return cortes[-1] if cortes else None
