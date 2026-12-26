"""La corrida periódica: qué hace si algo falla en cada paso, y que se pueda repetir."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from mlsas import (
    campeon,
    candado,
    cli,
    correr,
    estado,
    extraccion,
    monitoreo,
    notificar,
    prediccion,
    salida,
)
from mlsas.errores import (
    DatosNoListos,
    EnMarcha,
    ErrorConexion,
    ErrorConfiguracion,
    ErrorDatos,
    ErrorSAS,
    SASNoDisponible,
)

CORTE = "2025-06"
TABLA = {"tabla_sas": "TRABAJO.PRED"}


@pytest.fixture
def avisos(monkeypatch):
    enviados = []

    def enviar(titulo, texto, alerta, adjuntos=None):
        enviados.append((titulo, texto, alerta))
        return []

    monkeypatch.setattr(notificar, "enviar", enviar)
    return enviados


@pytest.fixture
def proyecto(con_modelo, sas_falso, avisos):
    return con_modelo("regresion", produccion=TABLA)


def _correr(p, **opciones):
    return correr.correr(p, p.periodo(CORTE), **opciones)


def _ficha(p) -> dict:
    return json.loads((p.ruta("reportes/corridas", CORTE) / "corrida.json").read_text("utf-8"))


# --- cuando todo sale bien ------------------------------------------------------------------


def test_corrida_completa(proyecto, sas_falso, avisos):
    r = _correr(proyecto)
    assert sas_falso.llamadas == ["abrir", "extraer", "publicar", "cerrar"]
    assert r["estado"] == "bien" and not r["repetida"] and r["publicada"]["filas"] == 160
    assert r["monitoreo"]["valor"] is not None
    texto = (r["carpeta"] / "resumen.md").read_text(encoding="utf-8")
    assert "160 casos" in texto and "Publicado en TRABAJO.PRED" in texto
    [(titulo, _, alerta)] = avisos
    assert titulo == f"clientes-regresion: corte {CORTE}" and not alerta


def test_repetir_no_hace_nada(proyecto, sas_falso, avisos):
    _correr(proyecto)
    sas_falso.llamadas.clear()
    r = _correr(proyecto)
    assert r["repetida"] and r["prediccion"]["filas"] == 160
    assert sas_falso.llamadas == [] and len(avisos) == 1
    assert not _correr(proyecto, forzar=True)["repetida"]
    assert sas_falso.llamadas == ["abrir", "extraer", "publicar", "cerrar"]


@pytest.mark.parametrize("falla", [False, True])
def test_queda_dicho_que_la_llamo_el_programador(proyecto, sas_falso, falla):
    """Aunque falle: lo que se quiere saber es si alguien la llama a su hora."""
    marca = proyecto.ruta(".mlsas", correr.PROGRAMADA)
    _correr(proyecto, publicar=False)
    assert not marca.exists()
    if falla:
        sas_falso.fallas["extraer"] = ErrorSAS("ERROR: no existe la tabla")
        with pytest.raises(ErrorSAS):
            _correr(proyecto, programada=True)
    else:
        _correr(proyecto, programada=True)
    dicho = json.loads(marca.read_text("utf-8"))
    assert dicho["cuando"].startswith("20") and dicho["simulado"] is False
    assert dicho["error"] == ("ERROR: no existe la tabla" if falla else "")
    if falla:
        assert _ficha(proyecto)["datos_simulados"] is False
        sas_falso.fallas.clear()
        _correr(proyecto)  # a mano, ya arreglada
        assert correr.llamada(proyecto)["error"] == ""


def test_un_modelo_de_practica_no_decide_con_tu_sas(proyecto, sas_falso, monkeypatch):
    """Ni al revés: el error de dejar SAS_METODO=simulado en .env no se nota de otra forma."""
    sas_falso.llamadas.clear()
    monkeypatch.setenv("SAS_METODO", "simulado")
    with pytest.raises(ErrorConfiguracion, match="estos datos son los de práctica"):
        _correr(proyecto)
    campeon.escribir(proyecto, campeon.leer(proyecto) | {"datos_simulados": True})
    monkeypatch.setenv("SAS_METODO", "iom")
    with pytest.raises(ErrorConfiguracion, match="sólo sirve para practicar"):
        _correr(proyecto)
    assert "extraer" not in sas_falso.llamadas  # se sabe antes de pasar horas extrayendo


def test_sin_corte_usa_el_ultimo_cerrado(proyecto, monkeypatch, capsys):
    p = proyecto
    assert str(correr.corte_actual(p, date(2025, 7, 1))) == CORTE
    monkeypatch.setattr(correr, "corte_actual", lambda p: p.periodo(CORTE))
    assert cli.principal(["correr", "--proyecto", str(p.raiz), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["corte"] == CORTE


def test_sin_publicar_y_despues_programada(proyecto, sas_falso):
    """Una prueba con --sin-publicar no cuenta como la corrida del corte."""
    assert _correr(proyecto, publicar=False)["publicada"] is None
    assert _correr(proyecto, publicar=False)["repetida"]
    r = _correr(proyecto)
    assert not r["repetida"] and r["publicada"]


def test_sin_extraer_ni_publicar_no_abre_sas(proyecto, sas_falso):
    _correr(proyecto, extraer=False, publicar=False)
    assert sas_falso.llamadas == []


def test_una_salida_de_otro_modelo_no_cuenta_como_corrida(proyecto):
    _correr(proyecto)
    manifiesto = proyecto.ruta("datos/salida", CORTE, "manifiesto.json")
    otro = json.loads(manifiesto.read_text("utf-8")) | {"modelo": "otro"}
    manifiesto.write_text(json.dumps(otro), encoding="utf-8")
    assert not _correr(proyecto)["repetida"]


def test_una_corrida_sin_terminar_no_cuenta(con_modelo, sas_falso, avisos):
    """Sin tabla en SAS no hay publicación que delate que faltó algo: lo dice el estado."""
    p = con_modelo("regresion")
    _correr(p)
    archivo = p.ruta("reportes/corridas", CORTE, "corrida.json")
    archivo.write_text(json.dumps(_ficha(p) | {"estado": correr.EN_MARCHA}), encoding="utf-8")
    assert not _correr(p)["repetida"] and _correr(p)["repetida"]


def test_con_dos_conjuntos_extrae_los_dos(con_dos_conjuntos, sas_falso, avisos, monkeypatch):
    pedidos = []
    monkeypatch.setattr(extraccion, "extraer", lambda p, cual, *a, **k: pedidos.append(cual))
    r = _correr(con_dos_conjuntos)
    assert pedidos == ["actual", "historia"]
    assert r["estado"] == "bien" and r["prediccion"]["filas"] == 160 and r["monitoreo"]["valor"]


def test_una_alerta_se_avisa_una_vez(proyecto, monkeypatch, capsys):
    """La corrida se programa todos los días: sólo la primera sale con 3."""
    real = monitoreo.monitorear
    monkeypatch.setattr(
        monitoreo,
        "monitorear",
        lambda *a: real(*a) | {"estado": "atencion", "alertas": ["MAE alto."]},
    )
    orden = ["correr", "--proyecto", str(proyecto.raiz), "--corte", CORTE]
    assert cli.principal(orden) == 3
    assert "ALERTA: MAE alto." in capsys.readouterr().out
    assert cli.principal(orden) == 0
    assert "no se repitió" in capsys.readouterr().out


# --- cuando algo falla ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "paso, error, codigo, estado",
    [
        ("abrir", SASNoDisponible("SAS no responde."), 4, "pendiente"),
        ("abrir", ErrorConexion("Clave rechazada."), 2, "fallo"),
        ("extraer", ErrorSAS("ERROR en 01.sas"), 1, "fallo"),
        ("extraer", DatosNoListos("La fuente llega hasta mayo."), 4, "pendiente"),
        ("publicar", ErrorSAS("No se pudo insertar."), 1, "fallo"),
    ],
)
def test_falla_en_sas(proyecto, sas_falso, avisos, capsys, paso, error, codigo, estado):
    sas_falso.fallas[paso] = error
    orden = ["correr", "--proyecto", str(proyecto.raiz), "--corte", CORTE, "--json"]
    assert cli.principal(orden) == codigo
    leido = capsys.readouterr()
    assert json.loads(leido.out)["error"] == error.mensaje and error.mensaje in leido.err
    ficha = _ficha(proyecto)
    nombres = {"abrir": "conectar"}
    assert (ficha["estado"], ficha["paso"]) == (estado, nombres.get(paso, paso))
    texto = proyecto.ruta("reportes/corridas", CORTE, "resumen.md").read_text("utf-8")
    assert f"«{nombres.get(paso, paso)}»" in texto and error.mensaje in texto
    assert sas_falso.abiertas == 0
    assert (proyecto.estado / "candado").read_text("utf-8") == ""
    [(titulo, _, alerta)] = avisos
    assert "falló" in titulo and alerta
    # Al arreglarse, la siguiente corrida programada hace todo de nuevo.
    sas_falso.fallas.clear()
    r = _correr(proyecto)
    assert not r["repetida"] and r["publicada"] and _ficha(proyecto)["estado"] == "bien"


def test_falla_al_repetir_una_corrida_buena(proyecto, sas_falso):
    """Predijo y no publicó: SAS se quedó con lo anterior, así que no puede contar como hecha."""
    _correr(proyecto)
    sas_falso.fallas["publicar"] = ErrorSAS("se cayó")
    with pytest.raises(ErrorSAS):
        _correr(proyecto, forzar=True)
    sas_falso.fallas.clear()
    assert not _correr(proyecto)["repetida"]


@pytest.mark.parametrize("error", [ValueError("fila 3: Ana"), ErrorDatos("Falta el objetivo.")])
def test_si_falla_el_monitoreo_valen_las_predicciones(proyecto, monkeypatch, error):
    def monitorear(*_):
        raise error

    monkeypatch.setattr(monitoreo, "monitorear", monitorear)
    r = _correr(proyecto)
    assert r["estado"] == "atencion" and r["publicada"] and r["monitoreo"] is None
    [aviso] = r["avisos"]
    assert "No se pudo monitorear" in aviso and "Ana" not in aviso


def test_si_falla_cerrar_la_sesion_no_se_pierde_nada(proyecto, sas_falso):
    sas_falso.fallas["cerrar"] = SASNoDisponible("murió al cerrar")
    assert _correr(proyecto)["estado"] == "bien"
    sas_falso.fallas["publicar"] = ErrorSAS("la causa")
    with pytest.raises(ErrorSAS, match="la causa"):
        _correr(proyecto, forzar=True)


@pytest.mark.parametrize("contenido", ['{"corte": "20', "[]", "", "{}"])
def test_corrida_json_danado(proyecto, contenido):
    _correr(proyecto)
    proyecto.ruta("reportes/corridas", CORTE, "corrida.json").write_text(contenido, "utf-8")
    assert not _correr(proyecto)["repetida"]


def test_que_la_fuente_se_tarde_un_dia_no_se_avisa(proyecto, sas_falso, avisos):
    sas_falso.fallas["extraer"] = DatosNoListos("todavía no")
    reciente = correr.corte_actual(proyecto).mas(1)  # el mes que aún no termina
    with pytest.raises(DatosNoListos):
        correr.correr(proyecto, reciente)
    assert avisos == []


def test_tambien_avisa_si_no_puede_ni_empezar(proyecto, avisos):
    proyecto.ruta("modelos/campeon.yaml").unlink()
    with pytest.raises(Exception, match="modelo aprobado"):
        correr.correr(proyecto)
    proyecto.metrica.principal = ""
    with pytest.raises(ErrorConfiguracion):
        correr.correr(proyecto)
    assert len(avisos) == 2 and all(alerta for *_, alerta in avisos)


def test_no_corre_si_hay_otra(proyecto, avisos, sas_falso):
    with candado.tomar(proyecto.estado / "candado", "mlsas extraer 2025-05"):
        with pytest.raises(EnMarcha, match="mlsas extraer"):
            _correr(proyecto)
    assert avisos == [] and sas_falso.llamadas == []
    assert not proyecto.ruta("reportes/corridas", CORTE).exists()


def test_si_el_aviso_no_sale_queda_anotado(proyecto, monkeypatch):
    monkeypatch.setattr(notificar, "enviar", lambda *a, **k: ["El canal respondió 500."])
    r = _correr(proyecto)
    assert r["estado"] == "bien" and r["avisos"] == ["El canal respondió 500."]
    assert _ficha(proyecto)["avisos"] == r["avisos"]


@pytest.mark.parametrize("sin_avisar", [True, False])
def test_lo_que_no_se_aviso_lo_avisa_la_siguiente(proyecto, sas_falso, monkeypatch, sin_avisar):
    """Un correo caído esa noche, o una prueba con --sin-avisar, no deja una alerta sin dueño."""
    real, enviados, fallas = monitoreo.monitorear, [], ["No se pudo enviar el correo."]
    alarma = {"estado": "atencion", "alertas": ["MAE alto."]}
    monkeypatch.setattr(monitoreo, "monitorear", lambda *a: real(*a) | alarma)

    def enviar(titulo, texto, alerta, adjuntos):
        enviados.append((texto, alerta, [x.is_file() for x in adjuntos]))
        return list(fallas)

    monkeypatch.setattr(notificar, "enviar", enviar)
    _correr(proyecto, avisar=not sin_avisar)
    assert len(enviados) == (0 if sin_avisar else 1)
    _correr(proyecto, avisar=False)
    fallas.clear()
    enviados.clear()
    sas_falso.llamadas.clear()
    for _ in range(2):
        assert _correr(proyecto)["repetida"]
    [(texto, alerta, adjuntos)] = enviados  # la segunda vez ya no
    assert "MAE alto." in texto and alerta and adjuntos == [True]
    assert sas_falso.llamadas == [] and _ficha(proyecto)["avisada"]


def test_el_resumen_dice_lo_que_hay_que_revisar(proyecto, monkeypatch, avisos):
    real = monitoreo.monitorear
    duda = {"avisos": ["filas: puede ser una carga incompleta"]}
    monkeypatch.setattr(monitoreo, "monitorear", lambda *a: real(*a) | duda)
    _correr(proyecto)
    assert "- Para revisar: filas: puede ser una carga incompleta" in avisos[0][1]


def test_disco_lleno(proyecto, monkeypatch, capsys):
    _correr(proyecto)
    antes = proyecto.ruta("datos/salida", CORTE, "predicciones.parquet").read_bytes()

    def lleno(*_, **__):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", lleno)
    orden = ["correr", "--proyecto", str(proyecto.raiz), "--corte", CORTE, "--forzar"]
    assert cli.principal(orden) == 1
    assert "No queda espacio en el disco" in capsys.readouterr().err
    assert proyecto.ruta("datos/salida", CORTE, "predicciones.parquet").read_bytes() == antes
    monkeypatch.setattr(salida, "escribir_texto", lleno)  # ni siquiera se puede anotar la falla
    assert cli.principal(orden) == 1


def test_resumen_para_github(proyecto, tmp_path, monkeypatch):
    pagina = tmp_path / "pagina.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(pagina))
    _correr(proyecto)
    assert "corrida del corte" in pagina.read_text(encoding="utf-8")


def test_pronostico_de_punta_a_punta(con_modelo, sas_falso, avisos):
    p = con_modelo("pronostico")
    r = correr.correr(p, p.periodo("2025-09-01"))
    assert r["prediccion"]["filas"] == 48 and len(r["prediccion"]["total_por_periodo"]) == 4
    assert "unidades en total" in avisos[0][1]
    assert sas_falso.llamadas == ["abrir", "extraer", "cerrar"]  # sin tabla_sas no publica


_LENTA = """
import sys, time
from pathlib import Path
from mlsas import cli, extraccion
from mlsas.sas import sesion
raiz = Path(sys.argv[1])
class Falsa:
    metodo = "falso"
    def cerrar(self): (raiz / "cerrada").touch()
