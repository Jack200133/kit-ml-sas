"""Paso 7: ¿el modelo en producción sigue sirviendo?

Responde tres preguntas y termina en una recomendación:

1. **¿Acierta?** Compara lo que predijo con lo que ocurrió después, y con la línea base. Si las
   predicciones ya entregadas no están guardadas (un contenedor nuevo, por ejemplo), las vuelve
   a calcular con el mismo modelo y sólo para períodos que no vio al entrenar.
2. **¿Los datos de entrada se parecen a los del entrenamiento?** Mide el cambio (PSI), los
   vacíos, las filas y las categorías nuevas.
3. **¿Qué conviene hacer?** Revisar los datos si cambió la entrada, aunque también haya subido el
   error; reentrenar si subió el error y la entrada es la de siempre; nada si todo está en orden.

No depende de corridas anteriores ni cambia nada.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from . import campeon, datos, metricas, prediccion, salida, validacion
from .config import Monitoreo, Proyecto
from .datos import texto_clave
from .entrenamiento import con_real, evaluar_base, medir
from .errores import ErrorDatos
from .modelo import Modelo
from .periodos import Periodo

_MINIMO = 30  # con menos filas, un cambio de porcentajes es puro azar

RECOMENDACIONES = {
    "nada": "No hay que hacer nada: el modelo sigue dentro de lo acordado.",
    "esperar": "Faltan resultados reales posteriores al entrenamiento: habrá una primera medición "
    "cuando lleguen.",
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
    campeon.exigir_misma_fuente(ficha, historia.simulada)
    entrada = historia
    if p.sas.prediccion != p.sas.entrenamiento:
        entrada = datos.cargar(p, p.sas.prediccion, corte)
    hallazgos = datos.validar(p.datos, historia.df, p.tipo, historia.corte, en_marcha=True)
    datos.exigir_valida(hallazgos, "monitoreo")

    desempeno, de_desempeno = _desempeno(p, modelo, ficha, historia, anotar)
    entradas, de_entradas, avisos = _entradas(p, modelo, entrada)
    if de_desempeno and not p.es_pronostico:  # en pronóstico, _entradas ya mira varios períodos
        de_entradas += _entradas_medidas(p, modelo, historia, desempeno, entradas)
    # Un día sin nadie suele ser un feriado; una semana o un mes, una carga que falta.
    if p.datos.frecuencia != "diaria" and (
        huecos := [x for x in hallazgos if x.donde == datos.SIN_NADIE]
    ):
        hallazgos = [x for x in hallazgos if x not in huecos]
        de_entradas += [f"{x.donde}: {x.mensaje}. {x.que_hacer}" for x in huecos]
    avisos += [
        f"{x.donde}: {x.mensaje}" + (f". {x.que_hacer}" if x.que_hacer else "")
        for x in hallazgos
        if x.gravedad == "aviso"
    ]
    avisos += [x for b in (historia, entrada) for x in b.manifiesto.get("avisos", [])]

    alertas = [*de_desempeno, *de_entradas]
    malos = _periodos_malos(p, desempeno) if de_desempeno else []
    if de_desempeno and len(malos) != 1 and not de_entradas:
        recomendacion = "reentrenar"
    elif de_desempeno or de_entradas:
        recomendacion = "revisar_datos"
    elif not desempeno["periodos"]:
        recomendacion = "esperar"
    else:
        recomendacion = "nada"
    texto = RECOMENDACIONES[recomendacion]
    if de_desempeno and de_entradas and len(malos) != 1:
        # Reentrenar aquí le enseñaría al modelo nuevo los datos equivocados.
        texto = (
            "El error pasó el límite y además cambiaron los datos de entrada: revisa primero la "
            "extracción. Si los datos están bien, reentrena: mlsas reentrenar"
        )
    elif len(malos) == 1:
        texto = (
            f"El problema viene de un solo período, {malos[0]}: confirma que sus datos llegaron "
            "completos y si hubo algo fuera de lo común. Reentrena sólo si se repite."
        )
    resultado = {
        "caso": p.nombre,
        "corte": str(historia.corte),
        "datos_simulados": historia.simulada,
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
    tabla = _evaluadas(p, modelo, ficha, preparada, ultimo)
    if tabla.empty:
        return vacio, []

    fecha = p.datos.fecha
    normal = float(tabla.groupby(fecha)["real"].sum().median())
    periodos = []
    for marca, filas in tabla.groupby(fecha):
        medido = medir(filas, [principal], filas)[principal]
        periodos.append(
            {
                "periodo": str(datos.periodo_de(p.datos, marca)),
                "filas": len(filas),
                "modelo": medido,
                # Sin venta no hay WAPE. Un domingo cerrado, que ya se esperaba así, no es una
                # falla; una semana en que el modelo esperaba lo de siempre, sí.
                "vacio": not math.isfinite(medido) and filas["prediccion"].sum() > normal / 2,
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
        "fuente": _fuente(ventana["entregada"]),
    }
    return vacio, alertas


def _periodos_malos(p: Proyecto, d: dict[str, Any]) -> list[str]:
    """Períodos de la ventana que por sí solos pasan el límite o pierden contra la línea base.

    Una carga a medias arruina un período y con él el promedio. Reentrenar con eso le enseñaría
    el error al modelo, así que un solo período malo se investiga y dos ya son una tendencia.
    """
    cuantos = p.monitoreo.periodos_evaluacion
    if cuantos <= 1:  # el proyecto pidió decidir con un solo período
        return []
    return [
        x["periodo"]
        for x in d["periodos"][-cuantos:]
        if x["vacio"]
        or metricas.cumple(d["metrica"], x["modelo"], d["limite"]) is False
        or metricas.es_mejor(d["metrica"], x["base"], x["modelo"])
    ]


def _evaluadas(
    p: Proyecto, modelo: Modelo, ficha: dict[str, Any], df: pd.DataFrame, ultimo: Periodo
) -> pd.DataFrame:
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
        # Si el resultado tarda tres períodos en conocerse, el del primero después de entrenar
        # abarca dos que el modelo ya vio: medirse ahí sería hacerlo con parte de la respuesta.
        madura = max(1, p.datos.maduracion)
        periodo = ultimo
        while periodo.mas(-madura) >= desde and len(calculadas) < 26:
            origen = periodo.mas(-madura)
            calculadas.append(validacion.Corte(str(periodo), "monitoreo", origen, (periodo,)))
            periodo = periodo.mas(-1)
    if not calculadas:
        return pd.DataFrame()

    llave = [*p.llave, "horizonte"]
    partes = []
    for corte in reversed(calculadas):
        if receta.es_pronostico:
            tabla = modelo.predecir(df, corte.origen)
        else:
            _, evalua = validacion.separar(p, df, corte)
            if not evalua.any():
                continue
            tabla = modelo.estimador.predecir(df[evalua])
        tabla = con_real(receta, df, ultimo, prediccion.en_rango(p.datos, tabla), corte)
        if tabla.empty:
            continue
        de_base = evaluar_base(p, receta, df, corte, ultimo)
        columnas = [*llave, "prediccion"] + (["ingenuo"] if "ingenuo" in de_base else [])
        tabla = tabla.merge(
            de_base[columnas].rename(columns={"prediccion": "base"}), on=llave, how="inner"
        )
        partes.append(_usar_emitidas(p, tabla, emitidas, corte))
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()


def _fuente(entregada: pd.Series) -> str:
    if entregada.all():
        return "entregada"
    return "entregada y recalculada" if entregada.any() else "recalculada"


def _usar_emitidas(
    p: Proyecto, tabla: pd.DataFrame, emitidas: pd.DataFrame, corte: validacion.Corte
) -> pd.DataFrame:
    """Prefiere el número que de verdad se entregó, si se guardó para ese mismo origen."""
    tabla = tabla.assign(entregada=False)
    if emitidas.empty:
        return tabla
    llave = [*p.llave, "horizonte"]
    cuando = corte.origen if p.es_pronostico else corte.periodos[0]
    propias = emitidas[pd.to_datetime(emitidas["corte"]) == pd.Timestamp(cuando.inicio)]
    if propias.empty or any(c not in propias for c in llave):
        return tabla
    propias = propias[[*llave, "prediccion"]].rename(columns={"prediccion": "salio"}).copy()
    for columna in p.datos.entidad:
        propias[columna] = texto_clave(propias[columna])
    propias = propias.drop_duplicates(llave)
    unida = tabla.merge(propias, on=llave, how="left")
    unida["entregada"] = unida["salio"].notna()
    unida["prediccion"] = unida["salio"].fillna(unida["prediccion"])
    return unida.drop(columns="salio")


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
    fechas = sorted(df[d.fecha].unique())
    recientes = contadas = df[df[d.fecha].isin(fechas[-cuantos:])]
    if d.frecuencia == "diaria" and fechas:
        # Semanas completas, como la referencia: un sábado trae menos, y no es que falten filas.
        semanas = pd.Timedelta(weeks=math.ceil(cuantos / 7))
        contadas = df[df[d.fecha] > fechas[-1] - semanas]
        recientes = contadas if p.es_pronostico else recientes
    fichas, alertas, avisos = [], [], []

    normal = float(ref.get("filas_por_periodo") or 0)
    ahora = len(contadas) / max(1, contadas[d.fecha].nunique())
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
        ficha, problemas = _revisar_columna(columna, antes, recientes[columna], ref, m)
        alertas += [_frase(columna, x) for x in problemas]
        fichas.append(ficha)
    fichas.sort(key=lambda x: (x["estado"] == "normal", -(x["psi"] or 0)))
    return fichas, alertas, avisos


def _entradas_medidas(
    p: Proyecto,
    modelo: Modelo,
    base: datos.Base,
    desempeno: dict[str, Any],
    fichas: list[dict[str, Any]],
) -> list[str]:
    """Columnas que llegaron distintas en los períodos que se midieron, aunque hoy vengan bien.

    La base conserva esos meses: reentrenar con ellos le enseñaría el daño al modelo nuevo.
    """
    ref = modelo.referencia or {}
    medidos = [x["periodo"] for x in desempeno["periodos"]]
    medidos = medidos[-max(1, p.monitoreo.periodos_evaluacion) :]
    fechas = base.df[p.datos.fecha]
    de_cada_fila = fechas.map({x: str(datos.periodo_de(p.datos, x)) for x in fechas.unique()})
    de_columna = {x["columna"]: x for x in fichas}
    alertas = []
    for columna, antes in ref.get("columnas", {}).items():
        hoy = de_columna.get(columna)
        if hoy is None or hoy["estado"] == "revisar" or columna not in base.df:
            continue
        distintos, hallados = [], []
        for periodo in medidos:
            serie = base.df.loc[de_cada_fila == periodo, columna]
            _, problemas = _revisar_columna(columna, antes, serie, ref, p.monitoreo)
            if problemas:
                distintos.append(periodo)
                hallados = problemas
        if distintos:
            hoy["estado"] = "revisar"
            donde = f"{columna}, en {', '.join(distintos)}"
            alertas += [_frase(donde, x) for x in hallados]
    return alertas


def _revisar_columna(
    columna: str, antes: dict[str, Any], serie: pd.Series, ref: dict[str, Any], m: Monitoreo
) -> tuple[dict[str, Any], list[str]]:
    cambio, nuevas = comparar_columna(antes, serie, ref.get("filas"))
    vacios = _vacios(antes, serie)
    problemas = []
    if cambio is not None and cambio > m.psi_alerta:
        problemas.append(f"cambió su distribución (PSI {cambio:.2f}){_como_cambio(antes, serie)}")
    if len(serie) >= _MINIMO and vacios - antes["vacios"] > m.faltantes_alerta:
        problemas.append(f"vacíos: {antes['vacios']:.0%} antes, {vacios:.0%} ahora")
    if nuevas > 0.05:
        problemas.append(f"{nuevas:.0%} más de filas con valores nuevos o antes muy raros")
    ficha = {
        "columna": columna,
        "psi": cambio,
        "vacios": vacios,
        "vacios_antes": antes["vacios"],
        "nuevas": nuevas,
        "estado": "revisar" if problemas else "normal",
    }
    return ficha, problemas


def _frase(donde: str, problema: str) -> str:
    return f"{donde}: {problema}{'' if problema.endswith('?') else '.'}"


def _como_cambio(antes: dict[str, Any], serie: pd.Series) -> str:
    """Hacia dónde se movió una columna de números, y si parece otra unidad.

    Pasar de 0.15 a 15 es el daño más común en una fuente: nada falla y el modelo se equivoca.
    """
    if antes.get("media") is None:
        return ""
    valores = pd.to_numeric(serie, errors="coerce").dropna()
    media = float(valores.mean())
    texto = f": el promedio pasó de {salida.numero(antes['media'])} a {salida.numero(media)}"
    # Dos pistas, porque un monto enorme basta para mover una de ellas.
    pistas = [(media, antes["media"]), (float(valores.quantile(0.999)), antes.get("maximo"))]
    razones = [ahora / entonces for ahora, entonces in pistas if entonces]
    for veces in (100, 1000):
        cerca = [r for r in razones if 0.8 < r / veces < 1.25 or 0.8 < r * veces < 1.25]
        if cerca:
            lado = "mayores" if cerca[0] > 1 else "menores"
            return f"{texto}. Los valores son unas {veces:,} veces {lado}: ¿cambió la unidad?"
    return texto


def _vacios(antes: dict[str, Any], serie: pd.Series) -> float:
    if antes["tipo"] in ("número", "valores"):
        # Un texto que no se entiende como número le llega vacío al modelo.
        serie = pd.to_numeric(serie, errors="coerce")
    return float(datos.sin_valor(serie).mean())


def comparar_columna(
    antes: dict[str, Any], serie: pd.Series, filas_antes: int | None = None
) -> tuple[float | None, float]:
    """PSI contra el entrenamiento y parte de filas con categorías nuevas.

    Con pocas filas el PSI sale alto por puro azar: con 50 filas pasa de 0.10 ocho de cada diez
    veces sin que nada haya cambiado. Por eso vale 0 mientras el azar baste para explicarlo.
    """
    if antes["tipo"] in ("calendario", "pocos"):
        return None, 0.0
    nuevas = 0.0
    if antes["tipo"] == "número":
        limpio = pd.to_numeric(serie, errors="coerce").dropna().to_numpy(dtype=float)
        filas = len(limpio)
        if filas < _MINIMO:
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
        if filas < _MINIMO:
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
    azar = _es_azar(esperado, ahora, filas, filas_antes)
    return (0.0 if azar else indice_estabilidad(esperado, ahora, filas)), nuevas


def _es_azar(antes: np.ndarray, ahora: np.ndarray, filas: int, filas_antes: int | None) -> bool:
    """¿Una diferencia así saldría sin ningún cambio? (prueba ji cuadrada)

    Se exige 999 de cada 1,000: cada corrida mira muchas columnas, y con 99 de cada 100 habría
    una alarma falsa cada pocas semanas.
    """
    from scipy.stats import chi2

    libres = max(1, int(np.count_nonzero(antes)) - 1)
    equivalentes = 1 / (1 / filas + (1 / filas_antes if filas_antes else 0.0))
    distancia = ((ahora - antes) ** 2 / np.maximum(antes, 0.5 / filas)).sum()
    return bool(equivalentes * distancia < chi2.ppf(0.999, libres))


def indice_estabilidad(antes: np.ndarray, ahora: np.ndarray, filas: int) -> float:
    """PSI: 0 es idéntico, más de 0.10 es un cambio visible y más de 0.25, uno grande.

    Una clase vacía cuenta como media fila: con un valor casi cero, una sola clase vacía
    dispararía el índice.
    """
    usar = (antes > 0) | (ahora > 0)
    piso = 0.5 / filas
    a, b = np.maximum(antes[usar], piso), np.maximum(ahora[usar], piso)
    return float(((b - a) * np.log(b / a)).sum())
