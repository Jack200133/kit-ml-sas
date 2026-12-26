"""``mlsas estado``: qué sigue, aunque falten cosas o haya archivos dañados."""

from __future__ import annotations

import json
from datetime import date

import pytest
import yaml

from mlsas import campeon, config, correr, estado
from mlsas.errores import DatosNoListos, ErrorSAS

HOY = date(2025, 7, 8)  # junio ya cerró y pasó de sobra el margen


def _paso(p, numero: int, hoy: date = HOY) -> dict:
    return estado.revisar(p, hoy)["pasos"][numero - 1]


@pytest.fixture
def corrido(con_modelo, sas_falso):
    """Proyecto con la corrida de junio hecha y un despliegue preparado."""
    p = con_modelo("regresion")
    p.ruta("despliegue", "pc").mkdir(parents=True)
    p.ruta("despliegue", "pc", "correr.cmd").write_text("mlsas correr", encoding="utf-8")
    correr.correr(p, p.periodo("2025-06"))
    return p


def test_proyecto_vacio(tmp_path):
    (tmp_path / "proyecto.yaml").write_text(
        yaml.safe_dump({"caso": {"nombre": "x"}}), encoding="utf-8"
    )
    r = estado.revisar(config.cargar(tmp_path))
    assert [x["paso"] for x in r["pasos"]] == list(range(1, 9))
    assert r["siguiente"]["paso"] == 1 and r["siguiente"]["skill"] == "ml-definir-caso"
    assert _paso(config.cargar(tmp_path), 6)["evidencia"] == "sin corridas"


def test_todo_en_orden(corrido):
    (corrido.raiz / ".git").mkdir()
    (corrido.raiz / "AGENTS.md").touch()
    r = estado.revisar(corrido, HOY)
    assert r["siguiente"] is None, r["siguiente"]
    assert "2025-06 (bien); pc" in r["pasos"][5]["evidencia"]
    assert "reportes/monitoreo/2025-06/resumen.md" in r["pasos"][6]["evidencia"]


def test_nota_que_la_corrida_programada_dejo_de_correr(corrido):
    """El 1 de agosto cierra julio; el fin de semana de por medio todavía no es atraso."""
    assert _paso(corrido, 6, date(2025, 8, 3))["estado"] == "hecho"
    paso = _paso(corrido, 6, date(2025, 8, 4))
    assert paso["estado"] == "en curso" and "falta la del corte 2025-07" in paso["evidencia"]
    assert "detenida" in paso["siguiente"] and "pc" in paso["siguiente"]
    corrido.produccion.espera_dias = 10
    assert _paso(corrido, 6, date(2025, 8, 13))["estado"] == "hecho"
    assert _paso(corrido, 6, date(2025, 8, 14))["estado"] == "en curso"


@pytest.mark.parametrize(
    "error, dice",
    [
        (ErrorSAS("ERROR: no existe la tabla\n  renglón 2"), "falló: ERROR: no existe la tabla"),
        (DatosNoListos("La fuente llega a mayo."), "todavía no se pudo correr: La fuente"),
    ],
)
def test_dice_por_que_no_corrio(corrido, sas_falso, error, dice):
    sas_falso.fallas["extraer"] = error
    with pytest.raises(type(error)):
        correr.correr(corrido, corrido.periodo("2025-07"))
    paso = _paso(corrido, 6, date(2025, 8, 1))
    assert paso["estado"] == "en curso" and dice in paso["evidencia"]
    assert "renglón 2" not in paso["evidencia"]
    assert "reportes/corridas/2025-07/resumen.md" in paso["siguiente"]
    # Antes de que cierre julio, haberlo pedido no significa que la tarea ande mal.
    assert _paso(corrido, 6, HOY)["estado"] == "hecho"


@pytest.mark.parametrize("contenido", ["", "{", "[]", "{}", '{"corte": "2025-06"}'])
def test_reportes_danados_no_lo_tumban(corrido, contenido):
    danados = 0
    for archivo in corrido.ruta("reportes").rglob("*.json"):
        archivo.write_text(contenido, encoding="utf-8")
        danados += 1
    assert danados >= 3
    r = estado.revisar(corrido, HOY)
    assert r["pasos"][3]["estado"] == "hecho"  # hay modelo aprobado
    assert r["pasos"][5]["evidencia"] == "preparado: pc"
    assert r["pasos"][6]["evidencia"] == "sin monitoreo"


def test_un_reporte_danado_no_tapa_los_anteriores(corrido):
    nuevo = corrido.ruta("reportes/monitoreo/2025-07")
    nuevo.mkdir()
    (nuevo / "monitoreo.json").write_text("{", encoding="utf-8")
    assert "corte 2025-06" in _paso(corrido, 7)["evidencia"]


@pytest.mark.parametrize("contenido", ["version: [", "version: 1\n", "- a\n"])
def test_campeon_danado(corrido, contenido):
    campeon.ruta(corrido).write_text(contenido, encoding="utf-8")
    r = estado.revisar(corrido, HOY)
    assert r["pasos"][4]["estado"] == "en curso" and "campeon.yaml" in r["pasos"][4]["evidencia"]


def test_pide_reentrenar_solo_si_el_monitoreo_lo_dice(corrido):
    assert _paso(corrido, 8)["estado"] == "hecho"
    ruta = corrido.ruta("reportes/monitoreo/2025-06/monitoreo.json")
    m = json.loads(ruta.read_text(encoding="utf-8")) | {"recomendacion": "reentrenar"}
    ruta.write_text(json.dumps(m), encoding="utf-8")
    assert "mlsas reentrenar" in _paso(corrido, 8)["siguiente"]


def test_corte_con_otra_frecuencia(corrido):
    """Cambiar la frecuencia del proyecto deja reportes viejos con otro formato."""
    corrido.datos.frecuencia = "diaria"
    assert _paso(corrido, 6)["estado"] == "hecho"


def test_con_la_carpeta_de_trabajo_afuera(corrido, tmp_path, monkeypatch):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    corrido.ruta("reportes").rename(fuera / "reportes")
    monkeypatch.setenv("MLSAS_TRABAJO", str(fuera))
    assert (fuera / "reportes/monitoreo").as_posix() in _paso(corrido, 7)["evidencia"]