sesion.abrir = lambda p=None: Falsa()
def lenta(*_, **__):
    print("extrayendo", flush=True)
    time.sleep(60)
extraccion.extraer = lenta
raise SystemExit(cli.principal(["correr", "--proyecto", str(raiz), "--corte", sys.argv[2]]))
"""


@pytest.mark.skipif(os.name == "nt", reason="Windows no tiene SIGTERM")
def test_detener_a_la_mitad_cierra_todo(con_modelo, sas_falso):
    p = con_modelo("regresion")
    _correr(p)
    shutil.rmtree(p.ruta("datos/salida", CORTE))  # se repite un corte que ya había terminado bien
    proceso = subprocess.Popen(
        [sys.executable, "-c", _LENTA, str(p.raiz), CORTE],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env={**os.environ, "PYTHONPATH": str(Path(correr.__file__).parents[1])},
    )
    try:
        assert proceso.stdout.readline().strip() == "extrayendo"
        assert (p.estado / "candado").read_text("utf-8")
        inicio = time.monotonic()
        proceso.send_signal(signal.SIGTERM)
        assert proceso.wait(timeout=10) == 143
        assert time.monotonic() - inicio < 5
    finally:
        proceso.kill()
        proceso.communicate()
    assert (p.raiz / "cerrada").exists() and (p.estado / "candado").read_text("utf-8") == ""
    assert not p.ruta("datos/salida", CORTE, prediccion.ARCHIVO).exists()
    # Quien la detuvo no avisa a nadie: lo escrito tiene que decir en qué iba.
    assert (_ficha(p)["estado"], _ficha(p)["paso"]) == ("en marcha", "extraer")
    assert not p.ruta("reportes/corridas", CORTE, "resumen.md").exists()
    paso = estado.revisar(p, date(2025, 7, 8))["pasos"][5]
    assert paso["estado"] == "en curso" and "va en «extraer»" in paso["evidencia"]
    assert not _correr(p)["repetida"]
