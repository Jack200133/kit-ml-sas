"""Los archivos de cada destino. Construir la imagen y registrar la tarea se prueba en GitHub."""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from mlsas import campeon, cli, config, despliegue, entrenamiento, promocion, recursos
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


def test_con_el_modelo_danado_no_escribe_nada(p):
    p.ruta("modelos/campeon/modelo.joblib").write_bytes(b"otra cosa")
    with pytest.raises(ErrorConfiguracion, match="modelo"):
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


def test_windows_no_acepta_corchetes_en_la_ruta(p, monkeypatch):
    monkeypatch.setattr(despliegue.sys, "platform", "win32")
    assert "carpeta" not in _donde(despliegue.revisar(p, "pc"), "error")
    p.raiz = p.raiz.rename(p.raiz.with_name("[2025] ventas"))
    assert "carpeta" in _donde(despliegue.revisar(p, "pc"), "error")


def test_avisa_de_lo_que_falta_alla(p, monkeypatch):
    monkeypatch.setenv("SAS_AUTHKEY", "default")
    avisos = _donde(despliegue.revisar(p, "docker"), "aviso")
    assert {"SAS_HOST", "SAS_AUTHKEY", "avisos", "corrida"} <= avisos
    monkeypatch.setenv("SAS_METODO", "simulado")
    monkeypatch.setenv("AVISO_CORREO", "equipo@ejemplo.com")
    avisos = _donde(despliegue.revisar(p, "docker"), "aviso")
    assert "SAS_METODO" in avisos and not {"SAS_HOST", "avisos"} & avisos


@pytest.mark.parametrize("destino", despliegue.DESTINOS)
def test_un_modelo_de_practica_solo_sirve_para_practicar(p, monkeypatch, destino):
    ficha = campeon.leer(p) | {"datos_simulados": True}
    campeon.ruta(p).write_text(yaml.safe_dump(ficha), "utf-8")
    monkeypatch.setenv("SAS_METODO", "iom")
    with pytest.raises(ErrorConfiguracion, match=r"datos inventados[\s\S]*extrae y entrena"):
        despliegue.preparar(p, destino)
    assert not p.ruta("despliegue").exists()

    monkeypatch.setenv("SAS_METODO", "simulado")
    hallazgos = despliegue.revisar(p, destino)
    assert "modelo" not in _donde(hallazgos, "error")
    (aviso,) = [x for x in hallazgos if x.donde == "SAS_METODO"]
    # En Connect ni practicar se puede: la base de práctica no va en lo que se publica.
    esperado = "la corrida fallaría" if destino == "posit" else "no para decidir"
    assert aviso.gravedad == "aviso" and esperado in aviso.mensaje


def test_avisa_si_ya_hay_otro_destino(p):
    """Los dos harían el mismo corte: la tabla se publica dos veces y el aviso llega repetido."""
    p.produccion.tabla_sas = "TRABAJO.PRONOSTICO"
    despliegue.preparar(p, "docker")
    assert "otro destino" not in _donde(despliegue.revisar(p, "docker"), "aviso")
    (aviso,) = [x for x in despliegue.revisar(p, "pc") if x.donde == "otro destino"]
    assert "docker" in aviso.mensaje and "TRABAJO.PRONOSTICO" in aviso.mensaje
    assert "se enciende solo" not in aviso.que_hacer

    despliegue.preparar(p, "actions")
    (aviso,) = [x for x in despliegue.revisar(p, "pc") if x.donde == "otro destino"]
    assert "docker, actions" in aviso.mensaje and "se enciende solo" in aviso.que_hacer
    p.ruta(despliegue.FLUJO).unlink()  # se quedaron sólo con los flujos que no tienen horario
    (aviso,) = [x for x in despliegue.revisar(p, "pc") if x.donde == "otro destino"]
    assert "actions" not in aviso.mensaje


def test_actions_exige_git(p):
    assert "git" in _donde(despliegue.revisar(p, "actions"), "aviso")  # campeón sin guardar
    (p.raiz / ".git").rename(p.raiz / "otra")
    assert "git" in _donde(despliegue.revisar(p, "actions"), "error")
    assert "git" in _donde(despliegue.revisar(p, "pc"), "aviso")
    subprocess.run(["git", "init", "-q"], cwd=p.raiz.parent, check=True)
    (error,) = [x for x in despliegue.revisar(p, "actions") if x.donde == "git"]
    assert error.gravedad == "error" and p.raiz.name in error.mensaje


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


