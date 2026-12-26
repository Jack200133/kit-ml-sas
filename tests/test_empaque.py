from __future__ import annotations

import base64
import hashlib
import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from mlsas import campeon, empaque, salida


@pytest.fixture(scope="module")
def rueda() -> tuple[str, bytes]:
    return empaque.rueda()


def _poner_modelo(p, **versiones) -> None:
    """Lo que ``requisitos`` lee del modelo aprobado, sin entrenar uno."""
    campeon.escribir(p, {"version": "v1", "sha256": "x", "candidato": "hgb"})
    salida.volcar_json({"versiones": versiones}, p.ruta("modelos/campeon/ficha.json"))


def test_la_rueda_trae_todo_y_su_lista_cuadra(rueda):
    nombre, contenido = rueda
    with zipfile.ZipFile(io.BytesIO(contenido)) as paquete:
        assert paquete.testzip() is None
        nombres = paquete.namelist()
        ficha = f"{nombre.removesuffix('-py3-none-any.whl')}.dist-info"
        assert nombres[-1] == f"{ficha}/RECORD"
        registro = paquete.read(f"{ficha}/RECORD").decode()
        for linea in registro.splitlines()[:-1]:
            archivo, huella, peso = linea.rsplit(",", 2)
            datos = paquete.read(archivo)
            assert len(datos) == int(peso)
            codificada = base64.urlsafe_b64encode(hashlib.sha256(datos).digest()).decode()
            assert huella == f"sha256={codificada.rstrip('=')}"
        metadatos = paquete.read(f"{ficha}/METADATA").decode()
    assert len(registro.splitlines()) == len(nombres)
    recursos = "mlsas/recursos"
    for esperado in (
        "mlsas/cli.py",
        f"{recursos}/plantillas/proyecto/.gitignore",
        f"{recursos}/plantillas/despliegue/docker/Dockerfile.dockerignore",
        f"{recursos}/plugins/kit-ml-sas/skills/ml-desplegar/SKILL.md",
        f"{recursos}/plugins/kit-ml-sas/.claude-plugin/plugin.json",
    ):
        assert esperado in nombres
    assert not [x for x in nombres if "__pycache__" in x or x.endswith(".pyc")]
    assert "Requires-Dist: pandas" in metadatos
    assert "Provides-Extra: sas\n" in metadatos


def test_la_rueda_no_cambia_si_el_kit_no_cambia(rueda):
    assert empaque.rueda() == rueda


def test_instalado_desde_la_rueda_funciona_y_se_empaca_igual(rueda, tmp_path):
    """Una rueda pura se instala extrayéndola; así la prueba no necesita pip ni internet."""
    nombre, contenido = rueda
    instalado = tmp_path / "instalado con ñ"
    zipfile.ZipFile(io.BytesIO(contenido)).extractall(instalado)
    codigo = (
        "import mlsas; from mlsas import cli, empaque, recursos\n"
        "print(mlsas.__file__); print(recursos.carpeta('plantillas/proyecto/.env.example'))\n"
        "print(empaque.rueda()[0])"
    )
    r = subprocess.run(
        [sys.executable, "-c", codigo],
        env=os.environ | {"PYTHONPATH": str(instalado), "PYTHONUTF8": "1"},
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr
    archivo, plantilla, otra = r.stdout.splitlines()
    for ruta in (archivo, plantilla):
        assert Path(ruta).resolve().is_relative_to(instalado.resolve())
    assert otra == nombre


def test_requisitos_fijan_las_versiones(crear_proyecto, monkeypatch):
    aqui = {"scikit-learn": "1.9.1", "pandas": "3.1.0", "holidays": "0.99", "saspy": "5.110.0"}
    monkeypatch.setattr(empaque, "_instalada", lambda nombre: aqui.get(nombre, ""))
    p = crear_proyecto("clasificacion")
    _poner_modelo(p, **{"scikit-learn": "1.10.0", "python": "3.12.3"})
    p.ruta("requirements.txt").write_text(
        "# comentario\n"
        "kit-ml-sas[sas] @ git+https://github.com/CUENTA/kit-ml-sas\n"
        "pytest>=8\n"
        "holidays>=0.4  # feriados\n"
        "otro @ https://ejemplo.com/otro.whl\n"
        "./local.whl\n"
        "-r mas.txt\n",
        encoding="utf-8",
    )
    lineas = empaque.requisitos(p, "kit.whl", ["jupyter"]).splitlines()
    assert "./kit.whl" in lineas
    assert "scikit-learn==1.10.0" in lineas  # la del modelo manda sobre la instalada
    assert "pandas==3.1.0" in lineas
    assert "saspy==5.110.0" in lineas
    assert "holidays==0.99" in lineas
    assert "otro @ https://ejemplo.com/otro.whl" in lineas
    assert "jupyter" in lineas
    (pywin32,) = [x for x in lineas if x.startswith("pywin32")]
    assert pywin32.partition("; ")[2] in (
        "platform_system == 'Windows'",
        'platform_system == "Windows"',
    )
    juntas = "\n".join(x for x in lineas if not x.startswith("#"))
    for ausente in ("pytest", "kit-ml-sas", "local.whl", "mas.txt", "lightgbm", "extra"):
        assert ausente not in juntas


def test_lightgbm_va_si_el_proyecto_lo_usa(crear_proyecto):
    p = crear_proyecto("regresion", modelo={"candidatos": ["lineal", "lightgbm"]})
    _poner_modelo(p)
    assert "\nlightgbm" in empaque.requisitos(p, "kit.whl")


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("numpy>=1.26", ("numpy", ">=1.26", "", "")),
        ("saspy>=5.1; extra == 'sas'", ("saspy", ">=5.1", "", "sas")),
        (
            "pywin32>=311; (platform_system == 'Windows') and extra == 'mcp'",
            ("pywin32", ">=311", "platform_system == 'Windows'", "mcp"),
        ),
        ("x[y,z]>=2 ; extra == \"e\" and os_name == 'nt'", ("x", ">=2", "os_name == 'nt'", "e")),
    ],
)
def test_lee_dependencias(texto, esperado):
    r = empaque._leer(texto)
    assert (r.nombre, r.version, r.condicion, r.extra) == esperado
