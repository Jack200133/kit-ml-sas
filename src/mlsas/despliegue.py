"""Paso 6: deja listos los archivos para que ``mlsas correr`` corra solo.

Todos los destinos ejecutan el mismo comando. Lo que cambia es quién lo llama, dónde vive la clave
y dónde quedan los datos:

- ``pc``: el programador de tareas del sistema (Windows, systemd, launchd).
- ``docker``: una imagen con Java y el proyecto; la llama el programador del servidor.
- ``posit``: un documento que Posit Connect ejecuta con su propio horario.
- ``actions``: GitHub Actions con un runner dentro de la red.

Aquí sólo se escriben archivos del proyecto. Registrar la tarea, construir la imagen o publicar lo
decide una persona.

``generados.json``, en la carpeta de cada destino, guarda la huella de lo que se escribió. Con eso,
repetir el comando actualiza lo que sigue igual y respeta lo que alguien cambió. El de ``pc`` no va
a git: esos archivos llevan rutas de un solo equipo.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from . import campeon, config, empaque, notificar, promocion, recursos, salida
from .config import Proyecto
from .errores import ErrorConfiguracion, ErrorMLSAS
from .salida import Hallazgo
from .sas.sesion import metodo_configurado

DESTINOS = ("pc", "docker", "posit", "actions")
REGISTRO = "generados.json"
PUBLICAR = "despliegue/posit/publicar"
FLUJO = ".github/workflows/mlsas-correr.yml"
REQUISITOS = "requisitos.txt"
_HORA, _MINUTO = 6, 37
_MARCADOR = re.compile(r"\{\{(\w+)\}\}")


@dataclass
class Resultado:
    destino: str
    simulado: bool = False
    escritos: list[str] = field(default_factory=list)
    iguales: list[str] = field(default_factory=list)
    respetados: list[str] = field(default_factory=list)
    """Los que una persona cambió: no se tocan sin ``--forzar``."""
    borrados: list[str] = field(default_factory=list)
    avisos: list[Hallazgo] = field(default_factory=list)
    siguientes: list[str] = field(default_factory=list)


def preparar(p: Proyecto, destino: str, forzar: bool = False, simular: bool = False) -> Resultado:
    """Revisa que el despliegue pueda funcionar y escribe sus archivos."""
    hallazgos = revisar(p, destino)
    errores = [x for x in hallazgos if x.gravedad == "error"]
    if errores:
        raise ErrorConfiguracion(
            f"Así no va a funcionar en '{destino}':\n" + "\n".join(f"  {x}" for x in errores),
            "Corrige eso y repite el comando. No se escribió nada.",
        )
    r = Resultado(destino, simular, avisos=hallazgos)
    _escribir(p, r, _archivos(p, destino), forzar)
    if destino == "posit":
        _armar_publicacion(p, r)
    if destino == "actions" and FLUJO not in r.respetados:
        r.avisos.append(_hora_de_actions())
    r.siguientes = _SIGUIENTES[destino](p)
    return r


# --- lo que haría fallar el despliegue --------------------------------------------------------


def revisar(p: Proyecto, destino: str) -> list[Hallazgo]:
    """Problemas que conviene ver ahora y no en la primera corrida programada."""
    if destino not in DESTINOS:
        raise ErrorConfiguracion(
            f"No existe el destino '{destino}'." if destino else "Falta decir dónde va a correr.",
            f"Usa uno de: {', '.join(DESTINOS)}. Si dudas, empieza con: mlsas desplegar pc",
        )
    h = [x for x in config.revisar(p) if x.gravedad == "error"]
    try:
        promocion.exigir_aprobado(p)
        _, ficha = campeon.cargar(p)
        campeon.exigir_misma_fuente(ficha, metodo_configurado() == "simulado")
    except ErrorMLSAS as error:
        h.append(Hallazgo("error", "modelo", error.mensaje, error.que_hacer))
    if destino == "pc" and sys.platform == "win32" and re.search(r"[\[\]]", str(p.raiz)):
        h.append(
            Hallazgo(
                "error",
                "carpeta",
                f"la ruta {p.raiz} tiene corchetes, y PowerShell los lee como un comodín",
                "Cambia el nombre de esa carpeta. Si el entorno de Python está adentro, vuelve a "
                "crearlo.",
            )
        )
    h += _revisar_git(p, destino)
    h += _revisar_otros(p, destino)
    h += _revisar_sas(destino)
    if destino == "posit" and not p.produccion.tabla_sas:
        h.append(
            Hallazgo(
                "aviso",
                "produccion.tabla_sas",
                "en Posit Connect el disco se borra al terminar: las predicciones se perderían",
                "Escribe en proyecto.yaml la tabla de SAS donde se publican.",
            )
        )
    if not notificar.configurado():
        h.append(
            Hallazgo(
                "aviso",
                "avisos",
                "aquí no están AVISO_WEBHOOK ni AVISO_CORREO: si falla, el kit no le avisa a nadie",
                "Ponlos donde va a correr, y pruébalos ahí con: mlsas diagnostico --aviso",
            )
        )
    if not any(p.ruta("reportes", "corridas").glob("*/corrida.json")):
        h.append(
            Hallazgo(
                "aviso",
                "corrida",
                "todavía no se ha corrido a mano",
                "Hazlo antes de programar: mlsas correr --sin-publicar --sin-avisar",
            )
        )
    return h


def _revisar_git(p: Proyecto, destino: str) -> list[Hallazgo]:
    actions = destino == "actions"
    carpeta = _git(p, "rev-parse", "--show-prefix")
    if carpeta is None:
        return [
            Hallazgo(
                "error" if actions else "aviso",
                "git",
                "el proyecto no está en git",
                "GitHub Actions corre lo que está en GitHub: git init, y súbelo a un repositorio "
                "privado."
                if actions
                else "Con git se puede volver atrás si un cambio sale mal: git init",
            )
        ]
    if not actions:
        return []
    if carpeta:
        return [
            Hallazgo(
                "error",
                "git",
                f"el proyecto está en la carpeta {carpeta} de otro repositorio, y GitHub sólo lee "
                "los flujos de la raíz",
                "Pásalo a un repositorio propio y privado.",
            )
        ]
    modelo = ("modelos/campeon", "modelos/campeon.yaml")
    if _git(p, "status", "--porcelain", "--ignored", "--", *modelo):
        return [
            Hallazgo(
                "aviso",
                "git",
                "el modelo aprobado tiene cambios que no están en git, y el runner no los vería",
                "Guárdalos: git add modelos/campeon modelos/campeon.yaml modelos/historial.md",
            )
        ]
    return []


def _git(p: Proyecto, *argumentos: str) -> str | None:
    """Lo que contesta git, o ``None`` si no está instalado o el proyecto no está en git."""
    try:
        r = subprocess.run(
            ["git", *argumentos],
            cwd=p.raiz,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return None
    return None if r.returncode else r.stdout.strip()


def _revisar_otros(p: Proyecto, destino: str) -> list[Hallazgo]:
    """Dos destinos programados harían dos veces el mismo corte."""
    marcas = {x: p.ruta("despliegue", x, REGISTRO) for x in DESTINOS if x != destino}
    if "actions" in marcas:
        marcas["actions"] = p.ruta(FLUJO)  # sin él, los otros flujos no tienen horario
    otros = [x for x, marca in marcas.items() if marca.is_file()]
    if not otros:
        return []
    tabla = p.produccion.tabla_sas
    publican = f"publican en la misma tabla ({tabla}) y " if tabla else ""
    apagar = (
        " El de actions se enciende solo cuando sus archivos llegan a la rama principal, y se "
        "apaga en GitHub: Actions > mlsas correr > Disable workflow."
    )
    return [
        Hallazgo(
            "aviso",
            "otro destino",
            f"también hay archivos para {', '.join(otros)}: si corre más de uno, {publican}los "
            "avisos llegan repetidos",
            "Deja programado sólo uno, y quita la tarea o el horario de lo demás."
            + (apagar if "actions" in otros else ""),
        )
    ]


def _revisar_sas(destino: str) -> list[Hallazgo]:
    """Fuera de esta PC sólo sirve IOM, con el servidor y la clave escritos en el destino."""
    metodo = metodo_configurado()
    if metodo == "simulado":
        para_que = (
            "allá no va a estar la base de práctica y la corrida fallaría"
            if destino == "posit"
            else "sirve para practicar el despliegue, no para decidir nada"
        )
        return [
            Hallazgo(
                "aviso",
                "SAS_METODO",
                f"vale 'simulado': {para_que}",
                "Para usarlo de verdad, conecta tu SAS en .env, extrae, entrena y que una persona "
                "apruebe ese modelo.",
            )
        ]
    if destino == "pc":
        return []
    if metodo in ("com", "cfg"):
        por_que = (
            "'com' sólo funciona en un Windows con Enterprise Guide"
            if metodo == "com"
            else "'cfg' usa un sascfg_personal.py que sólo está en este equipo"
        )
        return [
            Hallazgo(
                "aviso" if destino == "actions" else "error",
                "SAS_METODO",
                f"{por_que}, y allá no va a estar",
                "Prueba aquí con SAS_METODO=iom, SAS_HOST y SAS_PUERTO en .env: mlsas sas probar"
                + (". Si el runner es ese Windows, déjalo así." if destino == "actions" else ""),
            )
        ]
    h = []
    if not os.environ.get("SAS_HOST"):
        h.append(
            Hallazgo(
                "aviso",
                "SAS_HOST",
                "aquí no está definido, y allá la conexión es por IOM y lo necesita",
                "Compruébalo desde aquí con SAS_METODO=iom: mlsas sas probar",
            )
        )
    if os.environ.get("SAS_AUTHKEY") and destino != "actions":
        h.append(
            Hallazgo(
                "aviso",
                "SAS_AUTHKEY",
                "el archivo authinfo está en tu carpeta personal y allá no existe",
                "Usa SAS_USUARIO y la clave como dice la guía del destino.",
            )
        )
    return h


# --- qué archivos lleva cada destino ----------------------------------------------------------


def _archivos(p: Proyecto, destino: str, sistema: str = sys.platform) -> dict[str, bytes]:
    """Ruta en el proyecto y contenido final de cada archivo del destino."""
    plantillas = recursos.carpeta(f"plantillas/despliegue/{destino}")
    if destino == "pc":
        return _de_pc(p, plantillas, sistema)
    aqui = f"despliegue/{destino}"
    kit, contenido = empaque.rueda()
    valores = {
        "nombre": p.nombre,
        "version_python": f"{sys.version_info.major}.{sys.version_info.minor}",
    }
    if destino == "actions":
        valores |= _horario_utc()
        archivos = {
            f".github/workflows/{x.name}": _llenar(x, valores) for x in plantillas.glob("*.yml")
        }
        archivos[f"{aqui}/en_runner.py"] = _llenar(plantillas / "en_runner.py", valores)
    else:
        archivos = {
            f"{aqui}/{x.relative_to(plantillas).as_posix()}": _llenar(x, valores)
            for x in plantillas.rglob("*")
            if x.is_file()
            # Al instalar el kit, pip compila los .py: también los que son plantillas.
            and not {"gitignore", *empaque.SOBRAN} & set(x.relative_to(plantillas).parts)
        }
        ignorado = {"docker": "claves/.gitignore", "posit": ".gitignore"}[destino]
        archivos[f"{aqui}/{ignorado}"] = (plantillas / "gitignore").read_bytes()
    if destino != "posit":
        archivos[f"{aqui}/{kit}"] = contenido
        archivos[f"{aqui}/{REQUISITOS}"] = empaque.requisitos(p, kit).encode()
    return dict(sorted(archivos.items()))


def _de_pc(p: Proyecto, plantillas: Path, sistema: str) -> dict[str, bytes]:
    # Sin resolver enlaces: el Python de un entorno virtual es un enlace al del sistema.
    python = Path(sys.executable)
    if python.is_relative_to(p.raiz):
        python = python.relative_to(p.raiz)
    guion = str(p.raiz / "despliegue" / "pc" / "ejecutar.sh")
    valores = {"nombre": p.nombre, "python": str(python), "guion": guion}
    nombres = {x: x for x in ("ejecutar.sh",)}
    if sistema == "win32":
        nombres = {x.name: x.name for x in plantillas.glob("*.ps1")}
        valores["python"] = str(python).replace("'", "''")
    elif sistema == "darwin":
        nombres["mlsas.plist"] = f"mlsas.{p.nombre}.plist"
    else:
        nombres |= {
            "mlsas.service": f"mlsas-{p.nombre}.service",
            "mlsas.timer": f"mlsas-{p.nombre}.timer",
            "crontab.ejemplo": "crontab.ejemplo",
        }
    archivos = {}
    for plantilla, nombre in nombres.items():
        # Cada formato tiene su carácter especial dentro de una ruta.
        propio = {".service": guion.replace("%", "%%"), ".ejemplo": guion.replace("%", "\\%")}
        propio[".plist"] = escape(guion)
        en_ruta = {"guion": propio.get(Path(nombre).suffix, guion)}
        datos = _llenar(plantillas / plantilla, valores | en_ruta)
        if sistema == "win32":
            datos = b"\xef\xbb\xbf" + datos.replace(b"\n", b"\r\n")
        archivos[f"despliegue/pc/{nombre}"] = datos
    return archivos


def _llenar(ruta: Path, valores: dict[str, str]) -> bytes:
    texto = ruta.read_text(encoding="utf-8")
    return _MARCADOR.sub(lambda m: valores[m[1]], texto).encode("utf-8")


def _horario_utc() -> dict[str, str]:
    """La hora de la mañana en este equipo, escrita como la pide GitHub: en UTC."""
    ahora = datetime.now().astimezone()
    adelanto = ahora.utcoffset() or timedelta()
    zona = str(timezone(adelanto))  # "UTC-06:00": en Windows el nombre cambia con el idioma
    lunes = datetime(2024, 1, 1, _HORA, _MINUTO) - adelanto
    primero = lunes.isoweekday() % 7  # cron: 0 es domingo
    dias = ",".join(str((primero + i) % 7) for i in range(5))
    dias = f"{primero}-{primero + 4}" if primero <= 2 else dias
    return {
        "hora": f"{_HORA:02d}:{_MINUTO:02d}",
        "zona": zona,
        "cron": f"{lunes.minute} {lunes.hour} * * {dias}",
    }


def _hora_de_actions() -> Hallazgo:
    """El cron va en UTC: leyéndolo, nadie nota que no es la hora que quería."""
    h = _horario_utc()
    queda = (
        f"lunes a viernes a las {h['hora']} de este equipo ({h['zona']}); en el archivo, en UTC: "
        f"{h['cron']}"
    )
    if h["zona"] == "UTC":
        return Hallazgo(
            "aviso",
            "horario",
            f"{queda}. Casi todo contenedor o servidor está en UTC: puede que ésa no sea tu hora",
            f"Repite el comando en tu PC, o cambia cron en {FLUJO}.",
        )
    return Hallazgo(
        "ok", "horario", queda, f"Si no es la hora que quieres, cambia cron en {FLUJO}."
    )


# --- escribir sin pisar lo ajeno --------------------------------------------------------------


def _huella(datos: bytes) -> str:
    """Igual aunque git cambie los fines de línea."""
    return hashlib.sha256(datos.replace(b"\r\n", b"\n")).hexdigest()


def _escribir(p: Proyecto, r: Resultado, archivos: dict[str, bytes], forzar: bool) -> None:
    registro = p.ruta("despliegue", r.destino, REGISTRO)
    antes: dict[str, str] = (
        json.loads(registro.read_text(encoding="utf-8")) if registro.is_file() else {}
    )
    ahora = {}
    actuales = {x: _huella(p.ruta(x).read_bytes()) for x in archivos if p.ruta(x).is_file()}
    cambiados = {x for x, h in actuales.items() if h not in (_huella(archivos[x]), antes.get(x))}
    if forzar:
        cambiados.clear()
    if requisitos := next((x for x in cambiados if x.endswith(f"/{REQUISITOS}")), None):
        # Si se respetara, pediría la rueda anterior, que se borra, y las versiones de otro modelo.
        raise ErrorConfiguracion(
            f"Alguien cambió {requisitos}, y ahí van las versiones que abren el modelo aprobado.",
            "Pasa los paquetes que agregó al requirements.txt del proyecto, borra ese archivo y "
            "repite el comando. No se escribió nada.",
        )
    for nombre, datos in archivos.items():
        ruta, nueva, actual = p.ruta(nombre), _huella(datos), actuales.get(nombre)
        if nombre in cambiados:
            r.respetados.append(nombre)
            ahora |= {nombre: antes[nombre]} if nombre in antes else {}
            continue
        ahora[nombre] = nueva
        if actual == nueva:
            r.iguales.append(nombre)
            continue
        r.escritos.append(nombre)
        if not r.simulado:
            _guardar(ruta, datos)
    for nombre in antes.keys() - archivos.keys():  # por ejemplo, la rueda de la versión anterior
        ruta = p.ruta(nombre)
        if ruta.is_file() and _huella(ruta.read_bytes()) == antes[nombre]:
            r.borrados.append(nombre)
            if not r.simulado:
                ruta.unlink()
    if not r.simulado:
        salida.volcar_json(ahora, registro)


def _guardar(ruta: Path, datos: bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f"{ruta.name}.tmp")
    temporal.write_bytes(datos)
    salida.insistir(lambda: os.replace(temporal, ruta))


# --- la carpeta que se publica en Posit Connect -----------------------------------------------


def _armar_publicacion(p: Proyecto, r: Resultado) -> None:
    """Copia limpia con sólo lo necesario: Connect sube todo lo que encuentra, hasta un ``.env``."""
    r.escritos.append(f"{PUBLICAR}/")
    if r.simulado:
        return
    archivos = {
        x: p.ruta("despliegue", "posit", x).read_bytes() for x in ("index.py", "_quarto.yml")
    }
    kit, contenido = empaque.rueda()
    archivos[kit] = contenido
    archivos["requirements.txt"] = empaque.requisitos(p, kit, ["jupyter"]).encode()
    archivos[".python-version"] = f"{sys.version_info.major}.{sys.version_info.minor}\n".encode()
    carpetas = {x.carpeta for x in p.sas.conjuntos.values()}
    del_proyecto = [
        p.ruta(config.ARCHIVO),
        campeon.ruta(p),
        *p.ruta("src").rglob("*.py"),
        *(x for c in carpetas for x in p.ruta(c).glob("*") if x.suffix.lower() == ".sas"),
        *(x for x in campeon.carpeta(p, campeon.exigir(p)).rglob("*") if x.is_file()),
    ]
    archivos |= {x.relative_to(p.raiz).as_posix(): x.read_bytes() for x in del_proyecto}
    archivos["manifest.json"] = _manifiesto(archivos)

    destino = p.ruta(PUBLICAR)
    if destino.exists():
        shutil.rmtree(destino)
    for nombre, datos in archivos.items():
        _guardar(destino / nombre, datos)


def _manifiesto(archivos: dict[str, bytes]) -> bytes:
    """El que escribiría la herramienta de Posit, sin tener que instalar Quarto en esta PC."""
    python = archivos[".python-version"].decode().strip()
    contenido: dict[str, Any] = {
        "version": 1,
        "locale": "en_US.UTF-8",
        "metadata": {"appmode": "quarto-static"},
        "quarto": {"version": "1.11.10", "engines": ["jupyter"]},
        "python": {
            "version": f"{python}.0",
            "package_manager": {"name": "pip", "version": "", "package_file": "requirements.txt"},
        },
        "environment": {"python": {"requires": f"~={python}.0"}},
        "files": {
            nombre: {"checksum": hashlib.md5(datos, usedforsecurity=False).hexdigest()}
            for nombre, datos in sorted(archivos.items())
        },
    }
    return (json.dumps(contenido, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


# --- qué sigue --------------------------------------------------------------------------------


def _siguientes_pc(p: Proyecto) -> list[str]:
    hora = f"{_HORA:02d}:{_MINUTO:02d}"
    antes = [
        "Estos archivos llevan las rutas de este equipo: si va a correr en otro, repite el comando "
        "allá. No los subas a git",
        "Acuerda la hora con quien usa el resultado: antes de que lo necesite, y después de que "
        f"estén listos los datos. {hora} es sólo un punto de partida",
    ]
    if sys.platform == "win32":
        ps = "powershell -ExecutionPolicy Bypass -File despliegue\\pc\\"
        return [
            *antes,
            "¿Tu sesión de Windows queda abierta a esa hora? Bloqueada sirve. Si la cierras, "
            "registra la tarea con -SinSesion",
            f"Pruébalo a mano:           {ps}ejecutar.ps1",
            f"Registra la tarea:         {ps}registrar-tarea.ps1 -Hora {hora}",
            f'Córrela sin esperar:       schtasks /Run /TN "mlsas\\{p.nombre}"',
            f"Mira qué pasó:             {ps}estado-tarea.ps1",
        ]
    probar = "Pruébalo a mano:   bash despliegue/pc/ejecutar.sh; echo $?"
    if sys.platform == "darwin":
        archivo = f"mlsas.{p.nombre}.plist"
        return [
            *antes,
            f"Si es otra hora:   cambia Hour y Minute de los cinco días en despliegue/pc/{archivo}",
            probar,
            f"Copia el horario:  cp despliegue/pc/{archivo} ~/Library/LaunchAgents/",
            f"Actívalo:          launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/{archivo}",
        ]
    unidad = f"mlsas-{p.nombre}"
    return [
        *antes,
        f"Si es otra hora:   cambia OnCalendar en despliegue/pc/{unidad}.timer",
        probar,
        "Copia el horario:  mkdir -p ~/.config/systemd/user && "
        f"cp despliegue/pc/{unidad}.* ~/.config/systemd/user/",
        f"Actívalo:          systemctl --user daemon-reload && systemctl --user enable --now "
        f"{unidad}.timer && loginctl enable-linger",
        f"Míralo:            systemctl --user list-timers {unidad}.timer",
    ]


def _siguientes_docker(_: Proyecto) -> list[str]:
    dc = "docker compose -f despliegue/docker/compose.yaml"
    clave = "despliegue/docker/claves/sas_clave.txt"
    if metodo_configurado() == "simulado":
        antes = [
            f"Crea {clave} con cualquier texto: para practicar no hay clave, pero Compose lo pide",
            "Copia la base de práctica a donde la ve el contenedor, porque no va en la imagen: "
            "skill ml-desplegar, references/docker.md",
        ]
    else:
        antes = [
            f"La persona escribe la clave de SAS en {clave}; no va a git",
            "Servidor, usuario y avisos se leen de .env: pon SAS_METODO=iom, SAS_HOST y "
            "SAS_USUARIO",
        ]
    return [
        *antes,
        f"Construye:   {dc} build correr",
        f"Pruébalo:    {dc} run --rm correr; el código de salida es el de mlsas correr",
        "Prográmalo en el servidor, de lunes a viernes:  "
        f"{dc} run --rm -T correr correr --programada",
    ]


def _siguientes_posit(p: Proyecto) -> list[str]:
    variables = "SAS_METODO=iom, SAS_HOST, SAS_USUARIO y SAS_CLAVE"
    return [
        "Instala la herramienta de Posit:  uv tool install posit-cli   (o pipx install posit-cli)",
        "Entra a tu servidor:              posit connect login https://TU-SERVIDOR",
        f"Publica la primera vez:           posit connect deploy manifest {PUBLICAR}/manifest.json "
        f'--new --title "{p.nombre}"',
        f"Esa primera corrida falla: faltan las variables. Ponlas en Settings > Vars: {variables}",
        "Corre con Refresh Report y, cuando termine bien, pon el horario en Settings > Schedule",
        f"Las siguientes veces:             posit connect deploy manifest {PUBLICAR}/manifest.json "
        "--guid GUID",
    ]


def _siguientes_actions(_: Proyecto) -> list[str]:
    return [
        "El repositorio debe ser PRIVADO: con un runner propio en uno público, cualquiera puede "
        "ejecutar código en tu red",
        "Instala un runner dentro de la red de SAS, con la etiqueta 'sas': "
        "Settings > Actions > Runners > New self-hosted runner",
        "En Settings > Secrets and variables > Actions crea las variables MLSAS_TRABAJO, SAS_HOST "
        "y SAS_USUARIO, y el secreto SAS_CLAVE. Tu .env no llega al runner: si quieres avisos, "
        "crea ahí también los suyos",
        "Al final sube los archivos: en cuanto llegan a la rama principal, el horario se enciende "
        'solo.  git add .github despliegue/actions   luego  git commit -m "Programa la corrida"   '
        "y  git push",
        "Pruébalo en la pestaña Actions: 'mlsas correr' > Run workflow",
    ]


_SIGUIENTES = {
    "pc": _siguientes_pc,
    "docker": _siguientes_docker,
    "posit": _siguientes_posit,
    "actions": _siguientes_actions,
}


def como_texto(r: Resultado) -> str:
    """Lo que ve la persona: qué cambió, qué mirar y los pasos que le tocan."""
    verbo = "Se escribirían" if r.simulado else "Escrito"
    texto = [f"{verbo}:"] if r.escritos else ["Los archivos ya estaban al día."]
    texto += [f"  {x}" for x in r.escritos]
    texto += [f"  (se quita {x}: es de una versión anterior)" for x in r.borrados]
    if r.respetados:
        texto += ["", "No se tocaron, porque alguien los cambió (--forzar los reemplaza):"]
        texto += [f"  {x}" for x in r.respetados]
    if r.avisos:
        texto += ["", *map(str, r.avisos)]
    texto += ["", "Sigue esto, en orden:"]
    texto += [f"  {i}. {x}" for i, x in enumerate(r.siguientes, 1)]
    return "\n".join(texto)
