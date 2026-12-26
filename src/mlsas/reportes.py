"""Reportes de entrenamiento, comparación y monitoreo.

De cada uno salen dos archivos: ``reporte.html`` (autocontenido, para abrir con doble clic o
publicar) y ``resumen.md`` (texto corto, para el pull request, el correo o el chat). Ninguno
lleva filas de datos: sólo agregados.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd

from . import graficos, metricas, salida
from .config import Proyecto

NOMBRE_CANDIDATO = {
    "hgb": "Árboles (scikit-learn)",
    "lightgbm": "Árboles (LightGBM)",
    "lineal": "Modelo lineal",
}
NOMBRE_BASE = {
    "ultimo": "repetir el último período",
    "estacional": "repetir el mismo período del ciclo anterior",
    "media_movil": "promedio de los últimos períodos",
    "columna": "la estimación que se usa hoy",
    "mediana": "la mediana de siempre",
    "media": "el promedio de siempre",
    "tasa": "la tasa promedio",
}

DATOS_SIMULADOS = "Datos inventados (SAS_METODO=simulado): sirven para practicar, no para decidir."


def _formato(nombre: str) -> Callable[[float], str]:
    return lambda v: metricas.texto(nombre, v)


def _compacto(valor: float) -> str:
    if not math.isfinite(valor):
        return "—"
    absoluto = abs(valor)
    for limite, letra in ((1e9, "MM"), (1e6, "M"), (1e4, "K")):
        if absoluto >= limite:
            divisor = {"MM": 1e9, "M": 1e6, "K": 1e3}[letra]
            return f"{valor / divisor:,.1f}".rstrip("0").rstrip(".") + letra
    if absoluto >= 100 or valor == round(valor):
        return f"{valor:,.0f}"
    return f"{valor:,.2f}" if absoluto < 10 else f"{valor:,.1f}"


def _total(valor: float) -> str:
    """Con todas sus cifras, para compararlo con otro reporte."""
    return f"{valor:,.0f}" if abs(valor) >= 100 else _compacto(valor)


def _avisos(avisos: list[Any]) -> list[str]:
    textos = []
    for a in avisos:
        x = a if isinstance(a, dict) else vars(a)
        que_hacer = str(x.get("que_hacer") or "")
        textos.append(f"{x['donde']}: {x['mensaje']}{'. ' if que_hacer else ''}{que_hacer}")
    return textos


def _debajo(texto: str) -> str:
    """Renglón gris con los datos de identificación."""
    return f'<p class="tenue">{graficos.escape(texto)}</p>'


def _escribir(
    carpeta: Path, titulo: str, cuerpo: str, resumen: str, simulados: bool = False
) -> None:
    if simulados:
        cuerpo = graficos.estado("aviso", DATOS_SIMULADOS) + cuerpo
        encabezado, _, resto = resumen.partition("\n")
        resumen = f"{encabezado}\n\n**{DATOS_SIMULADOS}**\n{resto}"
    salida.escribir_texto(carpeta / "reporte.html", graficos.pagina(titulo, cuerpo))
    salida.escribir_texto(carpeta / "resumen.md", resumen)


# --- entrenamiento --------------------------------------------------------------------------


def _contra_la_base(mejora: str) -> tuple[str, str, str]:
    """La cifra «36.3% menos error», con las palabras en la nota: en grande no caben."""
    numero, separa, palabras = mejora.partition("% ")
    nota = "mismos períodos y casos"
    if separa:
        return "Contra la línea base", f"{numero}%", f"{palabras}, {nota}"
    return "Contra la línea base", mejora, nota


def _corte_por_corte(r: dict[str, Any]) -> dict[str, tuple[float, float]]:
    """Lo que midieron el ganador y la línea base en cada corte, en la métrica principal."""
    principal = r["metrica"]["principal"]
    ganador = next(c for c in r["candidatos"] if c["nombre"] == r["ganador"])
    base = {x["corte"]: _num(x.get(principal)) for x in r["linea_base"]["por_corte"]}
    return {
        x["corte"]: (_num(x.get(principal)), base[x["corte"]])
        for x in [*ganador["por_corte"], *r["prueba_por_corte"]]
    }


def _en_cuantos_gana(r: dict[str, Any]) -> str:
    """Un buen promedio puede venir de un solo corte: esto dice si gana casi siempre."""
    principal, medidos = r["metrica"]["principal"], _corte_por_corte(r)
    pares = [medidos[c["nombre"]] for c in r["cortes"] if c["uso"] == "validacion"]
    pares = [par for par in pares if all(map(math.isfinite, par))]
    if not pares:
        return ""
    ganados = sum(metricas.es_mejor(principal, *par) for par in pares)
    if len(pares) == 1:
        return (
            f"{'Le gana' if ganados else 'No le gana'} a la línea base en el corte de validación."
        )
    return f"Le gana a la línea base en {ganados} de {len(pares)} cortes de validación."


def entrenamiento(
    p: Proyecto, r: dict[str, Any], predicciones: pd.DataFrame, carpeta: Path
) -> None:
    """Reporte de un entrenamiento, a partir de ``resultados.json``."""
    principal = r["metrica"]["principal"]
    formato = _formato(principal)
    valor, base = r["prueba"].get(principal), r["linea_base"]["prueba"].get(principal)
    apto = r["veredicto"] == "apto"
    ganador = NOMBRE_CANDIDATO.get(r["ganador"], r["ganador"])
    titulo = f"{p.nombre}: entrenamiento {r['version']}"
    aceptable = r["metrica"]["aceptable"]

    partes = [
        f"<h1>{graficos.escape(p.nombre)}</h1>",
        _debajo(f"Entrenamiento {r['version']}, datos hasta {r['entrenado_hasta']}"),
        graficos.estado(
            "bien" if apto else "mal", "Cumple lo acordado" if apto else "No cumple lo acordado"
        ),
        graficos.cifras(
            [
                (f"{principal.upper()} en prueba", formato(valor), "con períodos que no vio"),
                ("Línea base", formato(base), NOMBRE_BASE.get(r["linea_base"]["metodo"], "")),
                _contra_la_base(metricas.texto_mejora(principal, valor, base)),
                ("Valor aceptable", metricas.texto(principal, aceptable), "acordado antes"),
            ]
        ),
        f'<p class="tenue">{graficos.escape(metricas.EXPLICACION[principal])}</p>',
        graficos.lista(r["motivos"]),
        "<h2>Candidatos</h2>",
        graficos.barras(
            f"{principal.upper()} en validación, por candidato",
            [NOMBRE_CANDIDATO.get(c["nombre"], c["nombre"]) for c in r["candidatos"]],
            [_num(c["validacion"].get(principal)) for c in r["candidatos"]],
            formato,
            f"Ganó: {ganador}. "
            + ("Menos es mejor. " if principal in metricas.MENOR_ES_MEJOR else "Más es mejor. ")
            + _en_cuantos_gana(r),
            principal.upper(),
            ("Línea base", _num(r["linea_base"]["validacion"].get(principal))),
        ),
    ]
    partes += [_grafico_tiempo(p, predicciones), _grafico_por_venir(p, r)]
    if r["por_horizonte"]:
        partes.append(
            graficos.lineas(
                f"{principal.upper()} según qué tan lejos se pronostica",
                [str(x["horizonte"]) for x in r["por_horizonte"]],
                [
                    ("Modelo", "modelo", [_num(x["modelo"]) for x in r["por_horizonte"]]),
                    ("Línea base", "base", [_num(x["base"]) for x in r["por_horizonte"]]),
                ],
                formato,
                "Períodos hacia adelante, en los cortes de prueba.",
                encabezado="Períodos adelante",
            )
        )
    if r["por_nivel"] and not p.es_pronostico:
        fmt = _formato("wape") if p.tipo == "clasificacion" else _compacto
        partes.append(
            graficos.lineas(
                "Predicción contra realidad, en diez grupos",
                [str(x["grupo"]) for x in r["por_nivel"]],
                [
                    ("Predicción", "modelo", [_num(x["prediccion"]) for x in r["por_nivel"]]),
                    ("Real", "real", [_num(x["real"]) for x in r["por_nivel"]]),
                ],
                fmt,
                "Del grupo con menor predicción (1) al de mayor (10). Las líneas deben ir juntas.",
                encabezado="Grupo",
            )
        )
    importancias = [(n, v) for n, v in r["importancias"].items() if v > 0][:12]
    if importancias:
        en_puntos = principal in metricas.EN_PORCENTAJE
        partes += [
            "<h2>Qué usa el modelo</h2>",
            graficos.barras(
                "Cuánto empeora al desordenar cada variable",
                [n for n, _ in importancias],
                [v for _, v in importancias],
                (lambda v: f"{v * 100:.1f} pts") if en_puntos else _compacto,
                "No dice que la variable cause el resultado, sólo que el modelo se apoya en ella.",
                "Pérdida",
            ),
        ]
    if r["por_segmento"]:
        peor = sorted(
            r["por_segmento"],
            key=lambda x: (
                -metricas.mejora(principal, _num(x["base"]), _num(x["modelo"]))
                if math.isfinite(_num(x["modelo"]))
                else 0
            ),
        )
        partes += [
            "<h2>Dónde acierta y dónde falla</h2>",
            '<div class="tarjeta">',
            graficos.tabla_html(
                ["Segmento", "Filas", "Modelo", "Línea base"],
                [
                    [
                        f"{x['columna']}: {x['valor']}",
                        f"{x['filas']:,}",
                        formato(_num(x["modelo"])),
                        formato(_num(x["base"])),
                    ]
                    for x in peor
                ],
                [1, 2, 3],
            ),
            "</div>",
        ]
    if r["avisos"]:
        partes += ["<h2>Para revisar</h2>", graficos.lista(_avisos(r["avisos"]))]
    d, medidos = r["datos"], _corte_por_corte(r)
    partes += [
        "<h2>Cómo se midió</h2>",
        '<div class="tarjeta">',
        graficos.tabla_html(
            ["Corte", "Para qué", "Períodos", "Modelo", "Línea base"],
            [
                [
                    c["nombre"],
                    "elegir" if c["uso"] == "validacion" else "reportar",
                    c["descripcion"],
                    *map(formato, medidos[c["nombre"]]),
                ]
                for c in r["cortes"]
            ],
            [3, 4],
        ),
        "</div>",
        "<h2>Para repetirlo</h2>",
        graficos.lista(
            [
                f"Datos: {d['filas']:,} filas, {d['casos']:,} casos, de {d['desde']} a "
                f"{d['hasta']} (huella {d['sha256'][:12]}).",
                f"Variables: huella {r['variables_sha256'][:12]}. Semilla {p.modelo.semilla}.",
                "Versiones: " + ", ".join(f"{k} {v}" for k, v in r["versiones"].items()) + ".",
            ]
        ),
    ]
    _escribir(
        carpeta, titulo, "".join(partes), resumen_entrenamiento(p, r), r["datos"].get("simulados")
    )


def _num(valor: Any) -> float:
    return float(valor) if valor is not None else math.nan


def _grafico_tiempo(p: Proyecto, t: pd.DataFrame) -> str:
    """Total real, del modelo y de la línea base por período evaluado."""
    fecha = p.datos.fecha
    # Si dos cortes pronostican el mismo período, vale el que se hizo desde más cerca.
    if p.es_pronostico:
        cerca = t.groupby(fecha)["horizonte"].transform("min")
        t = t[t["horizonte"] == cerca]
    columnas = ["prediccion", "real", "linea_base"]
    como = "mean" if p.tipo == "clasificacion" else "sum"
    por_fecha = t.groupby(fecha)[columnas].agg(como)
    if len(por_fecha) < 2:
        return ""
    formato = _formato("wape") if p.tipo == "clasificacion" else _compacto
    unidad = f" ({p.datos.unidad})" if p.datos.unidad and p.tipo != "clasificacion" else ""
    que = "Promedio" if p.tipo == "clasificacion" else "Total"
    patron = "%Y-%m" if p.datos.frecuencia == "mensual" else "%Y-%m-%d"
    return "<h2>Contra lo que pasó</h2>" + graficos.lineas(
        f"{que} por período{unidad}",
        [f.strftime(patron) for f in por_fecha.index],
        [
            ("Modelo", "modelo", list(por_fecha["prediccion"])),
            ("Real", "real", list(por_fecha["real"])),
            ("Línea base", "base", list(por_fecha["linea_base"])),
        ],
        formato,
        "Sólo períodos que el modelo no había visto.",
    )


_EN_EL_RESUMEN = 14  # períodos por venir que caben en el pull request


def _grafico_por_venir(p: Proyecto, r: dict[str, Any]) -> str:
    """Los últimos totales reales y, a continuación, los que pronostica."""
    sigue = r.get("por_venir") or {}
    if not sigue.get("periodos"):
        return ""
    antes, despues = sigue["recientes"], sigue["periodos"]
    unidad = f" ({p.datos.unidad})" if p.datos.unidad else ""
    faltan_antes, faltan_despues = [math.nan] * len(antes), [math.nan] * len(despues)
    return "<h2>Lo que pronostica</h2>" + graficos.lineas(
        f"Total por período{unidad}: lo último que pasó y lo que sigue",
        [x["periodo"] for x in (*antes, *despues)],
        [
            ("Modelo", "modelo", faltan_antes + [_num(x["modelo"]) for x in despues]),
            ("Real", "real", [_num(x["real"]) for x in antes] + faltan_despues),
            ("Línea base", "base", faltan_antes + [_num(x["base"]) for x in despues]),
        ],
        _compacto,
        f"Al corte {sigue['desde']}, para {sigue['casos']:,} casos. ¿Tiene sentido? "
        + _al_pie(despues),
    )


def _al_pie(despues: list[dict[str, Any]]) -> str:
    cierres = [x["periodo"] for x in despues if x["modelo"] == 0]
    texto = "Son totales: la lista de cada caso sale con mlsas predecir, cuando alguien lo apruebe."
    return f"En cero, los días de cierre ({', '.join(cierres)}). {texto}" if cierres else texto


def _tabla_por_venir(r: dict[str, Any]) -> list[str]:
    """Lo mismo en Markdown, para quien aprueba en el pull request."""
    sigue = r.get("por_venir") or {}
    despues = sigue.get("periodos") or []
    if not despues:
        return []
    antes = sigue["recientes"][-max(3, min(7, len(despues))) :]
    filas = [[x["periodo"], _total(_num(x["real"])), "", ""] for x in antes]
    filas += [
        [x["periodo"], "", *(_total(_num(x[quien])) for quien in ("modelo", "base"))]
        for x in despues[:_EN_EL_RESUMEN]
    ]
    resto = len(despues[_EN_EL_RESUMEN:])
    return [
        f"Lo que pronostica al corte {sigue['desde']}, para {sigue['casos']:,} casos, después de "
        "lo último que pasó:",
        "",
        salida.tabla(["período", "real", "modelo", "línea base"], filas),
        "",
        *([f"Los otros {resto} están en el reporte.", ""] if resto else []),
        _al_pie(despues),
        "",
    ]


def resumen_entrenamiento(p: Proyecto, r: dict[str, Any]) -> str:
    """Texto corto con el resultado, en Markdown."""
    principal = r["metrica"]["principal"]
    valor, base = r["prueba"].get(principal), r["linea_base"]["prueba"].get(principal)
    lineas = [
        f"# {p.nombre}: entrenamiento {r['version']}",
        "",
        f"**{'Cumple' if r['veredicto'] == 'apto' else 'No cumple'} lo acordado.** "
        f"{principal.upper()} {metricas.texto(principal, valor)} en prueba, contra "
        f"{metricas.texto(principal, base)} de la línea base "
        f"({NOMBRE_BASE.get(r['linea_base']['metodo'], '')}): "
        f"{metricas.texto_mejora(principal, valor, base)}. "
        f"Valor aceptable: {metricas.texto(principal, r['metrica']['aceptable'])}.",
    ]
    if r["motivos"]:
        lineas += ["", *(f"- {m}" for m in r["motivos"])]
    filas = [
        [
            c["nombre"] + (" (ganador)" if c["nombre"] == r["ganador"] else ""),
            *(metricas.texto(m, c["validacion"].get(m)) for m in r["candidatos"][0]["validacion"]),
        ]
        for c in r["candidatos"]
    ]
    filas.append(
        [
            "línea base",
            *(
                metricas.texto(m, r["linea_base"]["validacion"].get(m))
                for m in r["candidatos"][0]["validacion"]
            ),
        ]
    )
    lineas += [
        "",
        "Resultados en validación:",
        "",
        salida.tabla(["candidato", *r["candidatos"][0]["validacion"]], filas),
        "",
    ]
    if en_cuantos := _en_cuantos_gana(r):
        lineas += [en_cuantos, ""]
    lineas += _tabla_por_venir(r)
    if r["avisos"]:
        lineas += ["Para revisar:", "", *(f"- {x}" for x in _avisos(r["avisos"])), ""]
    usos = [c["uso"] for c in r["cortes"]]
    lineas.append(
        f"Datos hasta {r['entrenado_hasta']}: {r['datos']['filas']:,} filas, "
        f"{r['datos']['casos']:,} casos. Se eligió con {usos.count('validacion')} cortes de "
        f"validación y se midió en {usos.count('prueba')} de prueba, que no influyeron en la "
        "elección."
    )
    return "\n".join(lineas) + "\n"


# --- comparación ----------------------------------------------------------------------------


def comparacion(p: Proyecto, c: dict[str, Any], carpeta: Path) -> None:
    """Reporte de campeón contra retador."""
    principal = c["metrica"]
    formato = _formato(principal)
    cambiar = c["recomendacion"] == "cambiar"
    certeza, pedida = c["probabilidad"], c["certeza_pedida"]
    partes = [
        f"<h1>{graficos.escape(p.nombre)}: ¿cambiar el modelo?</h1>",
        _debajo(f"Actual {c['campeon']['version']} contra nuevo {c['retador']['version']}"),
        graficos.estado(
            "bien" if cambiar else "aviso",
            "Se recomienda cambiar" if cambiar else "Se recomienda mantener el actual",
        ),
        graficos.cifras(
            [
                ("Modelo actual", formato(_num(c["campeon"]["valor"])), c["campeon"]["candidato"]),
                ("Modelo nuevo", formato(_num(c["retador"]["valor"])), c["retador"]["candidato"]),
                (
                    "El nuevo tiene",
                    metricas.texto_mejora(principal, c["retador"]["valor"], c["campeon"]["valor"]),
                    f"se pide mejorar {c['mejora_minima']:.0%}",
                ),
                (
                    "Certeza de que mejora",
                    # Si no alcanza, que el redondeo no la haga parecer igual a la pedida.
                    f"{certeza:.0%}" if certeza >= pedida else f"{int(certeza * 100)}%",
                    f"se pide {pedida:.0%}; gana en {c['cortes_ganados']} de "
                    f"{len(c['por_corte'])} cortes",
                ),
            ]
        ),
        graficos.lista(c["motivos"]),
        graficos.lineas(
            f"{principal.upper()} por corte",
            [x["periodos"] for x in c["por_corte"]],
            [
                ("Modelo nuevo", "modelo", [_num(x["retador"]) for x in c["por_corte"]]),
                ("Modelo actual", "real", [_num(x["campeon"]) for x in c["por_corte"]]),
                ("Línea base", "base", [_num(x["base"]) for x in c["por_corte"]]),
            ],
            formato,
            "Los tres se miden en los mismos períodos y casos.",
            encabezado="Corte",
        ),
        _segmentos_comparados(c, formato),
        f'<p class="tenue">{graficos.escape(c["explicacion"])}</p>',
        "<p><strong>La decisión es de una persona.</strong> Este reporte sólo recomienda.</p>",
    ]
    _escribir(
        carpeta,
        f"{p.nombre}: comparación de modelos",
        "".join(partes),
        resumen_comparacion(p, c),
        c.get("datos_simulados"),
    )


def _segmentos_comparados(c: dict[str, Any], formato: Any) -> str:
    """Los grupos donde el nuevo más pierde van primero: son los que hay que discutir."""
    segmentos = sorted(c.get("por_segmento") or [], key=lambda x: x["mejora"])
    if not segmentos:
        return ""
    filas = [
        [
            f"{x['columna']}: {x['valor']}",
            f"{x['filas']:,}",
            formato(_num(x["campeon"])),
            formato(_num(x["retador"])),
            f"{x['mejora']:+.1%}",
        ]
        for x in segmentos[:20]
    ]
    return "<h2>Por grupo, del que más empeora al que más mejora</h2>" + graficos.tabla_html(
        ["Grupo", "Filas", "Actual", "Nuevo", "Mejora"], filas, numericas=(1, 2, 3, 4)
    )


def resumen_comparacion(p: Proyecto, c: dict[str, Any]) -> str:
    principal = c["metrica"]
    filas = [
        [
            x["periodos"],
            metricas.texto(principal, x["campeon"]),
            metricas.texto(principal, x["retador"]),
            metricas.texto(principal, x["base"]),
        ]
        for x in c["por_corte"]
    ]
    recomendacion = "cambiar al nuevo" if c["recomendacion"] == "cambiar" else "mantener el actual"
    lineas = [
        f"# {p.nombre}: modelo actual contra nuevo",
        "",
        f"**Recomendación: {recomendacion}.** {principal.upper()} "
        f"{metricas.texto(principal, c['retador']['valor'])} el nuevo "
        f"({c['retador']['version']}, {c['retador']['candidato']}) contra "
        f"{metricas.texto(principal, c['campeon']['valor'])} el actual "
        f"({c['campeon']['version']}, {c['campeon']['candidato']}): "
        f"{metricas.texto_mejora(principal, c['retador']['valor'], c['campeon']['valor'])}.",
        "",
        *(f"- {m}" for m in c["motivos"]),
        "",
        salida.tabla(["períodos", "actual", "nuevo", "línea base"], filas),
        "",
        c["explicacion"],
        "",
        "La decisión es de una persona.",
    ]
    return "\n".join(lineas) + "\n"


# --- monitoreo ------------------------------------------------------------------------------

_ESTADOS = {
    "bien": ("bien", "Sin novedades"),
    "atencion": ("mal", "Necesita atención"),
    "sin_evaluar": ("aviso", "Todavía no se puede evaluar"),
}


_FUENTES = {
    "entregada": "con lo que se entregó",
    "recalculada": "recalculadas con el mismo modelo",
    "entregada y recalculada": "una parte, recalculada con el mismo modelo",
}


def monitoreo(p: Proyecto, m: dict[str, Any], carpeta: Path) -> None:
    """Reporte de cómo va el modelo en producción."""
    d = m["desempeno"]
    principal = d["metrica"]
    formato = _formato(principal)
    tipo, texto = _ESTADOS[m["estado"]]
    partes = [
        f"<h1>{graficos.escape(p.nombre)}: cómo va el modelo</h1>",
        _debajo(
            f"Corte {m['corte']}, modelo {m['campeon']['version']} "
            f"entrenado hasta {m['campeon']['entrenado_hasta']}"
        ),
        graficos.estado(tipo, texto),
        f"<p><strong>{graficos.escape(m['recomendacion_texto'])}</strong></p>",
    ]
    if m["alertas"]:
        partes += ["<h2>Alertas</h2>", graficos.lista(m["alertas"])]
    if d["periodos"]:
        partes.append(
            graficos.cifras(
                [
                    (f"{principal.upper()} reciente", formato(_num(d["valor"])), d["ventana"]),
                    ("Línea base", formato(_num(d["base"])), "mismos períodos y casos"),
                    ("Límite de alerta", formato(_num(d["limite"])), "definido en proyecto.yaml"),
                    ("Filas evaluadas", f"{d['filas']:,}", _FUENTES.get(d["fuente"], "")),
                ]
            )
        )
        partes.append(_debajo(metricas.EXPLICACION[principal]))
    if len(d["periodos"]) > 1:
        partes.append(
            graficos.lineas(
                f"{principal.upper()} por período",
                [x["periodo"] for x in d["periodos"]],
                [
                    ("Modelo", "modelo", [_num(x["modelo"]) for x in d["periodos"]]),
                    ("Línea base", "base", [_num(x["base"]) for x in d["periodos"]]),
                ],
                formato,
                "Predicción contra lo que ocurrió, después de entrenar el modelo.",
                ("Límite", d["limite"]) if d["limite"] is not None else None,
            )
        )
    if m["entradas"]:
        partes += [
            "<h2>Datos de entrada</h2>",
            '<p class="tenue">El cambio (PSI) compara los datos nuevos con los del entrenamiento: '
            "menos de 0.10 es normal, más de 0.25 es un cambio grande.</p>",
            '<div class="tarjeta">',
            graficos.tabla_html(
                ["Columna", "Estado", "Cambio (PSI)", "Vacíos ahora", "Vacíos antes"],
                [
                    [
                        x["columna"],
                        x["estado"],
                        "—" if x["psi"] is None else f"{x['psi']:.2f}",
                        f"{x['vacios']:.1%}",
                        f"{x['vacios_antes']:.1%}",
                    ]
                    for x in m["entradas"]
                ],
                [2, 3, 4],
            ),
            "</div>",
        ]
    if m["avisos"]:
        partes += ["<h2>Para revisar</h2>", graficos.lista(m["avisos"])]
    _escribir(
        carpeta,
        f"{p.nombre}: monitoreo",
        "".join(partes),
        resumen_monitoreo(p, m),
        m.get("datos_simulados"),
    )


def resumen_monitoreo(p: Proyecto, m: dict[str, Any]) -> str:
    d = m["desempeno"]
    lineas = [
        f"# {p.nombre}: monitoreo del corte {m['corte']}",
        "",
        f"**{_ESTADOS[m['estado']][1]}.** {m['recomendacion_texto']}",
        "",
    ]
    if d["periodos"]:
        lineas.append(
            f"- {d['metrica'].upper()} {metricas.texto(d['metrica'], d['valor'])} "
            f"({d['ventana']}); línea base {metricas.texto(d['metrica'], d['base'])}; "
            f"límite {metricas.texto(d['metrica'], d['limite'])}."
        )
    lineas += [f"- ALERTA: {a}" for a in m["alertas"]]
    lineas += [f"- {a}" for a in m["avisos"]]
    if lineas[-1]:
        lineas.append("")
    lineas.append(f"Modelo {m['campeon']['version']}.")
    return "\n".join(lineas) + "\n"