def test_lo_de_una_pc_no_va_a_git(p):
    """Lleva sus rutas: en git, otra PC lo recibiría mal y cada una pisaría lo de las demás."""

    def git(*argumentos: str) -> str:
        quien = ["-c", "user.name=prueba", "-c", "user.email=prueba@ejemplo.com"]
        orden = ["git", *quien, *argumentos]
        r = subprocess.run(orden, cwd=p.raiz, check=True, capture_output=True, encoding="utf-8")
        return r.stdout

    shutil.copy(REPO / "plantillas" / "proyecto" / ".gitignore", p.raiz / ".gitignore")
    git("add", "-A")
    git("commit", "-q", "-m", "Proyecto")
    assert despliegue.preparar(p, "pc").escritos
    assert not git("status", "--porcelain")  # ni los archivos ni el registro de sus huellas

    for destino in ("docker", "actions"):
        despliegue.preparar(p, destino)
    assert "git" not in _donde(despliegue.revisar(p, "actions"), "aviso")
    git("add", ".github", "despliegue")
    subidos = set(git("ls-files", "despliegue", ".github").splitlines())
    assert not {x for x in subidos if x.startswith("despliegue/pc/")}
    assert {*despliegue._archivos(p, "actions"), "despliegue/docker/compose.yaml"} <= subidos


def test_no_deja_requisitos_de_otro_kit(p, monkeypatch):
    """Si se respetara, pediría la rueda que se acaba de borrar y nada se podría instalar."""
    despliegue.preparar(p, "docker")
    requisitos = p.ruta("despliegue/docker/requisitos.txt")
    with requisitos.open("a", encoding="utf-8") as archivo:
        archivo.write("holidays\n")
    antes = sorted(p.ruta("despliegue/docker").iterdir())
    monkeypatch.setattr(despliegue.empaque, "rueda", lambda: ("otro.whl", b"x"))
    with pytest.raises(ErrorConfiguracion, match="requisitos.txt"):
        despliegue.preparar(p, "docker")
    assert sorted(p.ruta("despliegue/docker").iterdir()) == antes
    requisitos.unlink()
    despliegue.preparar(p, "docker")
    assert "./otro.whl" in requisitos.read_text("utf-8")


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
def test_lo_que_compila_pip_no_es_plantilla(p, destino, tmp_path, monkeypatch):
    relativa, real = f"plantillas/despliegue/{destino}", recursos.carpeta
    copia = tmp_path / "instalado" / relativa
    shutil.copytree(real(relativa), copia)
    (copia / "__pycache__").mkdir(exist_ok=True)
    (copia / "__pycache__" / "index.cpython-312.pyc").write_bytes(b"\xff\xfe\x00")
    monkeypatch.setattr(recursos, "carpeta", lambda x: copia if x == relativa else real(x))
    escritos = despliegue.preparar(p, destino).escritos
    assert escritos and not [x for x in escritos if "__pycache__" in x]


def test_no_borra_lo_que_sobra_si_alguien_lo_cambio(p, monkeypatch):
    despliegue.preparar(p, "docker")
    archivos = despliegue._archivos(p, "docker")
    for sobra in ("certificados/LEEME.txt", "Dockerfile"):
        del archivos[f"despliegue/docker/{sobra}"]
    monkeypatch.setattr(despliegue, "_archivos", lambda *_: archivos)
    p.ruta("despliegue/docker/Dockerfile").write_text("FROM mio\n", "utf-8")
    assert despliegue.preparar(p, "docker").borrados == ["despliegue/docker/certificados/LEEME.txt"]
    assert p.ruta("despliegue/docker/Dockerfile").is_file()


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
    tarea = archivos["despliegue/pc/registrar-tarea.ps1"].decode("utf-8-sig")
    assert f"'{NOMBRE}'" in tarea
    assert re.search(r'ejecutar\.ps1`".* -Programada"', tarea)


