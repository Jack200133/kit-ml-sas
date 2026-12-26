"""Paso 8: ¿conviene cambiar el modelo en producción por el nuevo?

Los dos se miden en los mismos períodos y casos, y ninguno vio esos períodos:

- Si ya pasaron períodos desde que se entrenó el campeón, compite **tal como está**. Eso mide
  lo que de verdad se ganaría al cambiarlo.
- Si no han pasado, se vuelve a entrenar su receta en cada corte y se comparan las recetas.

La diferencia se pone a prueba de dos maneras, y cuenta la más exigente:

- con otras mezclas de los mismos casos (remuestreo): si el nuevo gana sólo por unos pocos
  clientes o productos, la certeza baja;
- entre cortes: si gana mucho en un período y pierde en los demás, también baja.

Sin esto, elegir «el de menor error» cambiaría un modelo por otro igual la mitad de las veces.
"""

from __future__ import annotations

import math
from collections.abc import Callable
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
    medir,
    preparar,
    promedio,
)
from .errores import ErrorModelo
from .modelo import Modelo
from .periodos import Periodo

CERTEZA = 0.90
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

    actual, ficha_actual = campeon.cargar(p)
    nuevo, ficha_nueva, _ = campeon.abrir_candidato(p, version)
    if ficha_actual["version"] == version:
        raise ErrorModelo(f"El candidato {version} ya es el modelo en producción.")
    if nuevo.receta.tipo != actual.receta.tipo or nuevo.receta.llave != actual.receta.llave:
        raise ErrorModelo(
            "Los dos modelos predicen cosas distintas (tipo o llave): no se pueden comparar.",
        )
    listos = preparar(p, corte)
    base, ultimo = listos.base.df, listos.ultimo
    con_objetivo = base.loc[base[p.datos.objetivo].notna(), p.datos.fecha]
    primero = datos.periodo_de(p.datos, con_objetivo.min())
    cortes = validacion.cortes_de_comparacion(p, primero, ultimo)
    sin_ver = [c for c in cortes if c.periodos and c.periodos[0] > actual.entrenado_hasta]
    congelado = len(sin_ver) >= min(2, len(cortes))
    usados = sin_ver if congelado else cortes
    anotar(
        f"Comparando en {len(usados)} cortes; el actual "
        + ("compite tal como está." if congelado else "se vuelve a entrenar en cada corte.")
    )

    prep_actual = actual.receta.preparar(base)
    prep_nueva = nuevo.receta.preparar(base)
    tablas = []
    for c in usados:
        if congelado:
            del_actual = _predecir_congelado(p, actual, prep_actual, c, ultimo)
        else:
            del_actual, _ = evaluar_receta(p, actual.receta, prep_actual, c, ultimo)
        del_nuevo, _ = evaluar_receta(p, nuevo.receta, prep_nueva, c, ultimo)
        de_base = evaluar_base(p, nuevo.receta, prep_nueva, c, ultimo)
        tablas.append(_unir(p, c, del_actual, del_nuevo, de_base))
        anotar(f"  {c.descripcion}")
    unida = pd.concat(tablas, ignore_index=True)
    if unida.empty:
        raise ErrorModelo("Los dos modelos no tienen ninguna fila en común para comparar.")

    resultado = _resumir(p, unida, usados, congelado)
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
    if ficha_nueva.get("veredicto") == "no_apto":
        resultado["motivos"].append(
            "En su entrenamiento, el nuevo no alcanzó el valor aceptable: revisa ese reporte."
        )
    resultado |= {"caso": p.nombre, "corte": str(listos.base.corte), "evaluado_hasta": str(ultimo)}
    carpeta = p.carpeta_reporte("comparacion", version)
    carpeta.mkdir(parents=True, exist_ok=True)
    salida.volcar_json(resultado, carpeta / "comparacion.json")
    reportes.comparacion(p, resultado, carpeta)
    resultado["carpeta"] = carpeta
    return resultado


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
            if len(filas) < 2 * datos.MINIMO_GRUPO:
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
    p: Proyecto, unida: pd.DataFrame, cortes: list[validacion.Corte], congelado: bool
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

    motivos = []
    alcanza = math.isfinite(mejora) and mejora >= m.mejora_minima
    if not math.isfinite(mejora):
        motivos.append("No se pudo medir la diferencia.")
    elif not alcanza:
        motivos.append(
            f"La diferencia ({mejora:+.1%}) no llega a la mejora mínima acordada "
            f"({m.mejora_minima:.0%})."
        )
    if certeza < CERTEZA:
        motivos.append(
            f"La certeza de que mejora es {certeza:.0%} y se pide {CERTEZA:.0%}: "
            "puede ser casualidad."
        )
        if alcanza and len(por_corte) < 5:
            motivos.append(
                f"Con sólo {len(por_corte)} cortes es difícil distinguir una mejora real: repite "
                "la comparación cuando haya más períodos."
            )
    mayoria = ganados * 2 > len(por_corte)
    if not mayoria:
        motivos.append(f"Sólo gana en {ganados} de {len(por_corte)} cortes.")
    cambiar = alcanza and certeza >= CERTEZA and mayoria
    if cambiar:
        motivos.append(
            f"Mejora {mejora:.1%}, con una certeza de {certeza:.0%}, y gana en {ganados} de "
            f"{len(por_corte)} cortes."
        )
    if metricas.cumple(principal, medias["retador"], m.aceptable) is False:
        motivos.append(
            f"El nuevo no alcanza el valor aceptable en estos períodos "
            f"({metricas.texto(principal, m.aceptable)})."
        )
    explicacion = (
        "El modelo actual compite tal como está en producción, en períodos posteriores a su "
        "entrenamiento. El nuevo se entrena en cada corte sólo con lo que se sabía entonces."
        if congelado
        else "Desde que se entrenó el modelo actual no han pasado suficientes períodos para "
        "probarlo tal como está. Se comparan las dos recetas, entrenadas igual en cada corte."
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
        "cortes_ganados": int(ganados),
        "por_corte": por_corte,
        "filas": len(unida),
        "recomendacion": "cambiar" if cambiar else "mantener",
        "motivos": motivos,
    }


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
