"""``mlsas estado``: qué sigue, aunque falten cosas o haya archivos dañados."""

from __future__ import annotations

import json
import os
import shutil
from datetime import date

import pandas as pd
import pytest
import yaml
from conftest import comparar_con

from mlsas import campeon, cli, config, correr, datos, estado, monitoreo, promocion
from mlsas.errores import DatosNoListos, ErrorConfiguracion, ErrorSAS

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
    correr.correr(p, p.periodo("2025-06"), programada=True)
    return p


def _simular_todo(p) -> None:
    """Como quedaría el mismo proyecto si sus datos hubieran salido de la base de práctica."""
    corte = datos.cortes_disponibles(p, "historia")[-1]
    ruta = p.carpeta_datos("historia", corte) / "manifiesto.json"
    ruta.write_text(json.dumps({"metodo": "simulado"}), encoding="utf-8")
    [archivo] = p.ruta("reportes/entrenamiento").glob("*/resultados.json")
    de_los_datos = json.loads(archivo.read_text(encoding="utf-8"))["datos"]
    _cambiar(archivo, datos=de_los_datos | {"simulados": True})
    campeon.escribir(p, campeon.leer(p) | {"datos_simulados": True})
    for hecho in ("corridas/2025-06/corrida.json", "monitoreo/2025-06/monitoreo.json"):
        _cambiar(p.ruta("reportes", hecho), datos_simulados=True)
    _cambiar(p.ruta(".mlsas", correr.PROGRAMADA), simulado=True)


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


def test_una_corrida_a_mano_no_dice_que_corra_sola(corrido):
    """Pero tampoco tapa lo demás que falte: puede que corra en otro equipo."""
    corrido.ruta(".mlsas", correr.PROGRAMADA).unlink()
    correr.correr(corrido, corrido.periodo("2025-06"))
    paso = _paso(corrido, 6)
    assert paso["estado"] == "en curso" and "nunca ha corrido sola" in paso["evidencia"]
    (corrido.raiz / ".git").mkdir()
    (corrido.raiz / "AGENTS.md").touch()
    assert estado.revisar(corrido, HOY)["siguiente"]["paso"] == 6
    _con_alerta(corrido)
    assert estado.revisar(corrido, HOY)["siguiente"]["paso"] == 7


def test_la_practica_no_cuenta_cuando_hay_un_sas_de_verdad(corrido, monkeypatch):
    _simular_todo(corrido)
    monkeypatch.setenv("SAS_METODO", "simulado")
    r = estado.revisar(corrido, HOY)
    assert r["practica"] and {x["estado"] for x in r["pasos"][2:]} == {"hecho"}
    assert all("datos inventados" in r["pasos"][n]["evidencia"] for n in (2, 3, 4))
    monkeypatch.delenv("SAS_METODO")
    r = estado.revisar(corrido, HOY)
    assert not r["practica"]
    assert [x["estado"] for x in r["pasos"][2:]] == ["en curso", "falta", "falta"] * 2
    assert "mlsas extraer" in r["pasos"][2]["siguiente"]
    assert "sólo de práctica" in r["pasos"][3]["evidencia"]
    assert "no sirve con tu SAS" in r["pasos"][4]["evidencia"]
    assert r["pasos"][5]["siguiente"] == "Pruébalo: mlsas correr"
    # Lo provisional tampoco puede esperar: con los datos de verdad todavía no se entrena.
    corrido.crudo["caso"]["duenos"] = {"aprueba": "PROVISIONAL: Ana"}
    assert estado.revisar(corrido, HOY)["siguiente"]["paso"] == 1


def test_al_practicar_dice_como_pasar_al_sas_de_verdad(corrido, monkeypatch, capsys):
    _simular_todo(corrido)
    orden = ["estado", "--proyecto", str(corrido.raiz)]
    monkeypatch.setenv("SAS_METODO", "simulado")
    assert cli.principal(orden) == 0 and estado.DE_VERDAD in capsys.readouterr().out
    monkeypatch.delenv("SAS_METODO")
    assert cli.principal(orden) == 0 and estado.DE_VERDAD not in capsys.readouterr().out