def test_pc_linux_y_mac(p):
    guion = p.raiz / "despliegue" / "pc" / "ejecutar.sh"
    linux = despliegue._archivos(p, "pc", "linux")
    servicio = linux[f"despliegue/pc/mlsas-{NOMBRE}.service"].decode()
    assert f'ExecStart=/bin/bash "{guion}" --programada\n' in servicio
    assert "SuccessExitStatus=3 4" in servicio
    cron = linux["despliegue/pc/crontab.ejemplo"].decode()
    assert cron.endswith(f'/bin/bash "{guion}" --programada\n')
    mac = despliegue._archivos(p, "pc", "darwin")
    plist = plistlib.loads(mac[f"despliegue/pc/mlsas.{NOMBRE}.plist"])
    assert plist["ProgramArguments"] == ["/bin/bash", str(guion), "--programada"]
    assert [x["Weekday"] for x in plist["StartCalendarInterval"]] == [1, 2, 3, 4, 5]


def test_pc_con_una_ruta_rara(p, monkeypatch):
    p.raiz = p.raiz.rename(p.raiz.with_name("100% O'Brien & Cía"))
    monkeypatch.setattr(despliegue.sys, "executable", str(p.raiz / ".venv" / "python"))
    guion = str(p.raiz / "despliegue" / "pc" / "ejecutar.sh")
    linux = {Path(k).suffix: v.decode() for k, v in despliegue._archivos(p, "pc", "linux").items()}
    assert guion.replace("%", "%%") in linux[".service"]
    assert guion.replace("%", "\\%") in linux[".ejemplo"]
    relativo = str(Path(".venv") / "python")
    assert f"MLSAS_PYTHON:-{relativo}}}" in linux[".sh"]
    mac = despliegue._archivos(p, "pc", "darwin")[f"despliegue/pc/mlsas.{NOMBRE}.plist"]
    assert plistlib.loads(mac)["ProgramArguments"][1] == guion
    monkeypatch.setattr(despliegue.sys, "executable", "/o'otro/python")
    windows = despliegue._archivos(p, "pc", "win32")["despliegue/pc/ejecutar.ps1"]
    assert "o''otro" in windows.decode("utf-8-sig")


@pytest.mark.parametrize(
    ("sistema", "propio"),
    [
        ("win32", ["-SinSesion", "registrar-tarea.ps1 -Hora 06:37"]),
        ("linux", ["OnCalendar"]),
        ("darwin", ["Hour y Minute"]),
    ],
)
def test_pc_dice_que_preguntar_antes(p, monkeypatch, sistema, propio):
    monkeypatch.setattr(despliegue.sys, "platform", sistema)
    pasos = "\n".join(despliegue._siguientes_pc(p))
    for texto in ("rutas de este equipo", "a git", "listos los datos", "punto de partida", *propio):
        assert texto in pasos


def _python_falso(carpeta: Path) -> Path:
    """Un «Python» que termina en el código que pida CODIGO, para no depender de SAS."""
    if os.name == "nt":
        falso = carpeta / "falso.cmd"
        falso.write_text("@echo off\r\necho recibido: %*\r\nexit /b %CODIGO%\r\n", "ascii")
    else:
        falso = carpeta / "falso.sh"
        falso.write_text(
            '#!/bin/sh\necho "predicción lista"\necho "recibido: $*"\nexit "$CODIGO"\n', "utf-8"
        )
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
    assert not any("--programada" in x.read_text("utf-8") for x in registros)  # fue a mano
    subprocess.run(["/bin/bash", str(guion), "--programada"], env=entorno, capture_output=True)
    (nuevo,) = set(p.ruta(".mlsas/registros").glob("corrida-*.log")) - set(registros)
    assert "recibido: -m mlsas correr --programada\n" in nuevo.read_text("utf-8")


@pytest.mark.skipif(os.name == "nt" or shutil.which("timeout") is None, reason="no hay timeout")
def test_ejecutar_sh_no_deja_procesos_sueltos(p, tmp_path):
    """Ni al vencer el límite de tiempo ni cuando alguien detiene la tarea."""
    guion = p.ruta("despliegue/pc/ejecutar.sh")
    despliegue._guardar(guion, despliegue._archivos(p, "pc", "linux")["despliegue/pc/ejecutar.sh"])
    arranco, vivo = tmp_path / "arranco", tmp_path / "sigue-vivo"
    lento = tmp_path / "lento.sh"
    lento.write_text(f"#!/bin/sh\ntouch '{arranco}'\nsleep 2\ntouch '{vivo}'\n", "utf-8")
    lento.chmod(0o755)
    entorno = {"PATH": os.environ["PATH"], "MLSAS_PYTHON": str(lento)}
    r = subprocess.run(
        ["/bin/bash", str(guion)], env=entorno | {"MLSAS_LIMITE_MINUTOS": "0.005"},
        capture_output=True,
    )  # fmt: skip
    assert r.returncode == 124
    arranco.unlink()
    tarea = subprocess.Popen(["/bin/bash", str(guion)], env=entorno, stderr=subprocess.DEVNULL)
    limite = time.monotonic() + 5
    while not arranco.exists() and time.monotonic() < limite:
        time.sleep(0.02)
    tarea.terminate()
    assert tarea.wait(5) in (124, 143)
    time.sleep(2.2)
    assert not vivo.exists()


