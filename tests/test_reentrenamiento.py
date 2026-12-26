"""Reentrenar recomienda; nunca cambia el modelo."""

from __future__ import annotations

import pytest

from mlsas import campeon, promocion, reentrenamiento


@pytest.fixture
def proyecto(crear_proyecto):
    return crear_proyecto("regresion", modelo={"candidatos": ["lineal"]})


def test_sin_modelo_en_produccion_decide_lo_acordado(proyecto):
    r = reentrenamiento.reentrenar(proyecto)
    assert r["recomendacion"] == "cambiar" and r["comparacion"] is None
    assert r["siguiente"].endswith(f"mlsas proponer {r['version']}")
    assert campeon.leer(proyecto) is None


def test_si_no_cumple_lo_acordado_no_se_recomienda(proyecto):
    proyecto.metrica.aceptable = 0.01
    r = reentrenamiento.reentrenar(proyecto)
    assert (r["veredicto"], r["recomendacion"]) == ("no_apto", "mantener")
    assert "no alcanza el valor aceptable" in r["motivos"][0]


def test_la_misma_receta_con_los_mismos_datos_no_cambia_nada(proyecto):
    primero = reentrenamiento.reentrenar(proyecto)["version"]
    promocion.promover(proyecto, primero, "Ana Prueba")
    r = reentrenamiento.reentrenar(proyecto)
    assert r["recomendacion"] == "mantener" and r["siguiente"] == "Se mantiene el modelo actual."
    assert any("misma receta" in m for m in r["motivos"])
    assert campeon.leer(proyecto)["version"] == primero


def test_uno_de_practica_no_compite_con_el_que_aprendio_de_tu_sas(proyecto):
    primero = reentrenamiento.reentrenar(proyecto)["version"]
    promocion.promover(proyecto, primero, "Ana Prueba")
    campeon.escribir(proyecto, campeon.leer(proyecto) | {"datos_simulados": True})
    r = reentrenamiento.reentrenar(proyecto)
    assert r["recomendacion"] == "cambiar" and r["comparacion"] is None
    assert "es de práctica" in r["motivos"][0]


def test_si_mejora_pero_no_cumple_se_pide_el_motivo(proyecto, monkeypatch):
    primero = reentrenamiento.reentrenar(proyecto)["version"]
    promocion.promover(proyecto, primero, "Ana Prueba")
    proyecto.metrica.aceptable = 0.01
    monkeypatch.setattr(
        reentrenamiento.comparacion,
        "comparar",
        lambda *_: {"recomendacion": "cambiar", "motivos": ["Mejora 20%."]},
    )
    r = reentrenamiento.reentrenar(proyecto)
    assert r["veredicto"] == "no_apto"
    assert r["siguiente"].endswith(f'mlsas proponer {r["version"]} --motivo "..."')