def test_dice_que_falta_la_conexion(crear_proyecto, monkeypatch):
    """Con los programas listos, «extrae» no ayuda a quien todavía no puede entrar a SAS."""
    p = crear_proyecto("regresion")
    shutil.rmtree(p.ruta("datos"))
    programa = p.ruta("sas", "entrenamiento", "01_base.sas")
    programa.parent.mkdir(parents=True, exist_ok=True)
    programa.write_text("/* mlsas */", encoding="utf-8")
    paso = _paso(p, 3)
    assert "falta .env" in paso["evidencia"] and "mlsas diagnostico" in paso["siguiente"]
    monkeypatch.setenv("SAS_HOST", "sas.ejemplo")  # como lo da un servidor
    assert "mlsas extraer" in _paso(p, 3)["siguiente"]
    monkeypatch.delenv("SAS_HOST")
    p.ruta(".env").write_text("SAS_HOST=\n", encoding="utf-8")
    assert "falta .env" not in _paso(p, 3)["evidencia"]


def test_con_un_modelo_real_dejar_la_practica_encendida_se_nota(corrido, monkeypatch):
    monkeypatch.setenv("SAS_METODO", "simulado")
    campeon.escribir(corrido, campeon.leer(corrido) | {"datos_simulados": False})
    paso = _paso(corrido, 5)
    assert paso["estado"] == "en curso" and "SAS_METODO" in paso["siguiente"]


def test_una_propuesta_de_practica_no_tapa_a_la_real(corrido, monkeypatch):
    _simular_todo(corrido)
    [archivo] = corrido.ruta("reportes/entrenamiento").glob("*/resultados.json")
    r = json.loads(archivo.read_text(encoding="utf-8"))
    real = archivo.parent.with_name("29990101-000000")
    real.mkdir()
    de_verdad = r | {"version": real.name, "datos": r["datos"] | {"simulados": False}}
    (real / "resultados.json").write_text(json.dumps(de_verdad), encoding="utf-8")
    monkeypatch.setattr(estado, "propuestas", lambda p: [real.name, r["version"]])
    monkeypatch.setattr(estado, "es_de_practica", lambda p, v: v == r["version"])
    assert f"{real.name} propuesto" in _paso(corrido, 5)["evidencia"]
    monkeypatch.setattr(estado, "propuestas", lambda p: [r["version"]])
    assert _paso(corrido, 5)["siguiente"].endswith(f"mlsas proponer {real.name}")
    monkeypatch.setenv("SAS_METODO", "simulado")  # practicando, sí es la que espera
    campeon.ruta(corrido).unlink()
    assert f"{r['version']} propuesto" in _paso(corrido, 5)["evidencia"]


def test_la_falta_de_git_no_tapa_lo_urgente(corrido, crear_proyecto):
    """Se puede trabajar sin git; una alerta o una corrida que falló van antes."""
    assert estado.revisar(corrido, HOY)["siguiente"]["paso"] == 2
    _con_alerta(corrido)
    assert estado.revisar(corrido, HOY)["siguiente"]["paso"] == 7
    assert not _paso(crear_proyecto("regresion"), 2)["puede_esperar"]  # aún sin entrenar


def test_lo_provisional_se_confirma(corrido):
    (corrido.raiz / "docs").mkdir()
    acuerdo = corrido.raiz / "docs" / "caso.md"
    acuerdo.write_text("- **Error aceptable:** 0.25 (PROVISIONAL)\n", encoding="utf-8")
    paso = _paso(corrido, 1)
    assert paso["estado"] == "en curso" and "Error aceptable (docs/caso.md)" in paso["evidencia"]
    assert paso["puede_esperar"]  # ya se entrenó: no debe tapar lo que falte más adelante
    corrido.crudo["caso"]["duenos"] = {"aprueba": "PROVISIONAL: Ana"}
    acuerdo.unlink()
    assert "caso.duenos.aprueba" in _paso(corrido, 1)["evidencia"]
    corrido.crudo["caso"]["duenos"] = {"aprueba": "Ana"}
    assert _paso(corrido, 1)["estado"] == "hecho"