_PS = shutil.which("powershell") or shutil.which("pwsh")


@pytest.mark.skipif(_PS is None, reason="no hay PowerShell")
def test_ejecutar_ps1_devuelve_el_codigo(p, tmp_path):
    for nombre, datos in despliegue._archivos(p, "pc", "win32").items():
        despliegue._guardar(p.raiz / nombre, datos)
    orden = [_PS, "-NoProfile", "-NonInteractive"]
    orden += ["-ExecutionPolicy", "Bypass"] if os.name == "nt" else []
    orden += ["-File", str(p.ruta("despliegue/pc/ejecutar.ps1")), "-Python"]
    danado = tmp_path / "danado.exe"  # existe, pero el sistema no lo deja arrancar
    danado.write_text("no es un programa", "ascii")
    casos = ((_python_falso(tmp_path), 4), (tmp_path / "no-existe", 2), (danado, 2))
    for python, codigo in casos:
        r = subprocess.run(
            [*orden, str(python)], env=os.environ | {"CODIGO": str(codigo)}, capture_output=True
        )
        assert r.returncode == codigo, r.stdout + r.stderr
    registros = set(p.ruta(".mlsas/registros").glob("corrida-*.log"))
    assert any("no dejó arrancar Python" in x.read_text("utf-8-sig") for x in registros)
    assert not any("--programada" in x.read_text("utf-8-sig") for x in registros)  # fue a mano
    orden += [str(_python_falso(tmp_path)), "-Programada"]
    r = subprocess.run(orden, env=os.environ | {"CODIGO": "0"}, capture_output=True)
    (nuevo,) = set(p.ruta(".mlsas/registros").glob("corrida-*.log")) - registros
    assert r.returncode == 0
    assert "recibido: -m mlsas correr --programada" in nuevo.read_text("utf-8-sig")


# --- docker -----------------------------------------------------------------------------------


def test_docker_no_deja_entrar_claves_ni_datos(p):
    archivos = despliegue._archivos(p, "docker")
    compose = yaml.safe_load(archivos["despliegue/docker/compose.yaml"])
    correr = compose["services"]["correr"]
    assert correr["environment"]["SAS_CLAVE_ARCHIVO"] == "/run/secrets/sas_clave"
    (env,) = [x for x in correr["volumes"] if isinstance(x, dict)]
    assert env["read_only"] and env["bind"] == {"create_host_path": False}
    assert correr["read_only"] and correr["cap_drop"] == ["ALL"]
    assert compose["secrets"]["sas_clave"]["file"] == "./claves/sas_clave.txt"
    assert compose["services"]["mlflow"]["ports"] == ["127.0.0.1:5000:5000"]
    permitidos = archivos["despliegue/docker/Dockerfile.dockerignore"].decode().splitlines()
    assert permitidos[1] == "*"  # todo fuera, salvo lo que se nombra
    assert "!despliegue/docker/claves" not in permitidos and "**/.env" in permitidos
    assert archivos["despliegue/docker/claves/.gitignore"].decode().splitlines()[1] == "*"
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert f"python:{version}-slim" in archivos["despliegue/docker/Dockerfile"].decode()


def test_docker_dice_como_programarlo_y_como_practicar(p, monkeypatch):
    orden = "run --rm -T correr correr --programada"
    assert orden in despliegue._archivos(p, "docker")["despliegue/docker/compose.yaml"].decode()
    pasos = despliegue._siguientes_docker(p)
    assert pasos[-1].endswith(orden) and any("SAS_METODO=iom" in x for x in pasos)
    monkeypatch.setenv("SAS_METODO", "simulado")
    pasos = "\n".join(despliegue._siguientes_docker(p))
    assert "base de práctica" in pasos and "SAS_METODO=iom" not in pasos


# --- posit ------------------------------------------------------------------------------------


