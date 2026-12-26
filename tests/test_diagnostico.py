# ruff: noqa: F811
from __future__ import annotations

import json
import os
import socket
import subprocess
from pathlib import Path

import pytest
from test_conexion import CLAVE, USUARIO, entorno, puerto  # noqa: F401

from mlsas import diagnostico
from mlsas.cli import principal
from mlsas.sas import conexion


@pytest.fixture(autouse=True)
def versiones(monkeypatch):
    """El saspy falso no está instalado como paquete, y su «Java» es el propio Python."""
    monkeypatch.setattr(conexion, "version_java", lambda _: 21)
    version = diagnostico.metadata.version
    monkeypatch.setattr(
        diagnostico.metadata, "version", lambda n: "5.110.0" if n == "saspy" else version(n)
    )


@pytest.fixture
def carpeta(tmp_path, monkeypatch):
    raiz = tmp_path / "proyecto"
    raiz.mkdir()
    monkeypatch.chdir(raiz)
    return raiz


def _proyecto(raiz: Path, trabajo: str = "TRABAJO") -> None:
    (raiz / "proyecto.yaml").write_text(
        f"caso:\n  nombre: p\nsas:\n  libreria_trabajo: {trabajo}\n"
        "  librerias_lectura: [MILIB, SASHELP]\n", encoding="utf-8")


@pytest.mark.parametrize("metodo", ["falso", "com", "iom"])
def test_todo_bien(entorno, carpeta, capsys, metodo):
    entorno(metodo)
    _proyecto(carpeta)
    codigo = principal(["diagnostico"])
    salida = "".join(capsys.readouterr())
    if metodo == "com":  # sin los componentes de SAS el diagnóstico no deja pasar de aquí
        falta = "no están registrados" if os.name == "nt" else "sólo existe en Windows"
        assert codigo == 2 and falta in salida
        return
    assert codigo == 0, salida
    assert "SAS 9.04.01M7P08062020, codificación wlatin1" in salida
    assert "TRABAJO: se puede crear, leer y borrar una tabla" in salida
    assert "de sólo lectura en SAS: SASHELP" in salida
    assert "SAS no marca como sólo lectura: MILIB" in salida
    for secreto in (USUARIO, "persona.prueba", CLAVE, "127.0.0.1"):
        assert secreto not in salida


def test_librerias_que_no_sirven(entorno, carpeta, capsys):
    entorno("falso")
    _proyecto(carpeta, "PROHIBIDA")
    texto = (carpeta / "proyecto.yaml").read_text("utf-8").replace("SASHELP", "NOHAY")
    (carpeta / "proyecto.yaml").write_text(texto, encoding="utf-8")
    assert principal(["diagnostico", "--json"]) == 2
    datos = json.loads(capsys.readouterr().out)
    errores = {h["donde"]: h["mensaje"] for h in datos["hallazgos"] if h["gravedad"] == "error"}
    assert set(errores) == {"NOHAY", "PROHIBIDA"} and "authorization" in errores["PROHIBIDA"]


def test_clave_mala_y_servidor_apagado(entorno, carpeta, capsys):
    entorno("falso", SAS_CLAVE="mala")
    assert principal(["diagnostico"]) == 2
    assert "No repitas el intento" in capsys.readouterr().out
    with socket.create_server(("127.0.0.1", 0)) as s:
        libre = s.getsockname()[1]
    entorno("falso", SAS_PUERTO=str(libre))
    assert principal(["diagnostico"]) == 4
    salida = capsys.readouterr().out
    assert "VPN" in salida and "no se intentó abrir" in salida


def test_sin_sesion_y_env_fuera_de_un_proyecto(entorno, carpeta, capsys, monkeypatch):
    entorno("falso", SAS_HOST="", SAS_CLAVE="")
    (carpeta / ".env").write_text(f"SAS_HOST=127.0.0.1\nSAS_CLAVE={CLAVE}\nSAS_APPSERVER=\n",
                                  encoding="utf-8")
    monkeypatch.setattr(diagnostico, "abrir", lambda _: pytest.fail("no debía abrir"))
    assert principal(["diagnostico", "--sin-sesion"]) == 0
    salida = capsys.readouterr().out
    assert "vacías en .env: SAS_APPSERVER" in salida and "no se abrió" in salida
    assert CLAVE not in salida


def test_env_en_git(entorno, carpeta, capsys):
    entorno("falso", SAS_METODO="simulado", SAS_SIMULADO=str(carpeta / "s.sqlite"))
    (carpeta / ".env").write_text("SAS_PUERTO=8591\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], check=True)
    assert principal(["diagnostico", "--sin-sesion"]) == 2
    assert "git no lo ignora" in capsys.readouterr().out
    subprocess.run(["git", "add", ".env"], check=True)
    assert principal(["diagnostico", "--sin-sesion"]) == 2
    assert "git rm --cached .env" in capsys.readouterr().out


def test_proyecto_con_error_igual_revisa_el_equipo(entorno, carpeta, capsys):
    entorno("falso")
    (carpeta / "proyecto.yaml").write_text("caso: [", encoding="utf-8")
    assert principal(["diagnostico"]) == 2
    salida = capsys.readouterr().out
    assert "no es un YAML válido" in salida and "contesta en el puerto" in salida


def test_carpeta_sincronizada():
    d = diagnostico.Diagnostico()
    diagnostico._equipo(d, Path("/casa/OneDrive - Empresa/proyecto"))
    assert any(h.gravedad == "aviso" and h.donde == "carpeta" for h in d.hallazgos)