def test_nota_que_la_corrida_programada_dejo_de_correr(corrido):
    """El 1 de agosto cierra julio; el fin de semana de por medio todavía no es atraso."""
    assert _paso(corrido, 6, date(2025, 8, 3))["estado"] == "hecho"
    paso = _paso(corrido, 6, date(2025, 8, 4))
    assert paso["estado"] == "en curso" and "falta la del corte 2025-07" in paso["evidencia"]
    assert "detenida" in paso["siguiente"] and "pc" in paso["siguiente"]
    corrido.produccion.espera_dias = 10
    assert _paso(corrido, 6, date(2025, 8, 13))["estado"] == "hecho"
    assert _paso(corrido, 6, date(2025, 8, 14))["estado"] == "en curso"
    # Desplegada en otro lado, aquí nunca corrió sola: no se detuvo, y no tapa lo demás.
    corrido.ruta(".mlsas", correr.PROGRAMADA).unlink()
    paso = _paso(corrido, 6, date(2025, 8, 14))
    assert paso["puede_esperar"] and "detenida" not in paso["siguiente"]
    assert "falta la del corte 2025-07" in paso["evidencia"]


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


def test_una_falla_antes_de_empezar_no_pasa_por_la_corrida_anterior(corrido, monkeypatch):
    """Sin esto decía «(bien), sola el» con la hora de la que falló."""
    monkeypatch.setenv("SAS_METODO", "simulado")
    campeon.escribir(corrido, campeon.leer(corrido) | {"datos_simulados": False})
    with pytest.raises(ErrorConfiguracion):
        correr.correr(corrido, corrido.periodo("2025-06"), programada=True)
    paso = _paso(corrido, 6)
    assert paso["estado"] == "en curso" and "aprendió de tu SAS" in paso["evidencia"]
    monkeypatch.delenv("SAS_METODO")
    assert _paso(corrido, 6)["estado"] == "en curso"  # la marca era de práctica: aún no corre sola
    with pytest.raises(ErrorConfiguracion):
        corrido.metrica.aceptable = None
        correr.correr(corrido, corrido.periodo("2025-06"), programada=True)
    assert "falló antes de empezar" in _paso(corrido, 6)["evidencia"]
    corrido.metrica.aceptable = 12
    assert correr.correr(corrido, corrido.periodo("2025-06"))["repetida"]
    assert _paso(corrido, 6)["estado"] == "hecho"


def test_dice_la_falla_mas_reciente(corrido, sas_falso):
    """Falló a la mitad; la siguiente programada falla antes de empezar, por otra causa."""
    junio = corrido.periodo("2025-06")
    sas_falso.fallas["extraer"] = ErrorSAS("no existe la tabla")
    with pytest.raises(ErrorSAS):
        correr.correr(corrido, junio, forzar=True, programada=True)
    assert "no existe la tabla" in _paso(corrido, 6)["evidencia"]
    _cambiar(corrido.ruta("reportes/corridas/2025-06/corrida.json"), cuando="2025-07-01T06:00:00")
    corrido.metrica.aceptable = None
    with pytest.raises(ErrorConfiguracion):
        correr.correr(corrido, junio, programada=True)
    evidencia = _paso(corrido, 6)["evidencia"]
    assert "falló antes de empezar" in evidencia and "no existe la tabla" not in evidencia


def test_un_corte_sin_vigilar_no_se_da_por_hecho(corrido, monkeypatch):
    def falla(*_):
        raise ValueError("x")

    viejo = corrido.ruta("reportes/monitoreo/2025-06/monitoreo.json")
    os.utime(viejo, (1e9, 1e9))
    with monkeypatch.context() as m:
        m.setattr(monitoreo, "monitorear", falla)
        correr.correr(corrido, corrido.periodo("2025-06"), forzar=True)
    for medido in ("2025-06", "2025-05"):  # hay uno, pero de antes de esta corrida
        _cambiar(viejo, corte=medido)
        os.utime(viejo, (1e9, 1e9))
        paso = _paso(corrido, 7)
        assert paso["estado"] == "en curso" and "No se pudo monitorear" in paso["evidencia"]
        assert paso["siguiente"].endswith("mlsas monitorear --corte 2025-06")
    monitoreo.monitorear(corrido, corrido.periodo("2025-06"))
    assert _paso(corrido, 7)["estado"] == "hecho"


def test_dice_si_lo_ultimo_que_corrio_fue_otro_modelo(corrido):
    assert "ya no está en uso" not in _paso(corrido, 6)["evidencia"]
    campeon.escribir(corrido, campeon.leer(corrido) | {"version": "v9"})
    assert "ya no está en uso" in _paso(corrido, 6)["evidencia"]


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
    paso = _paso(corrido, 8)
    assert paso["estado"] == "hecho" and "primero hay que revisar los datos" in paso["evidencia"]
    _con_alerta(corrido)
    assert "mlsas reentrenar" in _paso(corrido, 8)["siguiente"]


