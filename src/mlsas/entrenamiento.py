"""Paso 4: entrena los candidatos, los mide en el tiempo y elige uno.

El orden importa y no se cambia:

1. Se revisa la base y se buscan variables que miren el futuro. Si hay, se detiene.
2. Cada candidato se entrena y se mide en los cortes de *validación*. Gana el de menor error.
3. Sólo el ganador, junto con la línea base, se mide en los cortes de *prueba*.
4. El ganador se entrena de nuevo con toda la historia y se guarda como candidato.

Un candidato no es el modelo en producción: para eso hace falta que una persona lo apruebe
(ver :mod:`mlsas.promocion`).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import (
    config,
    datos,
    extraccion,
    metricas,
    pronostico,
    salida,
    tabular,
    validacion,
    variables,
)
from .config import METRICAS_POR_TIPO, Proyecto
from .errores import ErrorDatos, ErrorModelo
from .modelo import Modelo, Receta, sha256, sha256_texto, versiones
from .periodos import Periodo
from .prediccion import en_rango
from .salida import Hallazgo

Anotar = Callable[[str], None]
MAX_SEGMENTOS = 30
_MESES = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)  # fmt: skip


@dataclass
class Resultado:
    """Lo que deja un entrenamiento. ``datos`` es el contenido de ``resultados.json``."""

    version: str
    carpeta_modelo: Path
    carpeta_reporte: Path
    datos: dict[str, Any]
    predicciones: pd.DataFrame = field(repr=False)

    @property
    def apto(self) -> bool:
        return self.datos["veredicto"] == "apto"


@dataclass
class Preparados:
    """Base lista para entrenar, con todo lo que se comprobó por el camino."""

    base: datos.Base
    df: pd.DataFrame
    codigo: str
    ultimo: Periodo
    cortes: list[validacion.Corte]
    avisos: list[Hallazgo]
    medibles: set[Periodo]


# --- preparación ----------------------------------------------------------------------------


def preparar(p: Proyecto, corte: Periodo | None = None) -> Preparados:
    """Carga la base de entrenamiento, la revisa y le agrega las variables del proyecto."""
    config.exigir_valido(p)
    base = datos.cargar(p, p.sas.entrenamiento, corte)
    hallazgos = datos.validar(p.datos, base.df, p.tipo, base.corte)
    if p.linea_base.metodo == "columna" and p.linea_base.columna not in base.df:
        hallazgos.append(
            Hallazgo(
                "error",
                p.linea_base.columna,
                "la línea base usa esa columna y no viene en la base",
                "Agrégala en el último paso SAS.",
            )
        )
    datos.exigir_valida(hallazgos, "entrenamiento")
    codigo = variables.leer_codigo(p)
    df = variables.aplicar(codigo, p.datos, base.df)
    fuga = variables.buscar_fuga(codigo, p.datos, base.df, p.tipo, df)
    if fuga:
        detalle = "\n".join(f"  - {x.donde}: {x.mensaje}" for x in fuga)
        raise ErrorDatos(
            f"Hay variables que no se podrían calcular a tiempo:\n{detalle}",
            "Corrígelas en src/variables.py. Con fuga, el error medido sería falso.",
        )
    ultimo = datos.ultimo_con_objetivo(p.datos, df, base.corte)
    df = df[(df[p.datos.fecha] <= pd.Timestamp(base.corte.inicio)) | p.es_pronostico]
    medibles = periodos_medibles(p, df)
    cortes = validacion.cortes(p, ultimo, medibles)
    conocidos = df.loc[df[p.datos.objetivo].notna(), p.datos.fecha]
    validacion.exigir_historia(
        p, [datos.periodo_de(p.datos, conocidos.min())] if len(conocidos) else [], cortes
    )
    avisos = [x for x in hallazgos if x.gravedad == "aviso"]
    avisos += extraccion.revisar_programas(p, base.conjunto, base.manifiesto)
    if not p.es_pronostico:
        candidatas = [
            c
            for c in df.columns
            if not pd.api.types.is_datetime64_any_dtype(df[c])
            and c not in {*p.llave, p.datos.objetivo, *p.datos.excluir, p.linea_base.columna}
        ]
        pasado = df[df[p.datos.fecha] <= pd.Timestamp(ultimo.inicio)]
        avisos += variables.sospechosas(pasado, pasado[p.datos.objetivo], candidatas, p.tipo)
    return Preparados(base, df, codigo, ultimo, cortes, avisos, medibles)


def periodos_medibles(p: Proyecto, df: pd.DataFrame) -> set[Periodo]:
    """Los que traen algo con qué medir: en un domingo cerrado, con venta cero, no hay WAPE."""
    y = df[p.datos.objetivo]
    sirve = y.notna() & ((y != 0) | (p.metrica.principal != "wape"))
    return {datos.periodo_de(p.datos, x) for x in df.loc[sirve, p.datos.fecha].unique()}


# --- medición -------------------------------------------------------------------------------


def nombres_metricas(p: Proyecto) -> list[str]:
    """La principal primero, luego las secundarias y siempre el sesgo si aplica."""
    todas = [p.metrica.principal, *p.metrica.secundarias]
    if "sesgo" in METRICAS_POR_TIPO[p.tipo]:
        todas.append("sesgo")
    return list(dict.fromkeys(todas))


def evaluar_receta(
    p: Proyecto, receta: Receta, df: pd.DataFrame, corte: validacion.Corte, ultimo: Periodo
) -> tuple[pd.DataFrame, Any]:
    """Entrena la receta sin ver el corte y predice en él. Devuelve (tabla, estimador)."""
    if receta.es_pronostico:
        modelo = receta.entrenar(df, corte.origen)
        tabla = modelo.predecir(df, corte.origen)
        return con_real(receta, df, ultimo, tabla, corte), modelo.estimador
    entrena, evalua = validacion.separar(p, df, corte)
    estimador = receta.entrenar_filas(df[entrena])
    tabla = estimador.predecir(df[evalua])
    return con_real(receta, df, ultimo, tabla, corte), estimador


def evaluar_base(
    p: Proyecto, receta: Receta, df: pd.DataFrame, corte: validacion.Corte, ultimo: Periodo
) -> pd.DataFrame:
    """La línea base en el mismo corte y con el mismo formato."""
    lb = p.linea_base
    if receta.es_pronostico:
        panel = pronostico.Panel(df, receta.ajustes(), corte.origen)
        tabla = pronostico.linea_base(panel, lb.metodo, lb.ventana, df, lb.columna)
        tabla["ingenuo"] = pronostico.error_ingenuo(panel)
    else:
        entrena, evalua = validacion.separar(p, df, corte)
        tabla = tabular.linea_base(
            p.datos, df[entrena], df[evalua], lb.metodo, lb.columna, p.tipo == "clasificacion"
        )
    return con_real(receta, df, ultimo, tabla, corte)


def con_real(
    receta: Receta,
    df: pd.DataFrame,
    ultimo: Periodo,
    tabla: pd.DataFrame,
    corte: validacion.Corte,
) -> pd.DataFrame:
    """Agrega lo que ocurrió y quita lo que no se puede juzgar."""
    llave = receta.llave
    if receta.es_pronostico:
        real = pronostico.Panel(df, receta.ajustes(), ultimo).observado()
        # Una serie que no estaba en el origen no se habría pronosticado.
        tabla = tabla[tabla["vigente"]].drop(columns="vigente")
    else:
        real = df[[*llave, receta.datos.objetivo]].rename(columns={receta.datos.objetivo: "real"})
    unida = tabla.merge(real, on=llave, how="inner", validate="m:1")
    unida["corte"] = corte.nombre
    unida["uso"] = corte.uso
    return unida[unida["real"].notna()].reset_index(drop=True)


def medir(tabla: pd.DataFrame, nombres: list[str], base: pd.DataFrame | None = None) -> dict:
    """Métricas de una tabla de predicciones; el MASE usa el error ingenuo de la línea base."""
    escala = None
    if base is not None and "ingenuo" in base and len(base):
        escala = float(base["ingenuo"].iloc[0])
    return metricas.calcular(tabla["real"], tabla["prediccion"], nombres, escala)


def promedio(mediciones: list[dict[str, float]]) -> dict[str, float]:
    """Cada corte pesa lo mismo: un período muy grande no decide por los demás."""
    if not mediciones:
        return {}
    salida_ = {}
    for nombre in mediciones[0]:
        valores = [m[nombre] for m in mediciones if math.isfinite(m[nombre])]
        salida_[nombre] = float(np.mean(valores)) if valores else math.nan
    return salida_


# --- entrenamiento --------------------------------------------------------------------------


def entrenar(
    p: Proyecto,
    corte: Periodo | None = None,
    candidatos: list[str] | None = None,
    anotar: Anotar = lambda _: None,
) -> Resultado:
    """Ejecuta los cuatro pasos y guarda el candidato y sus reportes."""
    from . import reportes

    inicio = time.monotonic()
    listos = preparar(p, corte)
    df, ultimo, principal = listos.df, listos.ultimo, p.metrica.principal
    nombres = nombres_metricas(p)
    de_validacion = [c for c in listos.cortes if c.uso == "validacion"]
    de_prueba = [c for c in listos.cortes if c.uso == "prueba"]
    anotar(
        f"Datos hasta {ultimo}: {len(df):,} filas, "
        f"{df[p.datos.entidad].drop_duplicates().shape[0]:,} casos. "
        f"{len(de_validacion)} cortes para elegir y {len(de_prueba)} de prueba."
    )

    recetas = {
        c: Receta.desde_proyecto(p, c, listos.codigo) for c in (candidatos or p.modelo.candidatos)
    }
    una = next(iter(recetas.values()))
    bases = {c.nombre: evaluar_base(p, una, df, c, ultimo) for c in listos.cortes}

    fichas: list[dict[str, Any]] = []
    tablas: dict[str, list[pd.DataFrame]] = {}
    cuantos = len(recetas) * len(de_validacion) + len(de_prueba) + 1
    for nombre, receta in recetas.items():
        reloj = time.monotonic()
        tablas[nombre], por_corte = [], []
        for c in de_validacion:
            tabla, _ = evaluar_receta(p, receta, df, c, ultimo)
            if not fichas and not por_corte:
                _anotar_espera(cuantos, time.monotonic() - reloj, anotar)
            tablas[nombre].append(tabla)
            por_corte.append({"corte": c.nombre, **medir(tabla, nombres, bases[c.nombre])})
        ficha = {
            "nombre": nombre,
            "validacion": promedio([_solo_metricas(m) for m in por_corte]),
            "por_corte": por_corte,
            "segundos": round(time.monotonic() - reloj, 1),
        }
        fichas.append(ficha)
        valor = metricas.texto(principal, ficha["validacion"].get(principal))
        anotar(f"  {nombre}: {principal} {valor} en validación ({ficha['segundos']} s)")

    ganador = _elegir(fichas, principal)
    de_ganador = next(x for x in fichas if x["nombre"] == ganador)
    receta = recetas[ganador]
    prueba, por_corte_prueba = [], []
    estimador = None
    for c in de_prueba:
        tabla, estimador = evaluar_receta(p, receta, df, c, ultimo)
        prueba.append(tabla)
        por_corte_prueba.append({"corte": c.nombre, **medir(tabla, nombres, bases[c.nombre])})

    base_por_corte = {c: medir(tabla, nombres, tabla) for c, tabla in bases.items()}

    def medir_base(cortes: list[validacion.Corte]) -> dict[str, float]:
        return promedio([base_por_corte[c.nombre] for c in cortes])

    base_validacion, base_prueba = medir_base(de_validacion), medir_base(de_prueba)
    medida = promedio([_solo_metricas(m) for m in por_corte_prueba])
    evaluado = pd.concat([*tablas[ganador], *prueba], ignore_index=True)
    evaluado_base = pd.concat(list(bases.values()), ignore_index=True)
    prueba_unida = pd.concat(prueba, ignore_index=True)
    base_unida = evaluado_base[evaluado_base["uso"] == "prueba"]

    # Sin ningún valor propio, la línea base es sólo un promedio: ganarle no dice nada de lo que
    # se hace hoy.
    sin_base = "sin_dato" in base_unida and bool(base_unida["sin_dato"].all())
    contra = None if sin_base else base_prueba.get(principal)
    veredicto, motivos = juzgar(p, medida.get(principal, math.nan), contra)

    anotar(f"Ganó {ganador}. Entrenando con toda la historia...")
    final = receta.entrenar(df, ultimo)
    sensibles = sensibles_en_uso(p, final, listos.base.df)
    avisos = [*_aviso_sensibles(sensibles), *listos.avisos]
    primero = datos.periodo_de(p.datos, df[p.datos.fecha].min())
    avisos += _aviso_mes(p, primero, ultimo, listos.cortes)
    avisos += _aviso_semana(p, listos.cortes)
    avisos += [*_aviso_base(p, base_unida), *_avisos_resultado(p, medida, de_ganador)]
    final.estimador.aprender_bandas(evaluado)
    por_venir, faltan = _por_venir(p, final, df, listos.base.corte)
    avisos += faltan
    final.version = _version_nueva(p)
    pasado = listos.base.df
    pasado = pasado[pasado[p.datos.fecha] <= pd.Timestamp(ultimo.inicio)]
    final.referencia = datos.referencia(p.datos, pasado, p.es_pronostico)

    resultado = {
        "version": final.version,
        "caso": p.nombre,
        "tipo": p.tipo,
        "corte": str(listos.base.corte),
        "entrenado_hasta": str(ultimo),
        "metrica": {
            "principal": principal,
            "aceptable": p.metrica.aceptable,
            "alerta": p.metrica.alerta,
            "mejora_minima": p.metrica.mejora_minima,
        },
        "ganador": ganador,
        "veredicto": veredicto,
        "motivos": motivos,
        "prueba": medida,
        "prueba_por_corte": por_corte_prueba,
        "linea_base": {
            "metodo": p.linea_base.metodo,
            "validacion": base_validacion,
            "prueba": base_prueba,
            "por_corte": [{"corte": c, **m} for c, m in base_por_corte.items()],
        },
        "mejora": metricas.mejora(
            principal, medida.get(principal, math.nan), math.nan if contra is None else contra
        ),
        "candidatos": fichas,
        "cortes": [
            {"nombre": c.nombre, "uso": c.uso, "descripcion": c.descripcion} for c in listos.cortes
        ],
        "por_venir": por_venir,
        "por_horizonte": _por_horizonte(p, prueba_unida, base_unida),
        "por_segmento": _por_segmento(p, df, prueba_unida, base_unida),
        "por_nivel": _por_nivel(p, prueba_unida),
        "importancias": _importancias(p, receta, estimador, df, de_prueba[-1], ultimo),
        "sensibles_en_uso": sensibles,
        "avisos": avisos,
        "datos": {
            "filas": len(df),
            "casos": int(df[p.datos.entidad].drop_duplicates().shape[0]),
            "desde": str(primero),
            "hasta": str(ultimo),
            "sha256": sha256(listos.base.carpeta / "base.parquet"),
            "conjunto": listos.base.conjunto,
            "simulados": listos.base.simulada,
        },
        "variables_sha256": sha256_texto(listos.codigo),
        "versiones": versiones(),
        "segundos": round(time.monotonic() - inicio, 1),
    }

    carpeta_modelo = p.ruta("modelos", "candidatos", final.version)
    huella = final.guardar(
        carpeta_modelo,
        {
            "caso": p.nombre,
            "veredicto": veredicto,
            "candidatos_probados": len(recetas),
            "datos_simulados": listos.base.simulada,
            "metrica": {
                "nombre": principal,
                "valor": medida.get(principal),
                "linea_base": base_prueba.get(principal),
                "validacion": de_ganador["validacion"].get(principal),
            },
        },
    )
    resultado["sha256"] = huella
    carpeta_reporte = p.carpeta_reporte("entrenamiento", final.version)
    carpeta_reporte.mkdir(parents=True, exist_ok=True)
    predicciones = _juntar(p, evaluado, evaluado_base)
    predicciones.to_parquet(carpeta_reporte / "predicciones_validacion.parquet", index=False)
    salida.volcar_json(resultado, carpeta_reporte / "resultados.json")
    reportes.entrenamiento(p, resultado, predicciones, carpeta_reporte)
    return Resultado(final.version, carpeta_modelo, carpeta_reporte, resultado, predicciones)


def _version_nueva(p: Proyecto) -> str:
    """Fecha y hora. Dos entrenamientos del mismo segundo no deben pisarse."""
    momento = datetime.now()
    while p.ruta("modelos", "candidatos", f"{momento:%Y%m%d-%H%M%S}").exists():
        momento += timedelta(seconds=1)
    return f"{momento:%Y%m%d-%H%M%S}"


def _solo_metricas(medicion: dict[str, Any]) -> dict[str, float]:
    return {k: v for k, v in medicion.items() if k != "corte"}


def _elegir(fichas: list[dict[str, Any]], principal: str) -> str:
    mejor = None
    for ficha in fichas:
        valor = ficha["validacion"].get(principal, math.nan)
        if mejor is None or metricas.es_mejor(
            principal, valor, mejor["validacion"].get(principal, math.nan)
        ):
            mejor = ficha
    if mejor is None or not math.isfinite(mejor["validacion"].get(principal, math.nan)):
        raise ErrorModelo(
            f"No se pudo calcular {principal} para ningún candidato.",
            "Revisa que los cortes de validación tengan casos con el objetivo conocido.",
        )
    return mejor["nombre"]


def juzgar(p: Proyecto, valor: float, base: float | None) -> tuple[str, list[str]]:
    """¿Sirve? Compara contra lo que se acordó antes de entrenar, no contra lo que salió."""
    m = p.metrica
    motivos = []
    texto = metricas.texto(m.principal, valor)
    if not math.isfinite(valor):
        return "no_apto", [f"No se pudo calcular {m.principal} en los cortes de prueba."]
    if not metricas.cumple(m.principal, valor, m.aceptable):
        limite = metricas.texto(m.principal, m.aceptable)
        motivos.append(f"{m.principal} {texto} no alcanza el valor aceptable ({limite}).")
    if base is None or not math.isfinite(base):
        motivos.append(
            "La línea base no tiene valores en los cortes de prueba: no se sabe si el modelo la "
            "supera."
        )
        return "no_apto", motivos
    mejora = metricas.mejora(m.principal, valor, base)
    referencia = metricas.texto(m.principal, base)
    if not math.isfinite(mejora):  # con la línea base en cero no existe un porcentaje de mejora
        if not metricas.es_mejor(m.principal, valor, base):
            motivos.append(f"No supera a la línea base: {texto} contra {referencia}.")
    elif mejora < m.mejora_minima:
        motivos.append(
            f"No supera a la línea base por el mínimo acordado: {texto} contra {referencia} "
            f"({mejora:+.1%}, se pidió {m.mejora_minima:.0%})."
        )
    return ("no_apto", motivos) if motivos else ("apto", [])


def sensibles_en_uso(p: Proyecto, modelo: Modelo, base: pd.DataFrame) -> list[str]:
    """Columnas de ``datos.sensibles`` que influyen en el modelo, directamente o derivadas.

    Una edad convertida en rangos sigue siendo la edad. Para saberlo se cambian de lugar los
    valores de la columna: si con eso cambia alguna variable del modelo, la está usando.
    """
    receta, e = modelo.receta, modelo.estimador
    if receta.es_pronostico:
        usadas = {n.rsplit("__", 1)[0] for n in e.nombres if "__" in n}
    else:
        usadas = set(e.columnas)
    en_uso, normal = [], None
    for columna in dict.fromkeys(c.lower() for c in p.datos.sensibles):
        if columna in usadas:
            en_uso.append(columna)
        elif columna in base and columna not in {*p.llave, p.datos.objetivo}:
            normal = receta.preparar(base) if normal is None else normal
            movida = receta.preparar(base.assign(**{columna: base[columna].to_numpy()[::-1]}))
            if any(not normal[c].equals(movida[c]) for c in usadas if c in normal and c in movida):
                en_uso.append(columna)
    return en_uso


def _aviso_sensibles(columnas: list[str]) -> list[Hallazgo]:
    if not columnas:
        return []
    una = len(columnas) == 1
    return [
        Hallazgo(
            "aviso",
            "datos sensibles",
            f"el modelo usa {', '.join(columnas)}, "
            f"{'marcada como sensible' if una else 'marcadas como sensibles'} en proyecto.yaml: "
            "quien aprueba debe aceptar que influya en la decisión",
            "Si no debe influir, agrégala a datos.excluir y quítala de src/variables.py.",
        )
    ]


def _aviso_mes(
    p: Proyecto, primero: Periodo, ultimo: Periodo, cortes: list[validacion.Corte]
) -> list[Hallazgo]:
    """Diciembre no se parece a octubre: dice si nadie midió un mes como el que sigue."""
    sigue = ultimo.mas(1)
    if not p.es_pronostico or p.datos.frecuencia != "mensual":
        return []
    if any(x.inicio.month == sigue.inicio.month for c in cortes for x in c.periodos):
        return []
    v = p.validacion
    # Cortes que hacen falta para que el más antiguo evalúe ese mes, un año antes. Con un paso
    # mayor que el horizonte quedan meses sin medir, por muchos cortes que haya.
    salteado = bool(v.paso and v.paso > v.horizonte)
    paso = v.horizonte if salteado else v.paso or v.horizonte
    hacen_falta = math.ceil((12 - v.horizonte) / paso) + 1
    queda = primero.distancia(cortes[-1].origen.mas(-(hacen_falta - 1) * paso))
    cambio = f"sube validacion.cortes a {hacen_falta - v.prueba}"
    if salteado:
        cambio = f"baja validacion.paso a {paso} y {cambio}"
    return [
        Hallazgo(
            "aviso",
            _MESES[sigue.inicio.month - 1],
            "es el mes que sigue y ningún corte midió uno igual: si ese mes es distinto a los "
            "demás, el error real puede no parecerse a éste",
            f"Para medirlo, {cambio}."
            if queda >= 11
            else "Falta historia para medirlo: dilo al presentar el resultado.",
        )
    ]


def _aviso_semana(p: Proyecto, cortes: list[validacion.Corte]) -> list[Hallazgo]:
    """Un sábado no se parece a un lunes: por día, la prueba debe cubrir la semana."""
    v = p.validacion
    if p.datos.frecuencia != "diaria" or v.esquema == "por_entidad":
        return []
    dias = {x.inicio.weekday() for c in cortes if c.uso == "prueba" for x in c.periodos}
    if len(dias) >= 5:
        return []
    hacen_falta = math.ceil(7 / v.horizonte) if p.es_pronostico else 7
    return [
        Hallazgo(
            "aviso",
            "prueba",
            f"sólo mide {len(dias)} de los días de la semana, y un sábado no se parece a un lunes",
            f"Pon validacion.prueba: {hacen_falta} y otros tantos en validacion.cortes"
            + (", y quita validacion.paso." if v.paso else "."),
        )
    ]


def _aviso_base(p: Proyecto, prueba: pd.DataFrame) -> list[Hallazgo]:
    """La estimación actual del negocio suele faltar en los casos nuevos, que son los difíciles."""
    promedios = {
        "pronostico": "el promedio reciente de cada serie",
        "regresion": f"el promedio de {p.datos.objetivo}",
        "clasificacion": "el promedio de esa columna",
    }
    faltan = float(prueba["sin_dato"].mean()) if "sin_dato" in prueba else 0.0
    if faltan < 0.01:
        return []
    return [
        Hallazgo(
            "aviso",
            "línea base",
            f"no tiene valor en {faltan:.0%} de los casos de prueba: ahí se usó "
            f"{promedios[p.tipo]}, para medirla en los mismos casos que el modelo",
            "Si hoy se hace otra cosa en esos casos, calcúlala en SAS y ponla en esa columna.",
        )
    ]


def _avisos_resultado(
    p: Proyecto, prueba: dict[str, float], ficha: dict[str, Any]
) -> list[Hallazgo]:
    avisos = []
    principal = p.metrica.principal
    sesgo = prueba.get("sesgo", math.nan)
    if math.isfinite(sesgo) and abs(sesgo) > 0.10:
        lado = "de más" if sesgo > 0 else "de menos"
        avisos.append(Hallazgo("aviso", "sesgo", f"en promedio estima {abs(sesgo):.0%} {lado}"))
    en_validacion = ficha["validacion"].get(principal, math.nan)
    peor = metricas.mejora(principal, prueba.get(principal, math.nan), en_validacion)
    if math.isfinite(peor) and peor < -0.25:
        avisos.append(
            Hallazgo(
                "aviso",
                principal.upper(),
                f"en prueba sale {abs(peor):.0%} peor que en validación",
                "Mira si el último período fue atípico antes de confiar en el promedio.",
            )
        )
    if principal in ("auc", "gini") and prueba.get(principal, 0) > 0.97:
        avisos.append(
            Hallazgo(
                "aviso",
                principal.upper(),
                "el resultado es demasiado bueno",
                "Casi siempre es fuga: revisa cuándo se conoce cada variable.",
            )
        )
    if principal == "r2" and prueba.get(principal, 0) > 0.99:
        avisos.append(Hallazgo("aviso", "R2", "el resultado es demasiado bueno: puede ser fuga"))
    return avisos


# --- desgloses ------------------------------------------------------------------------------


def _anotar_espera(cuantos: int, segundos: float, anotar: Anotar) -> None:
    """Con el primero ya medido, dice cuánto falta: así nadie lo corta creyendo que se trabó."""
    minutos = math.ceil(cuantos * segundos / 60)
    if minutos > 1:
        anotar(f"  Son {cuantos} entrenamientos: puede tardar unos {minutos} minutos.")


def _por_venir(
    p: Proyecto, modelo: Modelo, df: pd.DataFrame, corte: Periodo
) -> tuple[dict[str, Any], list[Hallazgo]]:
    """Los totales que entregaría hoy, después de los últimos reales; o por qué no se puede.

    Quien aprueba ve ahí lo que ningún error medido le dice: si el próximo feriado sale en cero o
    si diciembre se parece a diciembre.
    """
    if not p.es_pronostico:
        return {}, []
    fecha, lb, horizonte = p.datos.fecha, p.linea_base, p.validacion.horizonte
    panel = pronostico.Panel(df, modelo.receta.ajustes(), corte)
    try:
        tabla = modelo.estimador.predecir(panel)
    except ErrorDatos as e:  # la base no trae todo lo planificado
        mensaje = f"con esta base no se pueden pronosticar. {e.mensaje.rstrip('.')}"
        return {}, [Hallazgo("aviso", "períodos que vienen", mensaje, e.que_hacer)]
    tabla = en_rango(p.datos, tabla[tabla["vigente"]])
    base = pronostico.linea_base(panel, lb.metodo, lb.ventana, df, lb.columna)
    de_modelo = tabla.groupby(fecha)["prediccion"].sum()
    de_base = base[base["vigente"]].groupby(fecha)["prediccion"].sum()
    reales = panel.observado().groupby(fecha)["real"].sum().tail(max(8, 2 * horizonte))

    def nombre(marca: Any) -> str:
        return str(datos.periodo_de(p.datos, marca))

    return {
        "desde": str(corte),
        "casos": int(tabla[p.datos.entidad].drop_duplicates().shape[0]),
        "recientes": [{"periodo": nombre(f), "real": float(v)} for f, v in reales.items()],
        "periodos": [
            {"periodo": nombre(f), "modelo": float(v), "base": float(de_base.get(f, math.nan))}
            for f, v in de_modelo.items()
        ],
    }, []


def _por_horizonte(p: Proyecto, modelo: pd.DataFrame, base: pd.DataFrame) -> list[dict[str, Any]]:
    if not p.es_pronostico or p.validacion.horizonte < 2:
        return []
    principal = p.metrica.principal
    salida_ = []
    for h, grupo in modelo.groupby("horizonte"):
        propia = base[base["horizonte"] == h]
        salida_.append(
            {
                "horizonte": int(h),
                "modelo": medir(grupo, [principal], propia)[principal],
                "base": medir(propia, [principal], propia)[principal],
            }
        )
    return salida_


def _por_segmento(
    p: Proyecto, df: pd.DataFrame, modelo: pd.DataFrame, base: pd.DataFrame
) -> list[dict[str, Any]]:
    """Dónde acierta y dónde falla. Nunca por persona: sólo columnas con pocos valores."""
    principal, d = p.metrica.principal, p.datos
    llave_base = [*p.llave, "horizonte", "corte"]
    unida = modelo.merge(
        base[[*llave_base, "prediccion"]].rename(columns={"prediccion": "base"}),
        on=llave_base,
        how="left",
    )
    ultimas = df.drop_duplicates(d.entidad, keep="last")
    salida_ = []
    for columna in dict.fromkeys([*d.categoricas, *(d.entidad if len(d.entidad) > 1 else [])]):
        if columna in d.sensibles or columna not in df or df[columna].nunique() > MAX_SEGMENTOS:
            continue
        if columna not in unida:
            unida = unida.merge(ultimas[[*d.entidad, columna]], on=d.entidad, how="left")
        for valor, grupo in unida.groupby(columna):
            if grupo_chico(p, grupo):
                continue
            propia = grupo.assign(prediccion=grupo["base"])
            salida_.append(
                {
                    "columna": columna,
                    "valor": str(valor),
                    "filas": len(grupo),
                    "modelo": medir(grupo, [principal])[principal],
                    "base": medir(propia, [principal])[principal],
                }
            )
    return salida_


def grupo_chico(p: Proyecto, filas: pd.DataFrame) -> bool:
    """Un grupo que no se muestra: mide poco o describe a muy pocas personas.

    En regresión y clasificación un caso suele ser una persona y aparece una vez por corte: se
    cuentan los casos, no las filas.
    """
    if len(filas) < 2 * datos.MINIMO_GRUPO:
        return True
    return not p.es_pronostico and len(filas[p.datos.entidad].drop_duplicates()) < (
        datos.MINIMO_GRUPO
    )


def _por_nivel(p: Proyecto, tabla: pd.DataFrame) -> list[dict[str, Any]]:
    """Predicción promedio contra lo que ocurrió, en diez grupos de menor a mayor predicción."""
    if len(tabla) < 200:
        return []
    orden = tabla["prediccion"].rank(method="first", pct=True)
    grupo = np.minimum((orden * 10).astype(int), 9)
    return [
        {
            "grupo": int(g) + 1,
            "filas": len(filas),
            "prediccion": float(filas["prediccion"].mean()),
            "real": float(filas["real"].mean()),
        }
        for g, filas in tabla.groupby(grupo)
    ]


def _importancias(
    p: Proyecto,
    receta: Receta,
    estimador: Any,
    df: pd.DataFrame,
    corte: validacion.Corte,
    ultimo: Periodo,
) -> dict[str, float]:
    """Se mide en el último corte de prueba, con datos que ese estimador no vio."""
    if receta.es_pronostico:
        panel = pronostico.Panel(df, receta.ajustes(), corte.origen)
        real = pronostico.Panel(df, receta.ajustes(), ultimo)
        o = panel.o_ultimo
        return estimador.importancia(panel, real.y[:, o + 1 : o + 1 + receta.horizonte])
    _, evalua = validacion.separar(p, df, corte)
    return estimador.importancia(df[evalua], p.metrica.principal)


def _juntar(p: Proyecto, modelo: pd.DataFrame, base: pd.DataFrame) -> pd.DataFrame:
    """Predicciones del ganador y de la línea base, lado a lado, para comparar después."""
    llave = [*p.llave, "horizonte", "corte", "uso"]
    unida = modelo.merge(
        base[[*llave, "prediccion"]].rename(columns={"prediccion": "linea_base"}),
        on=llave,
        how="left",
        validate="1:1",
    )
    columnas = [*llave, "real", "prediccion", "linea_base"]
    return unida[columnas + [c for c in ("escala",) if c in unida]]


def listar(p: Proyecto) -> list[dict[str, Any]]:
    """Candidatos guardados, del más reciente al más antiguo."""
    import json

    salida_ = []
    carpeta = p.ruta("modelos", "candidatos")
    for hija in sorted(carpeta.glob("*/ficha.json"), reverse=True):
        ficha = json.loads(hija.read_text(encoding="utf-8"))
        salida_.append(
            {
                "version": ficha.get("version", hija.parent.name),
                "candidato": ficha.get("candidato"),
                "veredicto": ficha.get("veredicto"),
                "metrica": ficha.get("metrica"),
                "entrenado_hasta": ficha.get("entrenado_hasta"),
                "datos_simulados": bool(ficha.get("datos_simulados")),
            }
        )
    return salida_


def cargar_resultados(p: Proyecto, version: str) -> dict[str, Any]:
    """``resultados.json`` de un entrenamiento."""
    import json

    ruta = p.carpeta_reporte("entrenamiento", version) / "resultados.json"
    if not ruta.is_file():
        conocidas = ", ".join(x["version"] for x in listar(p)[:5]) or "ninguna"
        raise ErrorModelo(f"No hay resultados de la versión {version} (hay: {conocidas}).")
    return json.loads(ruta.read_text(encoding="utf-8"))
