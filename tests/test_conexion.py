"""La conexión con SAS, con tres dobles: un saspy falso, y el saspy de verdad por COM y por IOM.

Los dos últimos se saltan si saspy no está instalado. Ninguno demuestra que un servidor real
conteste igual: eso está dicho en docs/conexion-sas.md.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import os
import re
import socket
import sys
import threading
import time
import types
from pathlib import Path

import pandas as pd
import pytest

from mlsas import config
from mlsas.errores import ErrorConexion, ErrorConfiguracion, ErrorGuardia, ErrorSAS, SASNoDisponible
from mlsas.sas import conexion, directa
from mlsas.sas.conexion import SesionSaspy
from mlsas.sas.sesion import abrir

FALSOS = Path(__file__).parent / "falsos"
USUARIO, CLAVE = "DOMINIO\\persona.prueba", "Cl4ve-Secreta"
CON_SASPY = importlib.util.find_spec("saspy") is not None
METODOS = ["falso", "com", "iom"]


@pytest.fixture
def puerto():
    """Un puerto que acepta conexiones, para pasar la prueba de red."""
    servidor = socket.create_server(("127.0.0.1", 0))

    def atender():
        while True:
            try:
                servidor.accept()[0].close()
            except OSError:
                return

    threading.Thread(target=atender, daemon=True).start()
    yield servidor.getsockname()[1]
    servidor.close()


@pytest.fixture
def entorno(monkeypatch, tmp_path, puerto):
    """``entorno("com")`` deja las variables listas para ese doble."""
    for nombre in list(os.environ):
        if nombre.startswith("SAS_"):
            monkeypatch.delenv(nombre)
    monkeypatch.setenv("HOME", str(tmp_path / "casa"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "casa"))
    (tmp_path / "casa").mkdir()

    def preparar(metodo: str, **variables: str) -> None:
        rutas = [str(FALSOS)]
        if metodo == "falso":
            rutas.insert(0, str(FALSOS / "sin_saspy"))
        elif not CON_SASPY:
            pytest.skip("saspy no está instalado")
        java = sys.executable
        if metodo == "com":
            rutas.append(str(FALSOS / "com"))
        if metodo == "iom":
            if os.name == "nt":
                pytest.skip("el doble de Java es un script de Unix")
            java = tmp_path / "java"
            java.write_text(
                f"#!{sys.executable}\n" + (FALSOS / "java_falso.py").read_text("utf-8"),
                encoding="utf-8",
            )
            java.chmod(0o755)
        valores = {
            "PYTHONPATH": os.pathsep.join(rutas),
            "SAS_METODO": "com" if metodo == "com" else "iom",
            "SAS_HOST": "127.0.0.1",
            "SAS_PUERTO": str(puerto),
            "SAS_USUARIO": USUARIO,
            "SAS_CLAVE": CLAVE,
            "SAS_JAVA": str(java),
            "SAS_LIMITE_ABRIR": "20",
            "SAS_LIMITE_PASO": "20",
        }
        for nombre, valor in (valores | variables).items():
            monkeypatch.setenv(nombre, valor)

    return preparar


@pytest.fixture
def proyecto(tmp_path):
    raiz = tmp_path / "mi proyecto ñ"
    raiz.mkdir()
    (raiz / "proyecto.yaml").write_text("caso:\n  nombre: prueba\n", encoding="utf-8")
    return config.cargar(raiz)


@pytest.fixture(params=METODOS)
def sesion(request, entorno, proyecto):
    entorno(request.param)
    with abrir(proyecto) as s:
        yield s


# --- el mismo recorrido por los tres caminos ----------------------------------------------------


def test_recorrido_completo(sesion, proyecto, capfd):
    assert sesion.metodo in ("iom", "com")
    assert sesion.version.startswith("9.04") and sesion.codificacion == "wlatin1"
    assert sesion.librerias() == ["MILIB", "PROHIBIDA", "SASHELP", "TRABAJO", "WORK"]
    tablas = {t["nombre"]: t for t in sesion.tablas("milib")}
    assert tablas["T"] == {
        "nombre": "T",
        "tipo": "DATA",
        "filas": 4,
        "etiqueta": "",
        "modificada": "2025-07-01T08:30:00",
    }
    assert tablas["EXTERNA"]["filas"] is None
    assert sesion.columnas("MILIB", "T")[2] == {
        "nombre": "FECHA",
        "tipo": "num",
        "largo": 8,
        "formato": "DATE9.",
        "etiqueta": "Día",
    }

    df = sesion.leer("MILIB", "T")
    assert list(df.columns) == ["ID", "COD", "FECHA", "ALTA", "HORA", "Nombre del cliente"]
    assert df["ID"].iloc[1] == 4111111111111111 and df["ID"].iloc[3] == 1234.123456789
    assert pd.isna(df["ID"].iloc[2]) and pd.isna(df["COD"].iloc[2])
    assert list(df["COD"])[:2] == ["007", "NA"]
    assert df["FECHA"].dtype.kind == "M"
    assert df["FECHA"].iloc[0] == dt.datetime(1960, 1, 1)
    assert df["FECHA"].iloc[1] == dt.datetime(9999, 12, 31)
    assert df["FECHA"].iloc[3] == dt.datetime(1582, 10, 15) and pd.isna(df["FECHA"].iloc[2])
    assert df["ALTA"].iloc[0] == dt.datetime(2024, 2, 29, 23, 59, 59)
    assert df["ALTA"].iloc[3] == dt.datetime(1960, 1, 1, 0, 0, 0, 500_000)
    assert df["HORA"].iloc[0] == "10:30:00" and df["HORA"].iloc[2] == "00:00:00"
    assert list(df["Nombre del cliente"]) == ["Muñoz", 'dijo "hola"', "tab aquí línea", "ñandú €"]

    pocas = sesion.leer("MILIB", "T", ["cod", "id"], "ID > 1000")
    assert list(pocas.columns) == ["COD", "ID"] and len(pocas) == 2
    vacia = sesion.leer("MILIB", "VACIA")
    assert len(vacia) == 0 and vacia["FECHA"].dtype.kind == "M"
    assert sesion.leer("MILIB", "SOLA")["C"].isna().tolist() == [False, True, False]

    with pytest.raises(ErrorSAS, match="No existe MILIB.NOHAY"):
        sesion.leer("MILIB", "NOHAY")
    with pytest.raises(ErrorSAS, match="no tiene las columnas OTRA"):
        sesion.leer("MILIB", "T", ["OTRA"])
    with pytest.raises(ErrorSAS, match="NOESTA is not on file"):
        sesion.leer("MILIB", "T", donde="NOESTA > 1")
    with pytest.raises(ErrorSAS, match="OTRALIB no está asignada"):
        sesion.tablas("OTRALIB")
    assert "ERROR 22-322" in sesion.enviar("data FORZAR_ERROR")
    with pytest.raises(ErrorSAS, match="Syntax error"):
        sesion.ejecutar("data FORZAR_ERROR; run;")
    with pytest.raises(ErrorGuardia):
        sesion.ejecutar("proc sql; drop table MILIB.T; quit;", escribibles={"WORK"})
    assert "WARNING: Limit set by ERRORS=" in sesion.enviar("DATO_INVALIDO")
    with pytest.raises(ErrorSAS, match=r"Línea 2: el carácter '→' \(U\+2192\)"):
        sesion.enviar("/* a\n → */")
    assert "NOTA" in sesion.enviar("* NOTA ñ;")

    sesion.cerrar()
    assert not list((proyecto.estado / "tmp").iterdir())
    salida = "".join(capfd.readouterr())
    for secreto in (USUARIO, "persona.prueba", CLAVE, "127.0.0.1"):
        assert secreto not in salida


def test_subir_y_leer_de_vuelta(sesion):
    df = pd.DataFrame(
        {
            "ID": [1, 4111111111111111, 3],
            "PUNTAJE": [0.1 + 0.2, 1e-7, float("nan")],
            "FECHA": pd.to_datetime(["1960-01-01", "2025-07-07", None]),
            "MOMENTO": pd.to_datetime(["2025-07-07 10:30:15", None, "1959-12-31 23:59:59"]),
            "NOMBRE": ['dijo "hola"\ta\nb', None, "ñandú €"],
        }
    )
    sesion.subir(df, "WORK", "NUEVA")
    columnas = {c["nombre"]: c for c in sesion.columnas("WORK", "NUEVA")}
    assert columnas["FECHA"]["formato"] == "DATE9."
    assert columnas["MOMENTO"]["formato"] == "DATETIME20."
    vuelta = sesion.leer("WORK", "NUEVA")
    assert vuelta["ID"].tolist() == df["ID"].tolist()
    pd.testing.assert_series_equal(vuelta["PUNTAJE"], df["PUNTAJE"])
    for fecha in ("FECHA", "MOMENTO"):
        pd.testing.assert_series_equal(*(x[fecha].astype("datetime64[ns]") for x in (vuelta, df)))
    assert vuelta["NOMBRE"].iloc[0] == 'dijo "hola" a b' and pd.isna(vuelta["NOMBRE"].iloc[1])
    assert vuelta["NOMBRE"].iloc[2] == "ñandú €"

    sesion.subir(df.iloc[:0], "WORK", "SIN_FILAS")
    assert len(sesion.leer("WORK", "SIN_FILAS")) == 0
    with pytest.raises(ErrorSAS, match=r"NOMBRE tiene un carácter \(U\+2192\)"):
        sesion.subir(pd.DataFrame({"NOMBRE": ["a → b"]}), "WORK", "MAL")
    with pytest.raises(ErrorSAS, match="authorization"):
        sesion.subir(df, "PROHIBIDA", "X")


@pytest.mark.parametrize("metodo", METODOS)
@pytest.mark.parametrize("modo", ["no_escribe", "no_baja"])
def test_sin_archivo_usa_la_lectura_de_saspy(entorno, metodo, modo, capfd):
    entorno(metodo, FALSO_MODO=modo)
    with SesionSaspy() as s:
        df = s.leer("MILIB", "T")
        assert df["FECHA"].iloc[0] == dt.datetime(1960, 1, 1)
        assert df["ID"].iloc[1] == 4111111111111111 and df["HORA"].iloc[0] == "10:30:00"
        assert df["Nombre del cliente"].iloc[2] == "tab aquí línea" and pd.isna(df["COD"].iloc[2])
        assert len(s.leer("MILIB", "VACIA")) == 0
    assert "lectura normal de saspy" in capfd.readouterr().err


# --- fallas -------------------------------------------------------------------------------------


@pytest.mark.parametrize("metodo", METODOS)
def test_clave_mala_no_se_reintenta_ni_se_muestra(entorno, metodo, capfd):
    entorno(metodo, SAS_CLAVE="mala")
    with pytest.raises(ErrorConexion, match="rechazó el usuario o la clave") as error:
        SesionSaspy()
    assert "No repitas" in str(error.value) and error.value.codigo_salida == 2
    assert "persona.prueba" not in "".join(capfd.readouterr()) + str(error.value)


def test_faltan_datos(entorno, tmp_path):
    entorno("falso", SAS_HOST="")
    with pytest.raises(ErrorConfiguracion, match="SAS_HOST"):
        SesionSaspy()
    entorno("falso", SAS_CLAVE="")
    with pytest.raises(ErrorConfiguracion, match="Falta SAS_CLAVE"):
        SesionSaspy()
    entorno("falso", SAS_JAVA=str(tmp_path / "no-hay-java"))
    with pytest.raises(ErrorConfiguracion, match="SAS_JAVA"):
        SesionSaspy()
    entorno("falso", SAS_LIMITE_PASO="mucho")
    with pytest.raises(ErrorConfiguracion, match="SAS_LIMITE_PASO"):
        SesionSaspy()


def test_servidor_apagado(entorno):
    with socket.create_server(("127.0.0.1", 0)) as s:
        libre = s.getsockname()[1]
    entorno("falso", SAS_PUERTO=str(libre))
    with pytest.raises(SASNoDisponible, match="rechazó la conexión") as error:
        SesionSaspy()
    assert error.value.codigo_salida == 4


@pytest.mark.parametrize("numero", [8561, 8581])
def test_puerto_de_otro_servicio_apagado(entorno, numero):
    entorno("falso", SAS_PUERTO=str(numero))
    with pytest.raises(ErrorConfiguracion, match=f"^El puerto {numero} suele ser") as error:
        SesionSaspy()
    assert "casi siempre 8591. No se llega" in error.value.mensaje
    assert error.value.que_hacer.startswith("Pon SAS_PUERTO=8591")


@pytest.mark.parametrize(
    ("variables", "causa", "cuida_la_cuenta"),
    [
        ({"SAS_CLAVE": "mala"}, "rechazó el usuario o la clave", True),
        ({"FALSO_MODO": "cuelga_al_abrir", "SAS_LIMITE_ABRIR": "2"}, "no contestó en 2", False),
    ],
)
def test_puerto_de_otro_servicio_que_contesta(
    monkeypatch, entorno, puerto, variables, causa, cuida_la_cuenta
):
    entorno("falso", **variables)
    monkeypatch.setitem(conexion.OTROS_PUERTOS, puerto, "el de otro servicio")
    with pytest.raises(ErrorConfiguracion, match=f"^El puerto {puerto} suele ser el de") as error:
        SesionSaspy()
    assert causa in error.value.mensaje
    assert ("bloquean la cuenta" in error.value.que_hacer) is cuida_la_cuenta


@pytest.mark.parametrize("texto", ["status from the peer", "encryption algorithms"])
def test_el_puerto_va_antes_que_la_causa(monkeypatch, entorno, puerto, texto):
    entorno("falso")
    error = conexion.explicar(texto)
    assert conexion._por_el_puerto(error) is None
    monkeypatch.setitem(conexion.OTROS_PUERTOS, puerto, "el de otro servicio")
    assert conexion._por_el_puerto(error).mensaje.endswith(error.mensaje)


def test_fallas_que_no_son_del_puerto(monkeypatch, entorno, puerto, proyecto):
    monkeypatch.setitem(conexion.OTROS_PUERTOS, puerto, "el de otro servicio")
    entorno("falso", SAS_METODO="cfg", SAS_CFGFILE="sascfg_personal.py")
    (proyecto.raiz / "sascfg_personal.py").write_text(
        "SAS_config_names = ['a']\na = {'iomhost': 'x', 'omruser': 'u', 'omrpw': 'mala'}\n",
        encoding="utf-8",
    )
    with pytest.raises(ErrorConexion, match="^SAS rechazó"):  # su puerto está en ese archivo
        SesionSaspy(proyecto)
    entorno("falso", FALSO_MODO="java_muere")
    with pytest.raises(ErrorConfiguracion, match="^Java no arrancó"):
        SesionSaspy()


@pytest.mark.parametrize(("metodo", "modo"), [("falso", "cuelgue"), ("iom", "java_atascado")])
def test_cuelgue_al_abrir(entorno, metodo, modo):
    modo = "cuelga_al_abrir" if modo == "cuelgue" else modo
    entorno(metodo, FALSO_MODO=modo, SAS_LIMITE_ABRIR="3")
    inicio = time.monotonic()
    with pytest.raises(SASNoDisponible, match="no contestó en 3 segundos"):
        SesionSaspy()
    assert time.monotonic() - inicio < 6


@pytest.mark.parametrize("metodo", ["falso", "iom"])
def test_java_muere_al_arrancar(entorno, metodo):
    entorno(metodo, FALSO_MODO="java_muere")
    with pytest.raises(ErrorConfiguracion, match="Java no arrancó") as error:
        SesionSaspy()
    assert "persona" not in str(error.value)


@pytest.mark.parametrize("metodo", METODOS)
def test_cuelgue_a_mitad_de_un_paso(entorno, metodo):
    entorno(metodo, SAS_LIMITE_PASO="2")
    s = SesionSaspy()
    proceso = s._hijo._proceso
    with pytest.raises(SASNoDisponible, match="no contestó en 2 segundos"):
        s.enviar("* CUELGA;")
    assert proceso.poll() is not None
    with pytest.raises(ErrorSAS, match="ya no está abierta"):
        s.librerias()
    s.cerrar()


def test_hijo_que_muere(entorno):
    entorno("falso")
    s = SesionSaspy()
    with pytest.raises(SASNoDisponible, match="terminó de golpe"):
        s.enviar("* MUERE;")
    with pytest.raises(ErrorSAS, match="ya no está abierta"):
        s.enviar("* x;")


@pytest.mark.parametrize("metodo", ["falso", "iom"])
def test_sesion_que_se_corta(entorno, metodo):
    entorno(metodo)
    with SesionSaspy() as s, pytest.raises(SASNoDisponible, match="Se cortó la sesión"):
        s.enviar("* CORTA_SESION;")


def test_el_hijo_termina_si_el_padre_desaparece(entorno):
    entorno("falso")
    s = SesionSaspy()
    s._hijo._proceso.stdin.close()
    assert s._hijo._proceso.wait(5) == 0


@pytest.mark.parametrize("metodo", METODOS)
def test_filas_que_no_cuadran(entorno, proyecto, metodo):
    entorno(metodo, FALSO_MODO="corta_archivo")
    with SesionSaspy(proyecto) as s:
        with pytest.raises(ErrorSAS, match="SAS escribió 4 filas de MILIB.T y llegaron 3"):
            s.leer("MILIB", "T")
    assert not list((proyecto.estado / "tmp").iterdir())


def test_faltantes_escritos_como_punto_y_fechas_imposibles(entorno, capfd):
    entorno("falso", FALSO_MODO="punto")
    with SesionSaspy() as s:
        assert pd.isna(s.leer("MILIB", "T")["ID"].iloc[2])
        assert s.leer("MILIB", "RARA")["F"].isna().tolist() == [True, False]
    assert "F: 1 fechas imposibles" in capfd.readouterr().err


# --- configuración ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "contenido",
    [
        b"default user DOMINIO\\ana password c l\xc3\xa1ve\r\n",
        b"\xef\xbb\xbfdefault USER DOMINIO\\ana PASSWORD c l\xc3\xa1ve",
        b"\r\notra user x password y\r\ndefault\tuser DOMINIO\\ana  password c l\xe1ve\r\n",
    ],
)
def test_authinfo(entorno, contenido):
    entorno("falso", SAS_AUTHKEY="default", SAS_CLAVE="", SAS_USUARIO="")
    conexion.archivo_authinfo().write_bytes(contenido)
    assert conexion.credenciales() == ("DOMINIO\\ana", "c láve")
    with SesionSaspy() as s:
        assert s.metodo == "iom"


def test_authinfo_que_no_sirve(entorno):
    entorno("falso", SAS_AUTHKEY="default")
    with pytest.raises(ErrorConfiguracion, match="No se puede leer"):
        conexion.credenciales()
    conexion.archivo_authinfo().write_text("default DOMINIO\\ana secreto", encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="no tiene una línea válida") as error:
        conexion.credenciales()
    assert "secreto" not in str(error.value)


@pytest.fixture
def cfg(entorno, proyecto, puerto):
    """``cfg("iom", omruser="ana")`` deja elegido un sascfg_personal.py con esa configuración."""

    def preparar(metodo: str, antes: str = "", env: dict | None = None, **suya: str) -> None:
        sin_nada = {"SAS_USUARIO": "", "SAS_CLAVE": "", "SAS_HOST": ""}
        propio = {"SAS_METODO": "cfg", "SAS_CFGFILE": "sascfg_personal.py"}
        entorno(metodo, **sin_nada | propio | (env or {}))
        suya |= {"iomhost": "127.0.0.1", "iomport": puerto}
        suya |= {"provider": "x"} if metodo == "com" else {"java": os.environ["SAS_JAVA"]}
        (proyecto.raiz / "sascfg_personal.py").write_text(
            f"{antes}\nSAS_config_names = ['mia']\nmia = {suya!r}\n", encoding="utf-8"
        )

    return preparar


SUYAS = {"omruser": USUARIO, "omrpw": CLAVE}
SOBRAS = {"SAS_USUARIO": "otra", "SAS_CLAVE": "mala"}


@pytest.mark.parametrize("metodo", METODOS)
@pytest.mark.parametrize(
    ("suya", "env"),
    [
        ({}, {"SAS_USUARIO": USUARIO, "SAS_CLAVE": CLAVE}),
        ({"omruser": USUARIO}, {"SAS_CLAVE": CLAVE}),
        (SUYAS, SOBRAS),
        (SUYAS, {"SAS_AUTHKEY": "no_existe"}),
        ({"authkey": "mi_llave"}, SOBRAS),
    ],
)
def test_cfg_completa_lo_que_falta_y_respeta_lo_demas(cfg, proyecto, metodo, suya, env):
    cfg(metodo, env=env, **suya)
    conexion.archivo_authinfo().write_text(
        f"\ufeff\nmi_llave user {USUARIO} password {CLAVE}\n", encoding="utf-8"
    )
    with SesionSaspy(proyecto) as s:
        assert s.metodo == ("com" if metodo == "com" else "iom")


@pytest.mark.parametrize("metodo", METODOS)
def test_cfg_sin_credenciales(cfg, proyecto, metodo):
    cfg(metodo)
    with pytest.raises(ErrorConfiguracion, match="no trae usuario ni clave") as error:
        SesionSaspy(proyecto)
    assert "SAS_USUARIO y SAS_CLAVE" in str(error.value)
    cfg(metodo, omruser=USUARIO)
    with pytest.raises(ErrorConfiguracion, match="no trae clave") as error:
        SesionSaspy(proyecto)
    assert "Escribe SAS_CLAVE en" in str(error.value)
    cfg(metodo, omruser=USUARIO, omrpw="mala")
    with pytest.raises(ErrorConexion, match="^SAS rechazó") as error:
        SesionSaspy(proyecto)
    assert "se usan ésos y no los de .env" in str(error.value) and USUARIO not in str(error.value)


@pytest.mark.parametrize("metodo", METODOS)
def test_cfg_que_lee_de_otro_lado(cfg, proyecto, metodo):
    """Con módulos y archivos vecinos, y la clave en una variable que arma por partes."""
    antes = """import os