def test_una_alerta_va_antes_que_programar_la_corrida(corrido):
    preparado = corrido.ruta("despliegue/pc/correr.cmd")
    preparado.unlink()
    (corrido.raiz / ".git").mkdir()
    (corrido.raiz / "AGENTS.md").touch()
    siguiente = estado.revisar(corrido, HOY)["siguiente"]["siguiente"]
    assert siguiente.startswith("Prográmala: mlsas desplegar") and "otro equipo" in siguiente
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
    assert "mlsas promover v2 --aprobado-por" in _paso(corrido, 8)["siguiente"]
    monkeypatch.setattr(estado, "tiene_servidor", lambda p: True)
    assert "pull request de la rama modelo/v2" in _paso(corrido, 8)["siguiente"]
    monkeypatch.undo()
    comparar_con(corrido, "v2", actual, campeon.SIN_COMPARACION)
    assert _paso(corrido, 8)["siguiente"].endswith('mlsas proponer v2 --motivo "..."')
    comparar_con(corrido, "v2", "otro")  # se comparó con un modelo que ya no está en uso
    assert _paso(corrido, 8)["estado"] == "hecho"


def test_una_propuesta_sin_comparar_tambien_espera(corrido, monkeypatch, guardar_candidato):
    """La hizo otra persona o GitHub Actions: en este equipo no hay ni reporte ni candidato."""
    monkeypatch.setattr(estado, "propuestas", lambda p: ["v2", "2001"])
    paso = _paso(corrido, 8)
    assert paso["estado"] == "en curso" and "v2 propuesto" in paso["evidencia"]
    guardar_candidato(corrido, "v2")
    assert _paso(corrido, 8)["siguiente"].endswith("mlsas comparar v2")
    # Una rama más vieja que el modelo en uso compitió con el anterior.
    monkeypatch.setattr(estado, "propuestas", lambda p: ["2001"])
    assert _paso(corrido, 8)["estado"] == "hecho"


def test_un_intento_que_no_mejora_no_borra_lo_que_espera(corrido, monkeypatch):
    actual = campeon.leer(corrido)["version"]
    comparar_con(corrido, "v2", actual)
    comparar_con(corrido, "v3", actual, "mantener")
    assert _paso(corrido, 8)["siguiente"].endswith("mlsas proponer v2")
    # Con datos más nuevos, el último intento manda, salvo que el otro ya esté propuesto.
    for version, corte in (("v2", "2025-04"), ("v3", "2025-06")):
        _cambiar(corrido.ruta(f"reportes/comparacion/{version}/comparacion.json"), corte=corte)
    assert "se intentó con v3" in _paso(corrido, 8)["evidencia"]
    monkeypatch.setattr(estado, "propuestas", lambda p: ["v2"])
    assert "v2 propuesto" in _paso(corrido, 8)["evidencia"]


def test_si_mejora_pero_no_cumple_el_comando_lleva_motivo(corrido, guardar_candidato):
    guardar_candidato(corrido, "v2", "no_apto", mejor_que=campeon.leer(corrido)["version"])
    paso = _paso(corrido, 8)
    assert "pero no cumple lo acordado" in paso["evidencia"]
    assert paso["siguiente"].endswith('mlsas proponer v2 --motivo "..."')


def test_un_candidato_que_nadie_comparo_se_nota(corrido, guardar_candidato):
    actual = campeon.leer(corrido)["version"]
    [archivo] = corrido.ruta("reportes/entrenamiento").glob("*/resultados.json")
    shutil.copytree(archivo.parent, archivo.parent.with_name("v2"))
    nuevo = archivo.parent.with_name("v2") / "resultados.json"
    _cambiar(nuevo, version="v2")
    guardar_candidato(corrido, "v2")
    assert _paso(corrido, 8)["siguiente"].endswith("mlsas comparar v2")
    _cambiar(nuevo, veredicto="no_apto")
    assert _paso(corrido, 8)["estado"] == "hecho"
    _cambiar(nuevo, veredicto="apto")
    comparar_con(corrido, "v2", actual, "mantener")
    assert "se intentó con v2" in _paso(corrido, 8)["evidencia"]


