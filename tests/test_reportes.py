"""Los reportes HTML: se abren sin internet y no ejecutan ni pierden lo que traen los datos."""

from __future__ import annotations

import math
import re
from html.parser import HTMLParser

import pytest

from mlsas import campeon, entrenamiento, graficos, metricas, monitoreo, reportes

MALO = "<script>alert(1)</script>\"'&|"


class _Lector(HTMLParser):
    """Comprueba que las etiquetas cierren y junta scripts, direcciones y texto."""

    def __init__(self, texto: str) -> None:
        super().__init__()
        self.abiertas: list[str] = []
        self.scripts, self.direcciones, self.texto = 0, [], ""
        self.feed(texto)

    def handle_starttag(self, etiqueta, atributos):
        if etiqueta not in ("meta", "br"):
            self.abiertas.append(etiqueta)
        self.scripts += etiqueta == "script"
        self.direcciones += [v for k, v in atributos if k in ("src", "href", "data")]
        assert not [k for k, _ in atributos if k.startswith("on")]

    def handle_startendtag(self, etiqueta, atributos):
        pass

    def handle_endtag(self, etiqueta):
        assert self.abiertas.pop() == etiqueta

    def handle_data(self, datos):
        self.texto += datos


def _leer(html: str) -> _Lector:
    lector = _Lector(html)
    assert lector.abiertas == [] and lector.scripts == 1  # sólo el guion propio
    assert lector.direcciones == []
    assert not re.search(r"https?://|@import|url\(", html)
    assert not re.search(r"[=,\"> ](nan|inf)\b", html, re.I), "un número sin valor en el dibujo"
    return lector


@pytest.mark.parametrize("tipo", ["pronostico", "regresion", "clasificacion"])
def test_reportes_de_verdad(con_modelo, tipo):
    p = con_modelo(tipo)
    corte = "2025-09-01" if tipo == "pronostico" else "2025-06"
    r = monitoreo.monitorear(p, p.periodo(corte))
    texto = _leer((r["carpeta"] / "reporte.html").read_text(encoding="utf-8")).texto
    assert "Sin novedades" in texto and r["recomendacion_texto"] in texto
    assert texto.index("Sin novedades") < texto.index("reciente")
    [entrenado] = p.ruta("reportes/entrenamiento").iterdir()
    texto = _leer((entrenado / "reporte.html").read_text(encoding="utf-8")).texto
    assert "Cumple lo acordado" in texto


def test_un_reporte_con_datos_inventados_lo_dice_arriba(con_modelo):
    """El reporte se reenvía sin contexto: quien lo recibe no vio el proyecto."""
    p = con_modelo("regresion")
    manifiesto = p.ruta("datos/crudo/historia/2025-06/manifiesto.json")
    manifiesto.write_text('{"metodo": "simulado"}', encoding="utf-8")
    campeon.escribir(p, campeon.leer(p) | {"datos_simulados": True})
    r = monitoreo.monitorear(p, p.periodo("2025-06"))
    texto = _leer((r["carpeta"] / "reporte.html").read_text(encoding="utf-8")).texto
    assert texto.index(reportes.DATOS_SIMULADOS) < texto.index("Sin novedades")
    resumen = (r["carpeta"] / "resumen.md").read_text(encoding="utf-8").splitlines()
    assert resumen[0].startswith("# ") and resumen[2] == f"**{reportes.DATOS_SIMULADOS}**"


def test_todo_texto_ajeno_va_escapado(con_modelo, tmp_path):
    p = con_modelo("regresion")
    r = monitoreo.monitorear(p, p.periodo("2025-06"))
    p.caso.nombre = MALO
    r |= {"alertas": [MALO], "avisos": [MALO], "recomendacion_texto": MALO, "estado": "atencion"}
    r["entradas"][0]["columna"] = MALO
    r["desempeno"]["ventana"] = MALO
    r["campeon"]["version"] = MALO
    reportes.monitoreo(p, r, tmp_path)
    html = (tmp_path / "reporte.html").read_text(encoding="utf-8")
    assert _leer(html).texto.count(MALO) >= 5


def test_los_avisos_dicen_tambien_que_hacer(con_modelo):
    p = con_modelo("regresion")
    [version] = [x["version"] for x in entrenamiento.listar(p)]
    r = entrenamiento.cargar_resultados(p, version)
    r["avisos"] = [
        {"gravedad": "aviso", "donde": "cortes", "mensaje": "faltó un mes", "que_hacer": "Súbelo."},
        {"gravedad": "aviso", "donde": "R2", "mensaje": "demasiado bueno", "que_hacer": ""},
    ]
    assert "- cortes: faltó un mes. Súbelo.\n- R2: demasiado bueno\n" in (
        reportes.resumen_entrenamiento(p, r)
    )


def test_graficos_con_nombres_y_valores_raros():
    formato = graficos.Formato and (lambda v: metricas.texto("mae", v))
    partes = [
        graficos.barras(MALO, [MALO, "b"], [math.nan, 2.0], formato, referencia=("x", 3.0)),
        graficos.barras("t", ["a"], [0.0], formato),
        graficos.barras("t", [], [], formato),
        graficos.lineas(MALO, [MALO], [("A", "modelo", [1.0])], formato),
        graficos.lineas(
            "t",
            ["1", "2", "3"],
            [("A", "modelo", [math.nan, 1.0, 1.0]), ("B", "base", [math.nan] * 3)],
            formato,
            limite=(MALO, 5.0),
        ),
        graficos.lineas("t", ["1"], [("A", "modelo", [math.nan])], formato),
        graficos.lineas("t", ["1", "2"], [("A", "modelo", [0.0, 0.0])], formato),
        graficos.lineas("t", ["1", "2"], [("A", "modelo", [-5.0, -1.0])], formato),
    ]
    html = graficos.pagina(MALO, "".join(partes))
    assert _leer(html).texto.count(MALO) >= 3


def test_cada_grafico_trae_su_tabla_y_su_leyenda():
    html = graficos.lineas(
        "MAE por mes",
        ["2025-01", "2025-02"],
        [("Modelo", "modelo", [1.0, 2.0]), ("Línea base", "base", [3.0, 4.0])],
        lambda v: f"{v:.1f}",
        limite=("Límite", 5.0),
    )
    assert html.count("<tr>") == 4 and 'class="leyenda"' in html and "Límite: 5.0" in html


def test_resumen_de_entrenamiento(con_modelo):
    p = con_modelo("clasificacion")
    [version] = [x["version"] for x in entrenamiento.listar(p)]
    texto = reportes.resumen_entrenamiento(p, entrenamiento.cargar_resultados(p, version))
    assert "**Cumple lo acordado.** AUC" in texto and "(ganador)" in texto
    v = p.validacion
    assert f"con {v.cortes} cortes de validación y se midió en {v.prueba} de prueba" in texto