from pathlib import Path
from claves_vecinas import usuario
assert Path(__file__).with_name("proyecto.yaml").is_file()
mia = dict(omrpw=os.environ["SAS_" + "CLAVE"], omruser=usuario)"""
    (proyecto.raiz / "claves_vecinas.py").write_text(f"usuario = {USUARIO!r}\n", encoding="utf-8")
    cfg(metodo, antes, {"SAS_CLAVE": CLAVE})
    archivo = proyecto.raiz / "sascfg_personal.py"
    texto = archivo.read_text("utf-8").replace("\nmia = {", "\nmia |= {")
    archivo.write_text(texto, encoding="utf-8")
    with SesionSaspy(proyecto) as s:
        assert s.librerias()


def test_cfg_no_muestra_lo_que_trae(cfg, proyecto, capfd):
    """Python avisa de una ruta con una sola barra copiando la línea, y ahí puede ir la clave."""
    clave = "Clave-del-archivo"
    antes = f"otra = 'C:\\Program Files\\java', {clave!r}\nprint({clave!r})"
    cfg("falso", antes, SOBRAS, **SUYAS)
    with SesionSaspy(proyecto):
        pass
    assert clave not in capfd.readouterr().err
    cfg("falso", env={"FALSO_MODO": "java_muere", "MLSAS_DEPURAR": "1"}, **SUYAS)
    with pytest.raises(ErrorConfiguracion, match="^Java no arrancó"):
        SesionSaspy(proyecto)
    visto = capfd.readouterr().err
    assert "Attempted to run" in visto
    assert not any(x in visto for x in (USUARIO, CLAVE, "persona", "127.0.0.1"))


@pytest.mark.parametrize("metodo", ["falso", "iom"])
def test_cfg_con_los_jar_de_otro_saspy(cfg, proyecto, metodo, capfd):
    """Van primero los de este saspy; de los otros, sólo lo que éste no trae."""
    vecina = proyecto.raiz / "java" / "iomclient"
    otra = proyecto.raiz / "saspy viejo"
    for archivo in (otra / "saspyiom.jar", otra / "extra.jar", vecina / "sas.rutil.jar"):
        archivo.parent.mkdir(parents=True, exist_ok=True)
        archivo.touch()
    escritos = [str(otra / "saspyiom.jar"), str(otra / "extra.jar"), str(otra / "no_existe.jar")]
    cfg(metodo, classpath=os.pathsep.join(escritos), **SUYAS)
    with SesionSaspy(proyecto) as s:
        assert s.metodo == "iom"
    if metodo == "falso":
        usado = re.search("classpath (.+) fin", capfd.readouterr().err)[1].split(os.pathsep)
        assert usado == [
            str(FALSOS / "sin_saspy" / "saspy" / "java" / "saspyiom.jar"),
            *escritos[1:],
            str(vecina / "sas.rutil.jar"),
        ]


@pytest.mark.parametrize(
    ("contenido", "dice"),
    [
        ("a = 1\nimport no_existe\n", "falla en la línea 2 (ModuleNotFoundError)"),
        ("a = 'secreto'\nb = {'secreto'\nc = = 1\n", "(SyntaxError)"),
        ("import os\n\na = os.environ['NO_ESTA']\n", "falla en la línea 3 (KeyError)"),
        ("SAS_config_names = ['a', 'b']\na = b = {}\n", "varias configuraciones"),
        ("SAS_config_names = ['a']\n", "SAS_CFGNAME no está"),
        ("nada = 1\n", "SAS_CFGNAME no está"),
    ],
)
def test_cfg_que_no_sirve(cfg, proyecto, contenido, dice):
    cfg("falso")
    (proyecto.raiz / "sascfg_personal.py").write_text(contenido, encoding="utf-8")
    with pytest.raises(ErrorConfiguracion) as error:
        SesionSaspy(proyecto)
    assert dice in str(error.value) and "secreto" not in str(error.value)


def test_cfg_elegida(monkeypatch, cfg, proyecto):
    cfg("falso", "otra = {'iomhost': 'x', 'omruser': 'u', 'omrpw': 'mala'}", **SUYAS)
    archivo = proyecto.raiz / "sascfg_personal.py"
    archivo.write_text(archivo.read_text("utf-8").replace("['mia']", "['otra', 'mia']"), "utf-8")
    monkeypatch.setenv("SAS_CFGNAME", "mia")
    with SesionSaspy(proyecto) as s:
        assert s.metodo == "iom"
    monkeypatch.setenv("SAS_CFGNAME", "otra")
    with pytest.raises(ErrorConexion):
        SesionSaspy(proyecto)
    monkeypatch.setenv("SAS_CFGNAME", "ninguna")
    with pytest.raises(ErrorConfiguracion, match="SAS_CFGNAME no está"):
        SesionSaspy(proyecto)
    monkeypatch.setenv("SAS_CFGFILE", "")
    with pytest.raises(ErrorConfiguracion, match="necesita SAS_CFGFILE"):
        SesionSaspy(proyecto)


def test_metodo_automatico(monkeypatch):
    monkeypatch.setenv("SAS_METODO", "auto")
    monkeypatch.setattr(conexion, "falta_para_com", lambda: "")
    assert conexion.elegir_metodo()[0] == "com"
    monkeypatch.setattr(conexion, "falta_para_com", lambda: "falta pywin32")
    metodo, porque = conexion.elegir_metodo()
    assert metodo == "iom" and "falta pywin32" in porque


@pytest.mark.parametrize(
    ("error", "llega_a_iom"),
    [
        ("(-2147221005, 'Invalid class string')", True),
        ("(-2147023570, 'The user name or password is incorrect')", False),
    ],
)
def test_auto_pasa_de_com_a_iom_solo_si_com_no_esta(monkeypatch, entorno, error, llega_a_iom):
    entorno("falso", SAS_METODO="auto")
    monkeypatch.syspath_prepend(str(FALSOS))
    monkeypatch.syspath_prepend(str(FALSOS / "sin_saspy"))
    monkeypatch.setattr(conexion, "falta_para_com", lambda: "")

    def com(*_):
        raise conexion.explicar(error)

    monkeypatch.setattr(directa, "_abrir_com", com)
    monkeypatch.setattr(directa, "_abrir_iom", lambda *_: "iom")
    if llega_a_iom:
        assert directa.abrir() == "iom"
    else:
        with pytest.raises(ErrorConexion):
            directa.abrir()


def test_que_falta_para_com(monkeypatch):
    registro = types.ModuleType("winreg")
    registro.HKEY_CLASSES_ROOT = 0
    registro.QueryValue = lambda _, clave: "{ABC}"
    registro.OpenKey = lambda _, clave: clave
    registro.CloseKey = lambda _: None
    monkeypatch.setitem(sys.modules, "winreg", registro)
    monkeypatch.setattr(conexion, "_EN_WINDOWS", False)
    assert "sólo existe en Windows" in conexion.falta_para_com()
    monkeypatch.setattr(conexion, "_EN_WINDOWS", True)
    monkeypatch.setattr(conexion.importlib.util, "find_spec", lambda _: None)
    assert "pywin32" in conexion.falta_para_com()
    monkeypatch.setattr(conexion.importlib.util, "find_spec", lambda _: object())
    assert conexion.falta_para_com() == ""

    def no_esta(*_):
        raise FileNotFoundError

    monkeypatch.setattr(registro, "OpenKey", no_esta)
    assert "componentes COM" in conexion.falta_para_com()


def test_java_de_sashome_en_windows(monkeypatch, tmp_path):
    java = tmp_path / "SASHome/SASPrivateJavaRuntimeEnvironment/9.4/jre/bin/java.exe"
    java.parent.mkdir(parents=True)
    java.touch()
    monkeypatch.setattr(conexion, "_EN_WINDOWS", True)
    monkeypatch.setattr(conexion.shutil, "which", lambda _: None)
    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.delenv("SAS_JAVA", raising=False)
    monkeypatch.setenv("SASHOME", str(tmp_path / "SASHome"))
    monkeypatch.setattr(conexion, "version_java", lambda _: 8)
    assert conexion.buscar_java() == str(java)
    monkeypatch.setattr(conexion, "version_java", lambda _: 7)
    with pytest.raises(ErrorConfiguracion, match="Java 8"):
        conexion.buscar_java()


@pytest.mark.parametrize(
    ("texto", "clase", "palabra"),
    [
        (
            "Attempted to run program java\nNo server is available at that port",
            SASNoDisponible,
            "8591",
        ),
        ('log on to the server "x:1". The machine name is not valid.', SASNoDisponible, "VPN"),
        ("com_error: (None, 0, -2147210503)", SASNoDisponible, "VPN"),
        ("0x80070532", ErrorConexion, "venció"),
        ("None of the requested encryption algorithms are supported", ErrorConfiguracion, "rutil"),
        ("NameError: name 'dynamic' is not defined", ErrorConfiguracion, "pywin32"),
        ("algo nunca visto en host.privado", ErrorConexion, "MLSAS_DEPURAR"),
    ],
)
def test_explicar(texto, clase, palabra):
    error = conexion.explicar(texto)
    assert type(error) is clase and palabra in str(error) and "host.privado" not in str(error)


def test_con_cfg_el_consejo_es_sobre_su_archivo(monkeypatch):
    texto = "Attempted to run program java"
    assert "SAS_JAVA" in conexion.explicar(texto).que_hacer
    monkeypatch.setenv("SAS_METODO", "cfg")
    consejo = conexion.explicar(texto).que_hacer
    assert "Pon en 'java' la ruta" in consejo and consejo.endswith("en tu sascfg_personal.py.")
    assert "'iomhost' y 'iomport'" in conexion.explicar("machine name is not valid").que_hacer


@pytest.mark.parametrize(
    ("formato", "clase"),
    [
        ("DATE9.", "fecha"),
        ("YYMMDDN8.", "fecha"),
        ("MONYY7.", "fecha"),
        ("DDMMYYS10.", "fecha"),
        ("E8601DA10.", "fecha"),
        ("DATETIME20.", "fechahora"),
        ("DTDATE9.", "fechahora"),
        ("TIME8.", "hora"),
        ("HHMM5.", "hora"),
        ("BEST12.", "numero"),
        ("COMMA12.2", "numero"),
        ("", "numero"),
        ("DATOS.", "numero"),
        ("DOLLAR12.2", "numero"),
    ],
)
def test_clase_de(formato, clase):
    assert directa.clase_de("num", formato) == clase


def test_sesion_simulada_por_el_mismo_proceso(entorno, tmp_path):
    entorno("falso", SAS_METODO="simulado", SAS_SIMULADO=str(tmp_path / "s.sqlite"))
    with SesionSaspy() as s:
        s.subir(pd.DataFrame({"A": [1.0]}), "WORK", "T")
        assert s.metodo == "simulado" and s.leer("WORK", "T")["A"].tolist() == [1.0]