def test_posit_arma_una_carpeta_limpia(p):
    (p.raiz / ".env").write_text("SAS_CLAVE=secreta\n", "utf-8")
    for datos in ("src/muestra.csv", "sas/historia/muestra.csv"):
        (p.raiz / datos).write_text("a\n", "utf-8")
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


@pytest.mark.parametrize("codigo", [0, 1, 2, 3, 4])
def test_el_documento_de_posit_falla_si_no_hubo_resultado(p, tmp_path, monkeypatch, codigo):
    """Si terminara bien, Connect cambiaría el reporte bueno por uno vacío y no avisaría."""
    celdas = despliegue._archivos(p, "posit")["despliegue/posit/index.py"].decode()
    (tmp_path / "resumen.md").write_text("# Listo", "utf-8")
    corrida = {"caso": "x", "corte": "2025-01", "carpeta": str(tmp_path), "monitoreo": None}
    pantalla = SimpleNamespace(HTML=str, Markdown=str, display=print)
    monkeypatch.setitem(sys.modules, "IPython.display", pantalla)
    ordenes = []

    def correr(orden, **_):
        ordenes.append(orden[1:])
        return SimpleNamespace(returncode=codigo, stdout=json.dumps(corrida))

    monkeypatch.setattr(subprocess, "run", correr)
    variables: dict = {}
    if codigo in (0, 3):
        exec(celdas, variables)
        assert variables["alerta"] == (codigo == 3) == variables["asunto"].startswith("ALERTA")
    else:
        with pytest.raises(RuntimeError, match=f"código {codigo}"):
            exec(celdas, variables)
    assert ordenes == [["-m", "mlsas", "correr", "--programada", "--json"]]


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


def test_permisos_y_aviso(p):
    flujos = _flujos(p)
    correr, avisar = (flujos["mlsas-correr.yml"]["jobs"][x] for x in ("correr", "avisar"))
    assert correr["permissions"] == {"contents": "read"}
    assert avisar["permissions"] == {"issues": "write"}
    assert avisar["if"].endswith("codigo == '3'")


def test_acciones_fijadas_y_al_dia_con_las_del_kit(p):
    usadas: dict[str, set[str]] = {}
    rutas = [*(REPO / "plantillas/despliegue/actions").glob("*.yml")]
    rutas += (REPO / ".github/workflows").glob("*.yml")
    for ruta in rutas:
        for accion, version in re.findall(r"uses: ([\w/-]+)@(\S+)", ruta.read_text("utf-8")):
            assert re.fullmatch(r"[0-9a-f]{40}", version), f"{ruta.name}: {accion} sin fijar"
            usadas.setdefault(accion, set()).add(version)
    assert usadas and all(len(x) == 1 for x in usadas.values()), usadas


def _entorno(p, trabajo: str) -> dict[str, str]:
    """Las variables que el flujo le pasa a mlsas: ninguna otra llega."""
    pasos = _flujos(p)[f"mlsas-{trabajo}.yml"]["jobs"][trabajo]["steps"]
    (entorno,) = [x["env"] for x in pasos if "run" in x]
    return entorno


def test_actions_pasa_lo_que_necesitan_los_avisos(p):
    entorno = _entorno(p, "correr")
    fuente = (REPO / "src" / "mlsas" / "notificar.py").read_text("utf-8")
    nombres = set(re.findall(r'environ(?:\.get\(|\[)"(\w+)"', fuente))
    assert {"AVISO_CORREO", "SMTP_CLAVE"} <= nombres <= entorno.keys()
    secretos = {k for k, v in entorno.items() if "secrets." in v}
    assert secretos == {"SAS_CLAVE", "AVISO_WEBHOOK", "SMTP_CLAVE"}
    guia = REPO / "plugins/kit-ml-sas/skills/ml-desplegar/references/github-actions.md"
    assert not {x for x in entorno if f"`{x}`" not in guia.read_text("utf-8")}


def test_reentrenar_sabe_si_es_una_practica(p):
    """Sin SAS_METODO, un modelo de la base de práctica no se podría proponer."""
    assert "SAS_METODO" in _entorno(p, "reentrenar")


def _reloj(horas: float) -> type[datetime]:
    """La hora de un equipo que está a tantas horas de UTC."""

    class Reloj(datetime):
        @classmethod
        def now(cls):
            return cls(2025, 1, 1, tzinfo=timezone(timedelta(hours=horas)))

        def astimezone(self):
            return self

    return Reloj