def test_lo_que_se_retiro_no_se_vuelve_a_proponer(corrido, monkeypatch, guardar_candidato):
    actual = campeon.leer(corrido)["version"]
    guardar_candidato(corrido, "v2", mejor_que=actual)
    promocion.promover(corrido, "v2", "Ana Prueba")
    promocion.regresar(corrido, "Ana Prueba", "resultados absurdos")
    for ramas in ([], ["v2"]):
        monkeypatch.setattr(estado, "propuestas", lambda p, ramas=ramas: ramas)
        paso = _paso(corrido, 8)
        assert paso["estado"] == "hecho"
        assert paso["evidencia"] == "v2 ya estuvo en uso y se quitó: resultados absurdos"


def test_si_cambia_lo_acordado_manda_lo_de_hoy(corrido):
    """Endurecerlo quita el visto bueno; aflojarlo después de ver el resultado no lo da."""
    campeon.ruta(corrido).unlink()
    [archivo] = corrido.ruta("reportes/entrenamiento").glob("*/resultados.json")
    corrido.metrica.aceptable = 0.5
    paso = _paso(corrido, 4)
    assert paso["estado"] == "en curso" and "no cumple" in paso["evidencia"]
    assert "valor aceptable (0.5); cuando se entrenó, lo aceptable era 12.00" in paso["evidencia"]
    assert _paso(corrido, 5)["siguiente"].endswith("mlsas proponer VERSION")
    corrido.metrica.aceptable = 50
    _cambiar(archivo, veredicto="no_apto", motivos=["mae alto."])
    paso = _paso(corrido, 4)
    assert paso["estado"] == "en curso" and "hoy es 50.00" in paso["evidencia"]
    assert "no lo vuelve apto" in paso["evidencia"]
    _cambiar(archivo, veredicto="apto")
    assert _paso(corrido, 4)["estado"] == "hecho"
    corrido.metrica.principal = "rmse"
    assert "se midió con MAE y hoy proyecto.yaml pide RMSE" in _paso(corrido, 4)["evidencia"]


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
    assert paso["estado"] == "en curso"
    assert f"mlsas promover {version} --aprobado-por" in paso["siguiente"]  # sin GitHub


def test_si_el_ultimo_entrenamiento_no_es_el_mejor_lo_dice(corrido):
    """Tras probar varias ideas, el último suele ser una que se descartó."""
    campeon.ruta(corrido).unlink()
    [bueno] = corrido.ruta("reportes/entrenamiento").glob("*/resultados.json")
    r = json.loads(bueno.read_text(encoding="utf-8"))
    otro = bueno.parent.with_name("29990101-000000")
    otro.mkdir()
    peores = [c | {"validacion": {"mae": 99.0}} for c in r["candidatos"]]
    (otro / "resultados.json").write_text(
        json.dumps(r | {"version": otro.name, "candidatos": peores}), encoding="utf-8"
    )
    sigue = _paso(corrido, 5)["siguiente"]
    assert f"mlsas proponer {otro.name}. Ojo: es el último, no el mejor" in sigue
    assert f"{r['version']} salió mejor en validación" in sigue and "contra 99" in sigue
    # Si el último no cumple, el que sí cumple cierra el paso 4 y es el que se propone.
    _cambiar(otro / "resultados.json", veredicto="no_apto")
    paso = _paso(corrido, 4)
    assert paso["estado"] == "hecho" and f"{r['version']} sí cumple" in paso["evidencia"]
    assert f"mlsas proponer {r['version']}. No es el último" in _paso(corrido, 5)["siguiente"]
    _cambiar(otro / "resultados.json", datos=r["datos"] | {"sha256": "otros datos"})
    assert _paso(corrido, 4)["estado"] == "en curso"
    _cambiar(otro / "resultados.json", veredicto="apto")
    assert "Ojo" not in _paso(corrido, 5)["siguiente"]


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
    assert "git switch main" in paso["siguiente"]  # sin GitHub no hay pull request que aprobar
    monkeypatch.setattr(estado, "tiene_servidor", lambda p: True)
    assert _paso(corrido, 5)["siguiente"] == "Aprueba el pull request"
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
