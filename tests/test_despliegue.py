"""Los archivos de cada destino. Construir la imagen y registrar la tarea se prueba en GitHub."""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from mlsas import campeon, cli, config, despliegue, entrenamiento, promocion
from mlsas.errores import ErrorConfiguracion

REPO = Path(__file__).resolve().parent.parent
NOMBRE = "demanda-prueba"


@pytest.fixture(scope="module")
def _aprobado(_modelos_de_proyecto, tmp_path_factory) -> Path:
    """Un proyecto con git y un modelo aprobado, en una carpeta con espacios y acentos."""
    raiz = tmp_path_factory.mktemp("despliegue") / "mi práctica"
    shutil.copytree(_modelos_de_proyecto["pronostico"], raiz)
    p = config.cargar(raiz)
    version = entrenamiento.entrenar(p, candidatos=["lineal"]).version
    promocion.promover(p, version, "Persona Ejemplo", "es una prueba")
    for carpeta, archivo in (("src", "variables.py"), ("sas/historia", "01_base.sas")):
        (raiz / carpeta).mkdir(parents=True, exist_ok=True)
        (raiz / carpeta / archivo).write_text("/* */\n" if "sas" in carpeta else "", "utf-8")
    (raiz / ".gitignore").write_text("datos/\nreportes/\n.mlsas/\nmodelos/candidatos/\n", "utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=raiz, check=True)
    return raiz


@pytest.fixture
def p(_aprobado, tmp_path, monkeypatch):
    for nombre in ("SAS_METODO", "SAS_HOST", "SAS_AUTHKEY", "AVISO_WEBHOOK", "AVISO_CORREO"):
        monkeypatch.delenv(nombre, raising=False)
    raiz = tmp_path / _aprobado.name
    shutil.copytree(_aprobado, raiz)
    return config.cargar(raiz)


def _donde(hallazgos, gravedad):
    return {x.donde for x in hallazgos if x.gravedad == gravedad}


# --- revisión previa --------------------------------------------------------------------------


def test_sin_modelo_aprobado_no_escribe_nada(crear_proyecto):
    p = crear_proyecto("pronostico")
    with pytest.raises(ErrorConfiguracion, match="modelo aprobado"):
        despliegue.preparar(p, "pc")
    assert not p.ruta("despliegue").exists()


@pytest.mark.parametrize("destino", ["", "nube"])
def test_destino_desconocido_dice_cuales_hay(p, destino):
    with pytest.raises(ErrorConfiguracion) as error:
        despliegue.preparar(p, destino)
    assert "pc, docker, posit, actions" in str(error.value)


def test_com_solo_sirve_en_windows(p, monkeypatch):
    monkeypatch.setenv("SAS_METODO", "com")
    assert "SAS_METODO" not in _donde(despliegue.revisar(p, "pc"), "error")
    for destino in ("docker", "posit"):
        assert "SAS_METODO" in _donde(despliegue.revisar(p, destino), "error")
    assert "SAS_METODO" in _donde(despliegue.revisar(p, "actions"), "aviso")


def test_avisa_de_lo_que_falta_alla(p, monkeypatch):
    monkeypatch.setenv("SAS_AUTHKEY", "default")
    avisos = _donde(despliegue.revisar(p, "docker"), "aviso")
    assert {"SAS_HOST", "SAS_AUTHKEY", "avisos", "corrida"} <= avisos
    monkeypatch.setenv("SAS_METODO", "simulado")
    monkeypatch.setenv("AVISO_CORREO", "equipo@ejemplo.com")
    avisos = _donde(despliegue.revisar(p, "docker"), "aviso")
    assert "SAS_METODO" in avisos and not {"SAS_HOST", "avisos"} & avisos


def test_actions_exige_git(p):
    assert "git" in _donde(despliegue.revisar(p, "actions"), "aviso")  # campeón sin guardar
    (p.raiz / ".git").rename(p.raiz / "otra")
    assert "git" in _donde(despliegue.revisar(p, "actions"), "error")
    assert "git" in _donde(despliegue.revisar(p, "pc"), "aviso")


def test_posit_avisa_que_las_predicciones_se_pierden(p):
    assert "produccion.tabla_sas" in _donde(despliegue.revisar(p, "posit"), "aviso")
    p.produccion.tabla_sas = "TRABAJO.PRONOSTICO"
    assert "produccion.tabla_sas" not in _donde(despliegue.revisar(p, "posit"), "aviso")


# --- escribir ---------------------------------------------------------------------------------


def test_respeta_lo_que_alguien_cambio(p):
    r = despliegue.preparar(p, "docker", simular=True)
    assert r.escritos and not p.ruta("despliegue").exists()
    r = despliegue.preparar(p, "docker")
    compose = "despliegue/docker/compose.yaml"
    assert compose in r.escritos
    r = despliegue.preparar(p, "docker")
    assert not r.escritos and compose in r.iguales

    # Que git en Windows cambie los fines de línea no cuenta como un cambio.
    dockerfile = p.ruta("despliegue/docker/Dockerfile")
    dockerfile.write_bytes(dockerfile.read_bytes().replace(b"\n", b"\r\n"))
    p.ruta(compose).write_text("name: mio\n", "utf-8")
    for _ in range(2):
        assert despliegue.preparar(p, "docker").respetados == [compose]
    assert p.ruta(compose).read_text("utf-8") == "name: mio\n"
    assert despliegue.preparar(p, "docker", forzar=True).escritos == [compose]
    assert despliegue.preparar(p, "docker").respetados == []


def test_actualiza_el_kit_y_quita_la_rueda_anterior(p, monkeypatch):
    despliegue.preparar(p, "actions")
    monkeypatch.setattr(
        despliegue.empaque, "rueda", lambda: ("kit_ml_sas-9-py3-none-any.whl", b"x")
    )
    r = despliegue.preparar(p, "actions")
    assert len(r.borrados) == 1 and not r.respetados
    ruedas = [x.name for x in p.ruta("despliegue/actions").glob("*.whl")]
    assert ruedas == ["kit_ml_sas-9-py3-none-any.whl"]
    assert ruedas[0] in p.ruta("despliegue/actions/requisitos.txt").read_text("utf-8")


@pytest.mark.parametrize("destino", ["docker", "posit", "actions"])
def test_no_quedan_marcadores(p, destino):
    for nombre, datos in despliegue._archivos(p, destino).items():
        if not nombre.endswith(".whl"):
            assert not re.search(rb"\{\{\w+\}\}", datos), nombre


def test_comando_con_json(p, capsys):
    assert cli.principal(["desplegar", "pc", "--proyecto", str(p.raiz), "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["destino"] == "pc" and r["escritos"] and r["siguientes"]
    assert cli.principal(["desplegar", "--proyecto", str(p.raiz)]) == 2


# --- pc ---------------------------------------------------------------------------------------


def test_pc_windows(p):
    archivos = despliegue._archivos(p, "pc", "win32")
    nombres = {Path(x).name for x in archivos}
    assert nombres == {"ejecutar.ps1", "registrar-tarea.ps1", "estado-tarea.ps1"}
    for datos in archivos.values():
        # Windows PowerShell 5.1 lee los acentos sólo si hay BOM.
        assert datos.startswith(b"\xef\xbb\xbf")
        assert datos.count(b"\n") == datos.count(b"\r\n")
        assert not re.search(rb"\{\{\w+\}\}", datos)
    assert f"'{NOMBRE}'" in archivos["despliegue/pc/registrar-tarea.ps1"].decode("utf-8-sig")


def test_pc_linux_y_mac(p):
    guion = p.raiz / "despliegue" / "pc" / "ejecutar.sh"
    linux = despliegue._archivos(p, "pc", "linux")
    servicio = linux[f"despliegue/pc/mlsas-{NOMBRE}.service"].decode()
    assert f'ExecStart=/bin/bash "{guion}"' in servicio
    assert "SuccessExitStatus=3 4" in servicio
    mac = despliegue._archivos(p, "pc", "darwin")
    plist = plistlib.loads(mac[f"despliegue/pc/mlsas.{NOMBRE}.plist"])
    assert plist["ProgramArguments"] == ["/bin/bash", str(guion)]
    assert [x["Weekday"] for x in plist["StartCalendarInterval"]] == [1, 2, 3, 4, 5]


def _python_falso(carpeta: Path) -> Path:
    """Un «Python» que termina en el código que pida CODIGO, para no depender de SAS."""
    if os.name == "nt":
        falso = carpeta / "falso.cmd"
        falso.write_text("@echo off\r\necho listo\r\nexit /b %CODIGO%\r\n", "ascii")
    else:
        falso = carpeta / "falso.sh"
        falso.write_text('#!/bin/sh\necho "predicción lista"\nexit "$CODIGO"\n', "utf-8")
        falso.chmod(0o755)
    return falso


@pytest.mark.skipif(os.name == "nt", reason="en Windows se usa ejecutar.ps1")
def test_ejecutar_sh_devuelve_el_codigo(p, tmp_path):
    despliegue.preparar(p, "pc")
    guion = p.ruta("despliegue/pc/ejecutar.sh")
    if not guion.is_file():
        guion.write_bytes(despliegue._archivos(p, "pc", "linux")["despliegue/pc/ejecutar.sh"])
    for codigo in (0, 3, 4):
        entorno = {"MLSAS_PYTHON": str(_python_falso(tmp_path)), "CODIGO": str(codigo)}
        r = subprocess.run(["/bin/bash", str(guion)], env=entorno, capture_output=True, text=True)
        assert r.returncode == codigo
        assert bool(r.stderr) == (codigo != 0)  # cron manda correo si algo se escribe
    r = subprocess.run(["/bin/bash", str(guion)], env={"MLSAS_PYTHON": "/no/existe"})
    assert r.returncode == 2
    registros = list(p.ruta(".mlsas/registros").glob("corrida-*.log"))
    assert any("predicción lista" in x.read_text("utf-8") for x in registros)


_PS = shutil.which("powershell") or shutil.which("pwsh")


@pytest.mark.skipif(_PS is None, reason="no hay PowerShell")
def test_ejecutar_ps1_devuelve_el_codigo(p, tmp_path):
    for nombre, datos in despliegue._archivos(p, "pc", "win32").items():
        despliegue._guardar(p.raiz / nombre, datos)
    orden = [_PS, "-NoProfile", "-NonInteractive"]
    orden += ["-ExecutionPolicy", "Bypass"] if os.name == "nt" else []
    orden += ["-File", str(p.ruta("despliegue/pc/ejecutar.ps1")), "-Python"]
    for python, codigo in ((_python_falso(tmp_path), 4), (tmp_path / "no-existe", 2)):
        r = subprocess.run(
            [*orden, str(python)], env=os.environ | {"CODIGO": str(codigo)}, capture_output=True
        )
        assert r.returncode == codigo, r.stdout + r.stderr


# --- docker -----------------------------------------------------------------------------------


def test_docker_no_deja_entrar_claves_ni_datos(p):
    archivos = despliegue._archivos(p, "docker")
    compose = yaml.safe_load(archivos["despliegue/docker/compose.yaml"])
    correr = compose["services"]["correr"]
    assert correr["environment"]["SAS_CLAVE_ARCHIVO"] == "/run/secrets/sas_clave"
    assert compose["secrets"]["sas_clave"]["file"] == "./claves/sas_clave.txt"
    assert compose["services"]["mlflow"]["ports"] == ["127.0.0.1:5000:5000"]
    permitidos = archivos["despliegue/docker/Dockerfile.dockerignore"].decode().splitlines()
    assert permitidos[1] == "*"  # todo fuera, salvo lo que se nombra
    assert "!despliegue/docker/claves" not in permitidos and "**/.env" in permitidos
    assert archivos["despliegue/docker/claves/.gitignore"].decode().splitlines()[1] == "*"
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert f"python:{version}-slim" in archivos["despliegue/docker/Dockerfile"].decode()


# --- posit ------------------------------------------------------------------------------------


def test_posit_arma_una_carpeta_limpia(p):
    (p.raiz / ".env").write_text("SAS_CLAVE=secreta\n", "utf-8")
    (p.raiz / "src" / "muestra.csv").write_text("a\n", "utf-8")
    despliegue.preparar(p, "posit")
    publicar = p.ruta(despliegue.PUBLICAR)
    (publicar / "sobra.txt").write_text("de la vez anterior", "utf-8")
    despliegue.preparar(p, "posit")
    hay = {x.relative_to(publicar).as_posix() for x in publicar.rglob("*") if x.is_file()}
    manifiesto = json.loads((publicar / "manifest.json").read_text("utf-8"))
    assert hay == {*manifiesto["files"], "manifest.json"}
    assert {
        "index.py",
        "_quarto.yml",
        ".python-version",
        "requirements.txt",
        "proyecto.yaml",
        "src/variables.py",
        "sas/historia/01_base.sas",
        "modelos/campeon.yaml",
        "modelos/campeon/modelo.joblib",
    } <= hay
    assert not {x for x in hay if ".env" in x or x.endswith((".csv", ".parquet"))}
    assert "\njupyter\n" in (publicar / "requirements.txt").read_text("utf-8")
    campeon.cargar(config.cargar(publicar))  # la copia sirve: misma huella
    assert "publicar/" in p.ruta("despliegue/posit/.gitignore").read_text("utf-8")


# --- actions ----------------------------------------------------------------------------------


def _flujos(p) -> dict[str, dict]:
    archivos = despliegue._archivos(p, "actions")
    # YAML 1.1 lee la llave «on» como True.
    return {Path(k).name: yaml.safe_load(v) for k, v in archivos.items() if k.endswith(".yml")}


def test_un_pull_request_no_llega_al_runner_ni_a_los_secretos(p):
    for nombre, flujo in _flujos(p).items():
        disparadores = flujo[True]
        assert "pull_request_target" not in disparadores
        assert flujo["permissions"] == {}
        propios = [j for j in flujo["jobs"].values() if "self-hosted" in j["runs-on"]]
        if "pull_request" in disparadores:
            assert nombre == "mlsas-revisar.yml" and not propios
            assert "secrets." not in json.dumps(flujo)
        else:
            assert propios


def test_acciones_fijadas_y_al_dia_con_las_del_kit(p):
    usadas: dict[str, set[str]] = {}
    rutas = [*(REPO / "plantillas/despliegue/actions").glob("*.yml")]
    rutas += (REPO / ".github/workflows").glob("*.yml")
    for ruta in rutas:
        for accion, version in re.findall(r"uses: ([\w/-]+)@(\S+)", ruta.read_text("utf-8")):
            assert re.fullmatch(r"[0-9a-f]{40}", version), f"{ruta.name}: {accion} sin fijar"
            usadas.setdefault(accion, set()).add(version)
    assert usadas and all(len(x) == 1 for x in usadas.values()), usadas


@pytest.mark.parametrize(
    ("horas", "esperado"),
    [(-6, "37 12 * * 1-5"), (0, "37 6 * * 1-5"), (9, "37 21 * * 0-4"), (-12, "37 18 * * 1-5")],
)
def test_horario_en_utc(monkeypatch, horas, esperado):
    class Reloj(datetime):
        @classmethod
        def now(cls):
            return cls(2025, 1, 1, tzinfo=timezone(timedelta(hours=horas)))

        def astimezone(self):
            return self

    monkeypatch.setattr(despliegue, "datetime", Reloj)
    assert despliegue._horario_utc()["cron"] == esperado


def test_en_runner(p, tmp_path, monkeypatch):
    """El guion instala una vez, y deja el código para el trabajo que avisa."""
    despliegue.preparar(p, "actions")
    guion = p.ruta("despliegue/actions/en_runner.py")
    sin_carpeta = subprocess.run([sys.executable, str(guion), "correr"], capture_output=True)
    assert sin_carpeta.returncode == 1 and b"MLSAS_TRABAJO" in sin_carpeta.stderr

    codigo = (
        "import sys; sys.path.insert(0, sys.argv[1]); import en_runner\n"
        "en_runner.mlsas = lambda python, *a, json_=False: (int(sys.argv[2]), {})\n"
        "raise SystemExit(en_runner.correr('python'))"
    )
    for sale, final in ((0, 0), (3, 0), (4, 4), (2, 2)):
        salidas = tmp_path / f"salidas{sale}"
        r = subprocess.run(
            [sys.executable, "-c", codigo, str(guion.parent), str(sale)],
            env=os.environ | {"GITHUB_OUTPUT": str(salidas), "PYTHONUTF8": "1"},
            capture_output=True,
            encoding="utf-8",
        )
        assert r.returncode == final
        assert ("::error title=" in r.stdout) == (final != 0)
        assert salidas.read_text("utf-8").splitlines()[1] == str(sale)
