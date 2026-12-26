"""``mlsas estado``: qué sigue, aunque falten cosas o haya archivos dañados."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest
import yaml
from conftest import comparar_con

from mlsas import campeon, config, correr, estado
from mlsas.errores import DatosNoListos, ErrorSAS

HOY = date(2025, 7, 8)  # junio ya cerró y pasó de sobra el margen


def _paso(p, numero: int, hoy: date = HOY) -> dict:
    return estado.revisar(p, hoy)["pasos"][numero - 1]


def _cambiar(ruta, **valores) -> None:
    ficha = json.loads(ruta.read_text(encoding="utf-8"))
    ruta.write_text(json.dumps(ficha | valores), encoding="utf-8")


def _con_alerta(p, recomendacion: str = "reentrenar") -> None:
    ruta = p.ruta("reportes/monitoreo/2025-06/monitoreo.json")
    _cambiar(ruta, estado="atencion", recomendacion=recomendacion, recomendacion_texto="Haz algo.")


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
    _con_alerta(corrido, "revisar_datos")
    assert _paso(corrido, 8)["estado"] == "hecho"
    _con_alerta(corrido)
    assert "mlsas reentrenar" in _paso(corrido, 8)["siguiente"]


def test_una_alerta_va_antes_que_programar_la_corrida(corrido):
    preparado = corrido.ruta("despliegue/pc/correr.cmd")
    preparado.unlink()
    (corrido.raiz / ".git").mkdir()
    (corrido.raiz / "AGENTS.md").touch()
    assert estado.revisar(corrido, HOY)["siguiente"]["siguiente"] == "Prográmala: mlsas desplegar"
    _con_alerta(corrido)
    sigue = estado.revisar(corrido, HOY)["siguiente"]
    assert sigue["paso"] == 7 and sigue["skill"] == "ml-monitorear"
    assert sigue["siguiente"] == "Lee reportes/monitoreo/2025-06/resumen.md. Haz algo."


@pytest.mark.parametrize("corte, atendida", [("2025-05", False), ("2025-06", True)])
def test_una_alerta_queda_atendida_al_reentrenar_con_esos_datos(corrido, corte, atendida):
    """Si el nuevo no resultó mejor, insistir en reentrenar sería dar vueltas."""
    _con_alerta(corrido)
    comparar_con(corrido, "v2", campeon.leer(corrido)["version"], "mantener")
    _cambiar(corrido.ruta("reportes/comparacion/v2/comparacion.json"), corte=corte)
    pasos = [_paso(corrido, n) for n in (7, 8)]
    assert [x["estado"] for x in pasos] == (["hecho"] * 2 if atendida else ["en curso", "falta"])
    if atendida:
        assert "v2" in pasos[1]["evidencia"] and "sigue el actual" in pasos[1]["evidencia"]


def test_al_aprobar_otro_modelo_la_alerta_del_anterior_ya_no_cuenta(corrido):
    _con_alerta(corrido)
    campeon.escribir(corrido, campeon.leer(corrido) | {"version": "v9"})
    assert [_paso(corrido, n)["estado"] for n in (7, 8)] == ["hecho", "hecho"]
    assert "modelo anterior" in _paso(corrido, 7)["evidencia"]


def test_un_candidato_mejor_espera_decision(corrido, monkeypatch):
    actual = campeon.leer(corrido)["version"]
    comparar_con(corrido, "v2", actual)
    assert _paso(corrido, 8)["siguiente"].endswith("mlsas proponer v2")
    monkeypatch.setattr(estado, "propuestas", lambda p: ["v2"])
    assert "rama modelo/v2" in _paso(corrido, 8)["siguiente"]
    monkeypatch.undo()
    comparar_con(corrido, "v2", actual, campeon.SIN_COMPARACION)
    assert _paso(corrido, 8)["siguiente"].endswith('mlsas proponer v2 --motivo "..."')
    comparar_con(corrido, "v2", "otro")  # se comparó con un modelo que ya no está en uso
    assert _paso(corrido, 8)["estado"] == "hecho"


def test_un_entrenamiento_que_no_cumple_no_cierra_el_paso(corrido):
    campeon.ruta(corrido).unlink()
    assert _paso(corrido, 4)["estado"] == "hecho" and _paso(corrido, 5)["estado"] == "falta"
    [archivo] = corrido.ruta("reportes/entrenamiento").glob("*/resultados.json")
    r = json.loads(archivo.read_text(encoding="utf-8")) | {"veredicto": "no_apto"}
    archivo.write_text(json.dumps(r), encoding="utf-8")
    paso = _paso(corrido, 4)
    assert paso["estado"] == "en curso" and "no cumple" in paso["evidencia"]
    assert _paso(corrido, 5)["siguiente"].endswith("mlsas proponer VERSION")
    assert _paso(corrido, 8)["estado"] == "falta"  # sin modelo no hay qué reentrenar


def test_dice_que_version_proponer_y_reconoce_la_propuesta(corrido, monkeypatch):
    campeon.ruta(corrido).unlink()
    [archivo] = corrido.ruta("reportes/entrenamiento").glob("*/resultados.json")
    version = archivo.parent.name
    assert _paso(corrido, 5)["siguiente"].endswith(f"mlsas proponer {version}")
    # Quien aprueba puede pedir uno que no cumple. Ya propuesto, no hay que volver a entrenar.
    _cambiar(archivo, veredicto="no_apto")
    monkeypatch.setattr(estado, "propuestas", lambda p: [version])
    assert _paso(corrido, 4)["estado"] == "hecho"
    paso = _paso(corrido, 5)
    assert paso["estado"] == "en curso" and f"rama modelo/{version}" in paso["siguiente"]


def test_una_base_que_no_se_puede_usar_no_cierra_el_paso(crear_proyecto):
    p = crear_proyecto("regresion")
    assert _paso(p, 3)["estado"] == "hecho"
    archivo = p.ruta("datos/crudo/historia/2025-02/base.parquet")
    df = pd.read_parquet(archivo)
    pd.concat([df, df.head(3)]).to_parquet(archivo)
    paso = _paso(p, 3)
    assert paso["estado"] == "en curso" and "no se puede usar" in paso["evidencia"]
    assert "mlsas datos validar" in paso["siguiente"]
    archivo.write_bytes(b"cortado a la mitad")
    assert _paso(p, 3)["estado"] == "en curso"


def test_una_propuesta_no_es_una_aprobacion(corrido, monkeypatch):
    ficha = campeon.leer(corrido)
    campeon.escribir(corrido, ficha | {"aprobacion": {"medio": "pull request"}})
    monkeypatch.setattr(estado, "rama_actual", lambda p: "modelo/v2")
    paso = _paso(corrido, 5)
    assert paso["estado"] == "en curso" and "sin aprobar" in paso["evidencia"]
    monkeypatch.setattr(estado, "rama_actual", lambda p: "main")
    assert _paso(corrido, 5)["estado"] == "hecho"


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