@pytest.mark.parametrize(
    ("horas", "esperado"),
    [(-6, "37 12 * * 1-5"), (0, "37 6 * * 1-5"), (9, "37 21 * * 0-4"), (-12, "37 18 * * 1-5")],
)
def test_horario_en_utc(monkeypatch, horas, esperado):
    monkeypatch.setattr(despliegue, "datetime", _reloj(horas))
    assert despliegue._horario_utc()["cron"] == esperado


def test_actions_dice_a_que_hora_queda(p, monkeypatch):
    """Preparado en un contenedor, que está en UTC, nadie notaría que 06:37 no es su hora."""
    for horas, zona, cron, gravedad in (
        (-6, "UTC-06:00", "37 12 * * 1-5", "ok"),
        (0, "UTC", "37 6 * * 1-5", "aviso"),
    ):
        monkeypatch.setattr(despliegue, "datetime", _reloj(horas))
        (horario,) = [x for x in despliegue.preparar(p, "actions").avisos if x.donde == "horario"]
        assert horario.gravedad == gravedad
        assert f"06:37 de este equipo ({zona})" in horario.mensaje and cron in horario.mensaje
        flujo = p.ruta(despliegue.FLUJO).read_text("utf-8")
        assert f'cron: "{cron}"' in flujo and f"06:37 ({zona})" in flujo

    p.ruta(despliegue.FLUJO).write_text(flujo.replace(cron, "15 5 * * 1"), "utf-8")
    r = despliegue.preparar(p, "actions")
    assert r.respetados == [despliegue.FLUJO] and "horario" not in _donde(r.avisos, "aviso")


@pytest.fixture
def en_runner(p, tmp_path, monkeypatch):
    despliegue.preparar(p, "actions")
    guion = p.ruta("despliegue/actions/en_runner.py")
    ficha = importlib.util.spec_from_file_location("en_runner", guion)
    modulo = importlib.util.module_from_spec(ficha)
    ficha.loader.exec_module(modulo)
    monkeypatch.setenv("MLSAS_TRABAJO", str(tmp_path / "trabajo"))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "salidas"))
    return modulo


@pytest.mark.parametrize(
    ("evento", "pide"),
    [("schedule", ("correr", "--programada")), ("workflow_dispatch", ("correr",))],
)
def test_actions_distingue_el_horario_de_una_prueba(en_runner, monkeypatch, evento, pide):
    pedidos = []
    monkeypatch.setattr(en_runner, "mlsas", lambda _, *a: pedidos.append(a) or (0, {}))
    monkeypatch.setenv("GITHUB_EVENT_NAME", evento)
    assert en_runner.correr(Path("python")) == 0
    assert pedidos == [pide]


@pytest.mark.parametrize("codigo", [0, 2, 3])
def test_reentrenar_solo_propone(en_runner, tmp_path, monkeypatch, codigo):
    pedidos = []
    (tmp_path / "texto.md").write_text("La evidencia", "utf-8")
    propuesta = {"rama": "modelo/v2", "descripcion": str(tmp_path / "texto.md")}

    def mlsas(_, *argumentos, json_=False):
        pedidos.append(argumentos)
        return (codigo, {"version": "v2"}) if argumentos[0] == "reentrenar" else (0, propuesta)

    monkeypatch.setattr(en_runner, "mlsas", mlsas)
    monkeypatch.setenv("MOTIVO", "subió el error")
    assert en_runner.reentrenar(Path("python")) == (codigo if codigo == 2 else 0)
    salidas = tmp_path / "salidas"
    if codigo == 3:
        assert pedidos[1:] == [("proponer", "v2", "--motivo", "subió el error", "--subir")]
        assert "modelo/v2" in salidas.read_text("utf-8")
    else:
        assert len(pedidos) == 1 and not salidas.exists()


def test_el_runner_instala_otra_vez_si_cambian_los_requisitos(en_runner, tmp_path, monkeypatch):
    ordenes = []

    def correr(orden, **_):
        ordenes.append(orden)
        python = tmp_path / "trabajo" / "entorno" / "x"
        python.parent.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(en_runner.subprocess, "run", correr)
    for esperadas in (2, 2):
        en_runner.python_del_proyecto()
        assert len(ordenes) == esperadas
    with (en_runner.AQUI / "requisitos.txt").open("a", encoding="utf-8") as archivo:
        archivo.write("holidays\n")
    en_runner.python_del_proyecto()
    assert len(ordenes) == 4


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
