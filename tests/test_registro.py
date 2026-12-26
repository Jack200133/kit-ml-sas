"""MLflow refleja lo que dice git, y sus tropiezos se entienden."""

from __future__ import annotations

import builtins
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from mlsas import campeon, modelo, promocion, registro
from mlsas.errores import DependenciaFaltante, ErrorMLSAS, ErrorModelo

FUENTE = Path(registro.__file__).parents[1]


@pytest.fixture(autouse=True)
def _sin_servidor(monkeypatch):
    for nombre in list(os.environ):
        if nombre.startswith("MLFLOW_"):
            monkeypatch.delenv(nombre)


@pytest.fixture
def aprobado(crear_proyecto, guardar_candidato):
    p = crear_proyecto("regresion")
    guardar_candidato(p, "v1")
    promocion.promover(p, "v1", "Ana Prueba")
    guardar_candidato(p, "v2", mejor_que="v1")
    return p


# --- sin MLflow -----------------------------------------------------------------------------


def test_si_falta_mlflow_se_dice_que_escribir(aprobado, monkeypatch):
    original = builtins.__import__

    def sin_mlflow(nombre, *resto, **mas):
        if nombre.split(".")[0] == "mlflow":
            raise ImportError(nombre)
        return original(nombre, *resto, **mas)

    monkeypatch.setattr(builtins, "__import__", sin_mlflow)
    with pytest.raises(DependenciaFaltante) as error:
        registro.registrar(aprobado, "v1")
    assert error.value.codigo_salida == 2
    assert f'python -m pip install "mlflow{registro.VERSION_MLFLOW}"' in error.value.que_hacer


def test_la_version_de_mlflow_es_la_del_kit():
    proyecto = (FUENTE.parent / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'^mlflow = \["mlflow(.+)"\]$', proyecto, re.MULTILINE)[1] == (
        registro.VERSION_MLFLOW
    )


def test_no_se_anota_un_archivo_que_no_es_el_aprobado(aprobado):
    archivo = campeon.carpeta(aprobado) / modelo.ARCHIVO
    archivo.write_bytes(archivo.read_bytes() + b"x")
    with pytest.raises(ErrorModelo, match="huella"):
        registro.registrar(aprobado, "v1")
    with pytest.raises(ErrorModelo, match="No existe el candidato v9"):
        registro.registrar(aprobado, "v9")


@pytest.mark.parametrize(
    ("direccion", "visible"),
    [
        ("https://ana:clave@mlflow.example.com:5000/x", "https://mlflow.example.com:5000/x"),
        ("https://mlflow.example.com", "https://mlflow.example.com"),
        ("sqlite:////ruta/con@arroba/mlflow.db", "sqlite:////ruta/con@arroba/mlflow.db"),
    ],
)
def test_la_direccion_se_muestra_sin_clave(direccion, visible):
    assert registro._sin_clave(direccion) == visible


# --- con MLflow de verdad -------------------------------------------------------------------


def test_anota_una_vez_y_mueve_los_alias(aprobado, capfd):
    mlflow = pytest.importorskip("mlflow")
    p = aprobado
    p.registro.nombre = p.registro.experimento = "Caso d'Ana 100% ñ"
    primero = registro.registrar(p, "v1")
    assert (primero["alias"], primero["numero"], primero["nuevo"]) == ("champion", 1, True)
    repetido = registro.registrar(p, "v1")
    assert (repetido["numero"], repetido["nuevo"]) == (1, False)
    assert registro.registrar(p, "v2")["alias"] == "challenger"
    cliente = mlflow.MlflowClient()

    def alias() -> dict:
        encontrados = cliente.get_registered_model(p.nombre_registro).aliases
        return {k: str(v) for k, v in encontrados.items()}

    assert alias() == {"champion": "1", "challenger": "2"}
    promocion.promover(p, "v2", "Ana Prueba")
    registro.registrar(p, "v2")
    assert alias() == {"champion": "2", "previous": "1"}
    promocion.regresar(p, "Luis Prueba", "falló")
    registro.registrar(p, "v1")
    assert alias() == {"champion": "1", "previous": "2"}
    etiquetas = cliente.get_model_version(p.nombre_registro, "1").tags
    assert etiquetas["aprobado_por"] == "Luis Prueba"
    assert etiquetas["sha256"] == campeon.leer(p)["sha256"]
    # La salida estándar es sólo del resultado: MLflow no puede escribir en ella.
    assert capfd.readouterr().out == ""


def test_con_json_solo_se_imprime_el_json(aprobado):
    pytest.importorskip("mlflow")
    r = subprocess.run(
        [sys.executable, "-m", "mlsas", "registrar", "--json"],
        cwd=aprobado.raiz,
        env={**os.environ, "PYTHONPATH": str(FUENTE)},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["alias"] == "champion"


def test_un_servidor_que_no_contesta_falla_pronto_y_claro(aprobado, monkeypatch):
    pytest.importorskip("mlflow")
    monkeypatch.setenv("MLFLOW_HTTP_REQUEST_TIMEOUT", "1")
    with socket.create_server(("127.0.0.1", 0)) as mudo:  # acepta y nunca responde
        puerto = mudo.getsockname()[1]
        monkeypatch.setenv("MLFLOW_TRACKING_URI", f"http://ana:secreto@127.0.0.1:{puerto}")
        inicio = time.monotonic()
        with pytest.raises(ErrorMLSAS, match="MLflow no aceptó") as error:
            registro.registrar(aprobado, "v1")
    assert time.monotonic() - inicio < 15
    assert "secreto" not in str(error.value) and "MLFLOW_TRACKING_URI" in error.value.que_hacer
    assert "MLFLOW_HTTP_REQUEST_MAX_RETRIES" not in os.environ


def test_un_nombre_que_mlflow_no_acepta_se_explica(aprobado):
    pytest.importorskip("mlflow")
    aprobado.registro.nombre = "ventas/demanda"
    with pytest.raises(ErrorMLSAS, match="no pueden llevar /"):
        registro.registrar(aprobado, "v1")
