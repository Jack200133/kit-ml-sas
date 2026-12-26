"""Paso 7: ¿el modelo en producción sigue sirviendo?

Responde tres preguntas y termina en una recomendación:

1. **¿Acierta?** Compara lo que predijo con lo que ocurrió después, y con la línea base. Si las
   predicciones ya entregadas no están guardadas (un contenedor nuevo, por ejemplo), las vuelve
   a calcular con el mismo modelo y sólo para períodos que no vio al entrenar.
2. **¿Los datos de entrada se parecen a los del entrenamiento?** Mide el cambio (PSI), los
   vacíos, las filas y las categorías nuevas.
3. **¿Qué conviene hacer?** Reentrenar si el error pasó el límite; revisar los datos si lo que
   cambió fue la entrada; nada si todo está en orden.

No depende de corridas anteriores ni cambia nada.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from . import campeon, datos, metricas, prediccion, salida, validacion
from .config import Proyecto
from .datos import SIN_DATO, texto_clave
from .entrenamiento import con_real, evaluar_base, medir
from .errores import ErrorDatos
from .modelo import Modelo
from .periodos import Periodo

_MINIMO_PSI = 30

RECOMENDACIONES = {
    "nada": "No hay que hacer nada: el modelo sigue dentro de lo acordado.",
    "esperar": "Todavía no hay resultados reales posteriores al entrenamiento para comparar.",
    "revisar_datos": "Revisa los datos de entrada antes de tocar el modelo.",
    "reentrenar": "Conviene reentrenar y comparar: mlsas reentrenar",
}


def monitorear(
    p: Proyecto, corte: Periodo | None = None, anotar: Callable[[str], None] = lambda _: None
) -> dict[str, Any]:
    """Revisa el campeón con los datos ya extraídos del corte y escribe el reporte."""
    from . import reportes

    modelo, ficha = campeon.cargar(p)
    historia = datos.cargar(p, p.sas.entrenamiento, corte)
    entrada = historia
    if p.sas.prediccion != p.sas.entrenamiento:
        entrada = datos.cargar(p, p.sas.prediccion, corte)
    hallazgos = datos.validar(p.datos, historia.df, p.tipo, historia.corte)
    datos.exigir_valida(hallazgos, "monitoreo")

    desempeno, de_desempeno = _desempeno(p, modelo, ficha, historia, anotar)
    entradas, de_entradas, avisos = _entradas(p, modelo, entrada)
    avisos += [f"{x.donde}: {x.mensaje}" for x in hallazgos if x.gravedad == "aviso"]

    alertas = [*de_desempeno, *de_entradas]
    if de_desempeno:
        recomendacion = "reentrenar"
    elif de_entradas:
        recomendacion = "revisar_datos"
    elif not desempeno["periodos"]:
        recomendacion = "esperar"
    else:
        recomendacion = "nada"
    texto = RECOMENDACIONES[recomendacion]
    if recomendacion == "reentrenar" and de_entradas:
        texto = (
            "El error pasó el límite y además cambiaron los datos de entrada: revisa primero la "
            "extracción. Si los datos están bien, reentrena: mlsas reentrenar"
        )
    resultado = {
        "caso": p.nombre,
        "corte": str(historia.corte),
        "estado": "atencion" if alertas else "bien" if desempeno["periodos"] else "sin_evaluar",
        "recomendacion": recomendacion,
        "recomendacion_texto": texto,
        "alertas": alertas,
        "avisos": list(dict.fromkeys(avisos)),
        "campeon": {
            "version": ficha["version"],
            "candidato": modelo.receta.candidato,
            "entrenado_hasta": str(modelo.entrenado_hasta),
        },
        "desempeno": desempeno,
        "entradas": entradas,
    }
    carpeta = p.carpeta_reporte("monitoreo", historia.corte.etiqueta)
    carpeta.mkdir(parents=True, exist_ok=True)
    salida.volcar_json(resultado, carpeta / "monitoreo.json")
    reportes.monitoreo(p, resultado, carpeta)
    resultado["carpeta"] = carpeta
    return resultado


# --- 1. ¿acierta? ---------------------------------------------------------------------------


def _desempeno(
    p: Proyecto,
    modelo: Modelo,
    ficha: dict[str, Any],
    base: datos.Base,
    anotar: Callable[[str], None],
) -> tuple[dict[str, Any], list[str]]:
    principal, m = p.metrica.principal, p.metrica
    limite = m.alerta if m.alerta is not None else m.aceptable
    vacio: dict[str, Any] = {
        "metrica": principal,
        "valor": None,
        "base": None,
        "limite": limite,
        "ventana": "",
        "filas": 0,
        "periodos": [],
        "fuente": "",
    }
    try:
        ultimo = datos.ultimo_con_objetivo(p.datos, base.df, base.corte)
    except ErrorDatos:
        return vacio, []
    preparada = modelo.receta.preparar(base.df)
    tabla, fuente = _evaluadas(p, modelo, ficha, preparada, ultimo)
    if tabla.empty:
        return vacio, []

    fecha = p.datos.fecha
    periodos = []
    for marca, filas in tabla.groupby(fecha):
        periodos.append(
            {
                "periodo": str(datos.periodo_de(p.datos, marca)),
                "filas": len(filas),
                "modelo": medir(filas, [principal], filas)[principal],
                "base": medir(filas.assign(prediccion=filas["base"]), [principal], filas)[
                    principal
                ],
            }
        )
    cuantos = max(1, p.monitoreo.periodos_evaluacion)
    recientes = sorted(tabla[fecha].unique())[-cuantos:]
    ventana = tabla[tabla[fecha].isin(recientes)]
    valor = medir(ventana, [principal], ventana)[principal]
    de_base = medir(ventana.assign(prediccion=ventana["base"]), [principal], ventana)[principal]
    if not math.isfinite(valor):  # por ejemplo, AUC en un período sin ningún caso positivo
        return vacio, []
    desde, hasta = (datos.periodo_de(p.datos, x) for x in (recientes[0], recientes[-1]))
    texto = str(hasta) if desde == hasta else f"{desde} a {hasta}"
    anotar(f"{principal.upper()} {metricas.texto(principal, valor)} en {texto}")

    alertas = []
    if metricas.cumple(principal, valor, limite) is False:
        alertas.append(
            f"{principal.upper()} {metricas.texto(principal, valor)} ({texto}) pasó el límite "
            f"de {metricas.texto(principal, limite)}."
        )
    if len(recientes) >= min(2, cuantos) and metricas.es_mejor(principal, de_base, valor):
        alertas.append(
            f"La línea base ({metricas.texto(principal, de_base)}) acertó más que el modelo "
            f"({metricas.texto(principal, valor)}) en {texto}."
        )
    vacio |= {
        "valor": valor,
        "base": de_base,
        "ventana": texto,
        "filas": len(ventana),
        "periodos": periodos[-26:],
        "fuente": fuente,
    }
    return vacio, alertas


def _evaluadas(
    p: Proyecto, modelo: Modelo, ficha: dict[str, Any], df: pd.DataFrame, ultimo: Periodo
) -> tuple[pd.DataFrame, str]:
    """Predicción, real y línea base de los períodos que el campeón no vio al entrenar."""
    receta = modelo.receta
    desde = modelo.entrenado_hasta
    emitidas = prediccion.leer_emitidas(p, str(ficha["version"]))
    calculadas = []
    if receta.es_pronostico:
        # Un origen por horizonte: cada período se juzga con el pronóstico hecho justo antes.
        origen = ultimo.mas(-receta.horizonte)
        origenes = []
        while origen >= desde and len(origenes) < 26:
            origenes.append(origen)
            origen = origen.mas(-receta.horizonte)
        if not origenes and ultimo > desde:
            origenes.append(desde)
        for o in origenes:
            periodos = tuple(o.mas(h) for h in range(1, receta.horizonte + 1))
            calculadas.append(validacion.Corte(str(o), "monitoreo", o, periodos))
    else:
        periodo = ultimo
        while periodo > desde and len(calculadas) < 26:
            origen = periodo.mas(-max(1, p.datos.maduracion))
            calculadas.append(validacion.Corte(str(periodo), "monitoreo", origen, (periodo,)))
            periodo = periodo.mas(-1)
    if not calculadas:
        return pd.DataFrame(), ""

    llave = [*p.llave, "horizonte"]
    partes, reemplazadas = [], 0
    for corte in reversed(calculadas):
        if receta.es_pronostico:
            tabla = modelo.predecir(df, corte.origen)
        else:
            _, evalua = validacion.separar(p, df, corte)
            if not evalua.any():
                continue
            tabla = modelo.estimador.predecir(df[evalua])
        tabla = con_real(receta, df, ultimo, tabla, corte)
        if tabla.empty:
            continue
        de_base = evaluar_base(p, receta, df, corte, ultimo)
        columnas = [*llave, "prediccion"] + (["ingenuo"] if "ingenuo" in de_base else [])
        tabla = tabla.merge(
            de_base[columnas].rename(columns={"prediccion": "base"}), on=llave, how="inner"
        )
        if not emitidas.empty:
            tabla, cuantas = _usar_emitidas(p, tabla, emitidas, corte)
            reemplazadas += cuantas
        partes.append(tabla)
    if not partes:
        return pd.DataFrame(), ""
    total = sum(len(x) for x in partes)
    fuente = "recalculada"
    if reemplazadas:
        fuente = "entregada" if reemplazadas == total else "entregada y recalculada"
    return pd.concat(partes, ignore_index=True), fuente


def _usar_emitidas(
    p: Proyecto, tabla: pd.DataFrame, emitidas: pd.DataFrame, corte: validacion.Corte
) -> tuple[pd.DataFrame, int]:
    """Prefiere el número que de verdad se entregó, si se guardó para ese mismo origen."""
    llave = [*p.llave, "horizonte"]
    cuando = corte.origen if p.es_pronostico else corte.periodos[0]
    propias = emitidas[pd.to_datetime(emitidas["corte"]) == pd.Timestamp(cuando.inicio)]
    if propias.empty or any(c not in propias for c in llave):
        return tabla, 0
    propias = propias[[*llave, "prediccion"]].rename(columns={"prediccion": "entregada"}).copy()
    for columna in p.datos.entidad:
        propias[columna] = texto_clave(propias[columna])
    propias = propias.drop_duplicates(llave)
    unida = tabla.merge(propias, on=llave, how="left")
    hay = unida["entregada"].notna()
    unida.loc[hay, "prediccion"] = unida.loc[hay, "entregada"]
    return unida.drop(columns="entregada"), int(hay.sum())


# --- 2. ¿los datos se parecen? --------------------------------------------------------------


def _entradas(
    p: Proyecto, modelo: Modelo, base: datos.Base
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    ref = modelo.referencia
    if not ref:
        return [], [], ["El modelo no guardó cómo eran sus datos: no se puede medir el cambio."]
    d, m = p.datos, p.monitoreo
    df = base.df[base.df[d.fecha] <= pd.Timestamp(base.corte.inicio)]
    # En pronóstico se miran varios períodos: uno solo tiene pocas filas y mucha estación.
    cuantos = max(1, m.periodos_evaluacion) if p.es_pronostico else 1
    recientes = df[df[d.fecha].isin(sorted(df[d.fecha].unique())[-cuantos:])]
    fichas, alertas, avisos = [], [], []

    normal = float(ref.get("filas_por_periodo") or 0)
    ahora = len(recientes) / max(1, recientes[d.fecha].nunique())
    if normal and abs(ahora - normal) / normal > m.filas_alerta:
        lado = "más" if ahora > normal else "menos"
        alertas.append(
            f"Llegan {abs(ahora - normal) / normal:.0%} {lado} filas por período que al entrenar "
            f"({ahora:,.0f} contra {normal:,.0f})."
        )
    for columna, antes in ref.get("columnas", {}).items():
        if columna == d.objetivo:
            continue
        if columna not in recientes:
            alertas.append(f"{columna}: ya no viene en los datos.")
            continue
        serie = recientes[columna]
        cambio, nuevas = comparar_columna(antes, serie, ref.get("filas"))
        vacios = _vacios(serie)
        problemas = []
        if cambio is not None and cambio > m.psi_alerta:
            problemas.append(f"cambió su distribución (PSI {cambio:.2f})")
        if vacios - antes["vacios"] > m.faltantes_alerta:
            problemas.append(f"vacíos: {antes['vacios']:.0%} antes, {vacios:.0%} ahora")
        if nuevas > 0.05:
            problemas.append(f"{nuevas:.0%} de las filas trae categorías que no existían")
        alertas += [f"{columna}: {x}." for x in problemas]
        fichas.append(
            {
                "columna": columna,
                "psi": cambio,
                "vacios": vacios,
                "vacios_antes": antes["vacios"],
                "nuevas": nuevas,
                "estado": "revisar" if problemas else "normal",
            }
        )
    fichas.sort(key=lambda x: (x["estado"] == "normal", -(x["psi"] or 0)))
    return fichas, alertas, avisos


def _vacios(serie: pd.Series) -> float:
    if pd.api.types.is_numeric_dtype(serie) or pd.api.types.is_datetime64_any_dtype(serie):
        return float(serie.isna().mean())
    return float((texto_clave(serie) == SIN_DATO).mean())


def comparar_columna(
    antes: dict[str, Any], serie: pd.Series, filas_antes: int | None = None
) -> tuple[float | None, float]:
    """PSI contra el entrenamiento y parte de filas con categorías nuevas.

    Con pocas filas el PSI sale alto por puro azar: con 50 filas pasa de 0.10 ocho de cada diez
    veces sin que nada haya cambiado. Por eso vale 0 mientras no supere lo que el azar explica
    en 99 de cada 100 casos.
    """
    if antes["tipo"] == "calendario":
        return None, 0.0
    nuevas = 0.0
    if antes["tipo"] == "número":
        limpio = pd.to_numeric(serie, errors="coerce").dropna().to_numpy(dtype=float)
        filas = len(limpio)
        if filas < _MINIMO_PSI:
            return None, 0.0
        lugar = np.searchsorted(np.asarray(antes["bordes"]), limpio, side="right")
        ahora = np.bincount(lugar, minlength=len(antes["partes"])) / filas
        esperado = np.asarray(antes["partes"], dtype=float)
    else:
        if antes["tipo"] == "valores":
            valores = pd.to_numeric(serie, errors="coerce").dropna().map(lambda v: repr(float(v)))
        else:
            valores = texto_clave(serie)
        filas = len(valores)
        if filas < _MINIMO_PSI:
            return None, 0.0
        conteo = valores.value_counts(normalize=True)
        nombres = list(antes["partes"])
        conocidas = conteo.reindex(nombres, fill_value=0.0).to_numpy(dtype=float)
        previas = np.array([antes["partes"][n] for n in nombres], dtype=float)
        resto_antes = max(0.0, 1.0 - float(previas.sum()))
        resto_ahora = max(0.0, 1.0 - float(conocidas.sum()))
        nuevas = max(0.0, resto_ahora - resto_antes)
        ahora = np.append(conocidas, resto_ahora)
        esperado = np.append(previas, resto_antes)
    psi = indice_estabilidad(esperado, ahora, filas)
    return (psi if psi > _ruido(esperado, filas, filas_antes) else 0.0), nuevas


def _ruido(esperado: np.ndarray, filas: int, filas_antes: int | None) -> float:
    """PSI que se vería por azar, sin ningún cambio, en 99 de cada 100 casos."""
    from scipy.stats import chi2

    libres = max(1, int(np.count_nonzero(esperado)) - 1)
    return float(chi2.ppf(0.99, libres)) * (1 / filas + (1 / filas_antes if filas_antes else 0.0))


def indice_estabilidad(antes: np.ndarray, ahora: np.ndarray, filas: int) -> float:
    """PSI: 0 es idéntico, más de 0.10 es un cambio visible y más de 0.25, uno grande.

    Una clase vacía cuenta como media fila: con un valor casi cero, una sola clase vacía
    dispararía el índice.
    """
    usar = (antes > 0) | (ahora > 0)
    piso = 0.5 / filas
    a, b = np.maximum(antes[usar], piso), np.maximum(ahora[usar], piso)
    return float(((b - a) * np.log(b / a)).sum())
