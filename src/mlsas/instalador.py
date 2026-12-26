"""Pone las skills, los subagentes y las reglas del kit donde las busca cada agente.

Hay una sola fuente (``plugins/kit-ml-sas``) y tres programas que la buscan en lugares distintos:

===========  =========================  ======================  ===================================
qué          Claude Code                Codex                   GitHub Copilot
===========  =========================  ======================  ===================================
skills       ``.claude/skills``         ``.agents/skills``      ``.agents/skills``
subagentes   ``.claude/agents``         ``.codex/agents``       ``.github/agents``
reglas       ``CLAUDE.md`` y AGENTS.md  ``AGENTS.md``           ``AGENTS.md``
gancho       ``.claude/settings.json``  ``.codex/hooks.json``   ``.github/hooks/mlsas.json``
MCP          ``.mcp.json``              ``.codex/config.toml``  ``.mcp.json``
===========  =========================  ======================  ===================================

Unos archivos son **propios**: el kit los escribe enteros. Otros son **compartidos** (``AGENTS.md``
y los de configuración): ahí sólo pone, cambia o quita su parte. En los dos casos anota la huella
de lo que puso, y lo que una persona cambió después no se toca sin ``forzar``.

La lista de lo instalado queda en ``.mlsas-instalacion.json``, que va a git con lo demás. Instalar
y quitar sólo cambian esa lista: el resto del trabajo es dejar la carpeta como dice la lista. Por
eso el comando se puede repetir, y si se corta a la mitad basta con volver a correrlo.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__, recursos, salida
from .errores import ErrorConfiguracion, ErrorMLSAS

ARNESES = {"claude": "Claude Code", "codex": "Codex", "copilot": "GitHub Copilot"}
REGISTRO = ".mlsas-instalacion.json"
_PLUGIN = "plugins/kit-ml-sas"

Instalado = dict[str, set[str]]
"""Qué programas tienen cada cosa: ``{"para": {...}, "gancho": {...}, "mcp": {...}}``."""
_COSAS = ("para", "gancho", "mcp")


@dataclass
class Cambio:
    """Qué pasó (o pasaría) con un archivo.

    ``crear``, ``actualizar``, ``borrar``, ``igual``; ``tuyo``: lo cambió una persona y se queda;
    ``distinto``: lo cambió una persona y además el kit trae otra versión; ``a_mano``: el kit no
    puede cambiarlo sin riesgo. Los dos últimos necesitan que alguien los mire.
    """

    accion: str
    ruta: str
    motivo: str = ""


@dataclass
class Resultado:
    carpeta: Path
    instalado: dict[str, list[str]]
    simulado: bool = False
    cambios: list[Cambio] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    siguientes: list[str] = field(default_factory=list)

    @property
    def pendientes(self) -> list[Cambio]:
        return [c for c in self.cambios if c.accion in ("distinto", "a_mano")]


def _huella(datos: bytes | str) -> str:
    """SHA-256 sin contar el fin de línea, que git cambia en Windows."""
    if isinstance(datos, str):
        datos = datos.encode("utf-8")
    return hashlib.sha256(datos.replace(b"\r\n", b"\n")).hexdigest()


def _leer(ruta: Path) -> bytes | None:
    try:
        return ruta.read_bytes() if ruta.is_file() else None
    except OSError as error:
        raise ErrorMLSAS(f"No pude leer {ruta}: {error.strerror}.") from error


# --- archivos propios -----------------------------------------------------------------------


def _personal(arnes: str) -> Path:
    """Carpeta personal de cada programa. Cada uno deja moverla con una variable."""
    variable, nombre = {
        "claude": ("CLAUDE_CONFIG_DIR", ".claude"),
        "codex": ("CODEX_HOME", ".codex"),
        "copilot": ("COPILOT_HOME", ".copilot"),
    }[arnes]
    return Path(os.environ.get(variable) or Path.home() / nombre)


def _destinos(base: Path, usuario: bool) -> dict[str, tuple[Path, Path, str]]:
    """Por programa: carpeta de skills, carpeta de subagentes y terminación de los subagentes."""
    claude, codex, copilot = (
        [_personal(a) for a in ARNESES]
        if usuario
        else [base / ".claude", base / ".codex", base / ".github"]
    )
    return {
        "claude": (claude / "skills", claude / "agents", ".md"),
        "codex": (base / ".agents/skills", codex / "agents", ".toml"),
        "copilot": (base / ".agents/skills", copilot / "agents", ".agent.md"),
    }


def _limpio(ruta: Path) -> bytes:
    """El archivo con ``\\n``, aunque git lo haya bajado con el fin de línea de Windows."""
    datos = ruta.read_bytes()
    return datos if b"\0" in datos else datos.replace(b"\r\n", b"\n")


def _del_kit(relativa: str, patron: str) -> dict[Path, bytes]:
    """Archivos de una carpeta del kit, con su ruta dentro de ella."""
    origen = recursos.carpeta(_PLUGIN) / relativa
    return {
        ruta.relative_to(origen): _limpio(ruta)
        for ruta in sorted(origen.glob(patron))
        if ruta.is_file() and "__pycache__" not in ruta.parts and ruta.name != ".DS_Store"
    }


def _propios(base: Path, instalado: Instalado, usuario: bool) -> dict[Path, bytes]:
    archivos: dict[Path, bytes] = {}
    for arnes, (skills, agentes, terminacion) in _destinos(base, usuario).items():
        if arnes not in instalado["para"]:
            continue
        for ruta, datos in _del_kit("skills", "*/**/*").items():
            archivos[skills / ruta] = datos
        origen = ("codex/agents", "*.toml") if arnes == "codex" else ("agents", "*.md")
        for ruta, datos in _del_kit(*origen).items():
            archivos[agentes / f"{ruta.stem}{terminacion}"] = datos
    plantillas = recursos.carpeta("plantillas/arneses")
    if "claude" in instalado["para"] and not usuario:
        archivos[base / "CLAUDE.md"] = _limpio(plantillas / "CLAUDE.md")
    if "copilot" in instalado["gancho"]:
        archivos[base / ".github/hooks/mlsas.json"] = _limpio(plantillas / "copilot-ganchos.json")
    return archivos


# --- archivos compartidos -------------------------------------------------------------------


class _NoSePuede(Exception):
    """El archivo no se puede cambiar sin riesgo. Lleva el motivo y qué hacer."""


class _Parte:
    """La parte del kit dentro de un archivo que también es de otros.

    ``nueva`` es lo que el kit quiere tener ahí. Los métodos reciben el texto del archivo.
    """

    def __init__(self, ruta: str, nueva: str) -> None:
        self.ruta, self.nueva = ruta, nueva

    def hallar(self, texto: str) -> str | None:
        raise NotImplementedError

    def poner(self, texto: str) -> str:
        raise NotImplementedError

    def quitar(self, texto: str) -> str:
        raise NotImplementedError


class _Bloque(_Parte):
    """Texto entre dos renglones de comentario."""

    _MARCAS = re.compile(
        r"^[^\n]*mlsas:inicio\b[^\n]*\n(.*?)^[^\n]*mlsas:fin\b[^\n]*(?:\n|\Z)", re.S | re.M
    )

    def __init__(self, ruta: str, plantilla: Path) -> None:
        super().__init__(ruta, plantilla.read_text(encoding="utf-8").strip() + "\n")
        comentario = "# {}\n" if ruta.endswith(".toml") else "<!-- {} -->\n"
        abre = comentario.format("mlsas:inicio (este bloque lo escribe: mlsas instalar)")
        self.completo = abre + self.nueva + comentario.format("mlsas:fin")

    def _buscar(self, texto: str) -> re.Match[str] | None:
        hallado = self._MARCAS.search(texto)
        if len(re.findall(r"\bmlsas:(?:inicio|fin)\b", texto)) != (2 if hallado else 0):
            raise _NoSePuede(
                "las marcas mlsas:inicio y mlsas:fin no cuadran; borra las que haya y repite"
            )
        return hallado

    def hallar(self, texto: str) -> str | None:
        hallado = self._buscar(texto)
        return hallado[1] if hallado else None

    def poner(self, texto: str) -> str:
        hallado = self._buscar(texto)
        if hallado:
            return texto[: hallado.start()] + self.completo + texto[hallado.end() :]
        return f"{texto.rstrip()}\n\n{self.completo}" if texto.strip() else self.completo

    def quitar(self, texto: str) -> str:
        hallado = self._buscar(texto)
        if hallado is None:
            return texto
        lados = texto[: hallado.start()].rstrip(), texto[hallado.end() :].strip("\n")
        return "\n\n".join(x for x in lados if x) + "\n"


class _ServidorCodex(_Bloque):
    """El servidor MCP de Codex. Va marcado: reescribir un TOML perdería sus comentarios."""

    # Codex espera un solo segundo a los servidores, y Python tarda más en arrancar. Es un ajuste
    # general, que va antes de cualquier sección: sólo se pone si el archivo es nuevo.
    _ESPERA = "mcp_optional_startup_grace_ms = 8000\n"

    def _comprobar(self, texto: str) -> dict[str, Any]:
        try:
            return tomllib.loads(texto)
        except tomllib.TOMLDecodeError as error:
            raise _NoSePuede(f"no es TOML válido ({error}); corrígelo y repite") from error

    def hallar(self, texto: str) -> str | None:
        datos = self._comprobar(texto)
        hallado = super().hallar(texto)
        servidores = datos.get("mcp_servers", {})
        if hallado is None and "mlsas" in servidores:
            raise _NoSePuede("ya tiene un servidor mlsas; para usar el del kit, borra ese y repite")
        return hallado

    def quitar(self, texto: str) -> str:
        resto = super().quitar(texto)
        return "" if resto == self._ESPERA else resto

    def poner(self, texto: str) -> str:
        nuevo = super().poner(texto if texto.strip() else self._ESPERA)
        try:
            self._comprobar(nuevo)
        except _NoSePuede as error:
            raise _NoSePuede(
                "no puedo agregar el servidor sin dañar lo que ya tiene; agrégalo tú "
                "(docs/instalacion.md)"
            ) from error
        return nuevo


def _canonico(datos: Any) -> str:
    return json.dumps(datos, ensure_ascii=False, sort_keys=True)


class _Json(_Parte):
    """La parte del kit en un archivo JSON: ``pegar`` es lo que se agrega a mano si no se puede."""

    pegar: dict[str, Any]

    def _datos(self, texto: str) -> dict[str, Any]:
        try:
            datos = json.loads(texto) if texto.strip() else {}
        except ValueError as error:
            raise self._a_mano("no es JSON puro (¿tiene comentarios?)") from error
        if not isinstance(datos, dict):
            raise self._a_mano("no tiene la forma esperada")
        return datos

    def _a_mano(self, motivo: str) -> _NoSePuede:
        pegar = json.dumps(self.pegar, ensure_ascii=False)
        return _NoSePuede(f"{motivo}. Agrega tú esto con lo que ya hay: {pegar}")

    @staticmethod
    def _volcar(datos: dict[str, Any], como: str) -> str:
        """Con la misma sangría que ya tenía el archivo."""
        sangria = re.search(r'^([ \t]+)"', como, re.M)
        return json.dumps(datos, ensure_ascii=False, indent=sangria[1] if sangria else 2) + "\n"


class _Gancho(_Json):
    """El gancho en ``hooks.PreToolUse``. Claude Code y Codex usan la misma forma."""

    def __init__(self, ruta: str, plantilla: Path) -> None:
        self.pegar = json.loads(plantilla.read_text(encoding="utf-8"))
        self.grupos = self.pegar["hooks"]["PreToolUse"]
        super().__init__(ruta, _canonico(self.grupos))

    @staticmethod
    def _es_del_kit(gancho: Any) -> bool:
        if not isinstance(gancho, dict):
            return False
        orden = [gancho.get("command", ""), *(gancho.get("args") or [])]
        return bool(re.search(r"\bmlsas\b.*\bgancho\b", " ".join(map(str, orden))))

    def _separar(self, texto: str) -> tuple[dict[str, Any], list[Any], list[Any]]:
        """Todo el archivo, los grupos con el gancho del kit y los de otros."""
        datos = self._datos(texto)
        ganchos = datos.get("hooks", {})
        grupos = ganchos.get("PreToolUse", []) if isinstance(ganchos, dict) else None
        if not isinstance(grupos, list):
            raise self._a_mano("«hooks» no tiene la forma esperada")
        kit, otros = [], []
        for grupo in grupos:
            lista = grupo.get("hooks") if isinstance(grupo, dict) else None
            propios = [g for g in lista if self._es_del_kit(g)] if isinstance(lista, list) else []
            if not propios:
                otros.append(grupo)
                continue
            kit.append({**grupo, "hooks": propios})
            if ajenos := [g for g in lista if g not in propios]:
                otros.append({**grupo, "hooks": ajenos})
        return datos, kit, otros

    def hallar(self, texto: str) -> str | None:
        kit = self._separar(texto)[1]
        return _canonico(kit) if kit else None

    def poner(self, texto: str) -> str:
        datos, _, otros = self._separar(texto)
        datos["hooks"] = {**datos.get("hooks", {}), "PreToolUse": [*otros, *self.grupos]}
        return self._volcar(datos, texto)

    def quitar(self, texto: str) -> str:
        datos, _, otros = self._separar(texto)
        datos["hooks"]["PreToolUse"] = otros
        if not otros:
            del datos["hooks"]["PreToolUse"]
        if not datos["hooks"]:
            del datos["hooks"]
        return self._volcar(datos, texto)


class _Servidor(_Json):
    """El servidor ``mlsas`` en la lista de un archivo de MCP."""

    def __init__(self, ruta: str, plantilla: Path) -> None:
        self.pegar = json.loads(plantilla.read_text(encoding="utf-8"))
        ((self.lista, servidores),) = self.pegar.items()
        self.servidor = servidores["mlsas"]
        super().__init__(ruta, _canonico(self.servidor))

    def _servidores(self, texto: str) -> tuple[dict[str, Any], dict[str, Any]]:
        datos = self._datos(texto)
        servidores = datos.get(self.lista, {})
        if not isinstance(servidores, dict):
            raise self._a_mano(f"«{self.lista}» no tiene la forma esperada")
        return datos, servidores

    def hallar(self, texto: str) -> str | None:
        servidores = self._servidores(texto)[1]
        return _canonico(servidores["mlsas"]) if "mlsas" in servidores else None

    def poner(self, texto: str) -> str:
        datos, servidores = self._servidores(texto)
        return self._volcar({**datos, self.lista: {**servidores, "mlsas": self.servidor}}, texto)

    def quitar(self, texto: str) -> str:
        datos, servidores = self._servidores(texto)
        servidores.pop("mlsas", None)
        return self._volcar(datos, texto)


def _compartidos(instalado: Instalado) -> list[tuple[_Parte, bool]]:
    """Las partes que pone el kit y si cada una debe estar."""
    d = recursos.carpeta("plantillas/arneses")
    gancho, mcp = instalado["gancho"], instalado["mcp"]
    return [
        (_Bloque("AGENTS.md", d / "AGENTS.bloque.md"), bool(instalado["para"])),
        (_Gancho(".claude/settings.json", d / "claude-ganchos.json"), "claude" in gancho),
        (_Gancho(".codex/hooks.json", d / "codex-ganchos.json"), "codex" in gancho),
        (_Servidor(".mcp.json", d / "mcp.json"), bool(mcp & {"claude", "copilot"})),
        (_ServidorCodex(".codex/config.toml", d / "codex-mcp.toml"), "codex" in mcp),
    ]


def _abrir(crudo: bytes | None) -> tuple[str, Callable[[str], bytes]]:
    """El texto con ``\\n`` y sin BOM, y la función que lo guarda como venía."""
    try:
        texto = (crudo or b"").decode("utf-8")
    except UnicodeDecodeError as error:
        raise _NoSePuede("no está en UTF-8; guárdalo con esa codificación y repite") from error
    marca, windows = "\ufeff" * texto.startswith("\ufeff"), "\r\n" in texto

    def cerrar(nuevo: str) -> bytes:
        return (marca + (nuevo.replace("\n", "\r\n") if windows else nuevo)).encode("utf-8")

    return texto.removeprefix("\ufeff").replace("\r\n", "\n"), cerrar


def _vacio(texto: str) -> bool:
    """Si a un archivo que creó el kit ya no le queda nada de nadie."""
    try:
        datos = json.loads(texto)
    except ValueError:
        return not texto.strip()
    return isinstance(datos, dict) and all(v in ({}, []) for v in datos.values())


# --- comparar y escribir --------------------------------------------------------------------


class _Plan:
    """Compara lo que debe haber con lo que hay. Nada se toca hasta :meth:`ejecutar`."""

    def __init__(self, base: Path, usuario: bool, forzar: bool) -> None:
        self.base, self.forzar = base, forzar
        crudo = _leer(base / REGISTRO)
        try:
            registro = json.loads(crudo) if crudo else {}
            self.antes: Instalado = {x: set(registro.get(x, [])) & set(ARNESES) for x in _COSAS}
            self.partes: dict[str, dict[str, Any]] = dict(registro.get("partes", {}))
            # El registro llega con el repositorio: que no pueda señalar archivos de otro lado.
            self.archivos: dict[str, str] = {
                nombre: huella
                for nombre, huella in registro.get("archivos", {}).items()
                if usuario or Path(os.path.normpath(base / nombre)).is_relative_to(base)
            }
        except (ValueError, TypeError, AttributeError) as error:
            raise ErrorMLSAS(
                f"{base / REGISTRO} está dañado.",
                "Recupéralo con git. Si no puedes, bórralo y repite con --forzar.",
            ) from error
        self.cambios: list[Cambio] = []
        self.escribir: dict[Path, bytes] = {}
        self.borrar: list[Path] = []
        self.respaldar: list[Path] = []

    def _nombre(self, ruta: Path) -> str:
        dentro = ruta.is_relative_to(self.base)
        return (ruta.relative_to(self.base) if dentro else ruta).as_posix()

    def _anotar(self, accion: str, ruta: str, motivo: str = "") -> None:
        self.cambios.append(Cambio(accion, ruta, motivo))

    def propios(self, deseados: dict[Path, bytes]) -> None:
        for ruta, datos in deseados.items():
            self._propio(ruta, datos)
        # Si .claude/skills es un enlace a .agents/skills, borrar en uno borraría en el otro.
        nombres, reales = {self._nombre(r) for r in deseados}, {r.resolve() for r in deseados}
        for nombre in [n for n in self.archivos if n not in nombres]:
            ruta, anotada = self.base / nombre, self.archivos.pop(nombre)
            actual = _leer(ruta)
            if actual is None or ruta.resolve() in reales:
                continue
            cambiado = _huella(actual) != anotada
            if cambiado and not self.forzar:
                self._anotar("tuyo", nombre, "lo cambiaste, así que no lo borré")
                continue
            self.respaldar += [ruta] * cambiado
            self.borrar.append(ruta)
            self._anotar("borrar", nombre)

    def _propio(self, ruta: Path, datos: bytes) -> None:
        nombre, nueva = self._nombre(ruta), _huella(datos)
        actual, anotada = _leer(ruta), self.archivos.get(nombre)
        if nombre == "CLAUDE.md" and actual is not None:  # es de la persona, y basta un renglón
            if datos.strip() in actual:
                self._anotar("igual", nombre)
            else:
                renglon = datos.decode().strip()
                motivo = f"agrégale un renglón que diga {renglon}; sin él, Claude no ve las reglas"
                self._anotar("a_mano", nombre, motivo)
            return
        cambiado = actual is not None and _huella(actual) not in (nueva, anotada)
        if cambiado and not self.forzar:
            if anotada == nueva:
                self._anotar("tuyo", nombre, "lo cambiaste, así que se queda como está")
            elif anotada:
                self._anotar("distinto", nombre, "lo cambiaste y el kit trae otra versión")
            else:
                self._anotar("distinto", nombre, "ya existía y no lo puso mlsas")
            return
        self.archivos[nombre] = nueva
        if actual is not None and _huella(actual) == nueva:
            self._anotar("igual", nombre)
            return
        self.respaldar += [ruta] * cambiado
        self.escribir[ruta] = datos
        self._anotar("crear" if actual is None else "actualizar", nombre)

    def compartido(self, parte: _Parte, debe: bool) -> None:
        nombre, ruta = parte.ruta, self.base / parte.ruta
        anotada = self.partes.get(nombre)
        if not debe and anotada is None:
            return
        crudo = _leer(ruta)
        registro = anotada or {"creado": crudo is None}
        nueva, puesta = _huella(parte.nueva), registro.get("huella")
        try:
            texto, cerrar = _abrir(crudo)
            hallada = parte.hallar(texto)
            actual = None if hallada is None else _huella(hallada)
            cambiada = actual not in (None, nueva, puesta)
            if cambiada and not self.forzar:
                if debe and puesta == nueva:
                    self._anotar("tuyo", nombre, "cambiaste la parte de mlsas, así que se queda")
                else:
                    porque = "cambiaste la parte de mlsas" if puesta else "ya hablaba de mlsas"
                    self._anotar("distinto", nombre, f"{porque} y el kit la quiere distinta")
                return
            if debe:
                final = texto if actual == nueva else parte.poner(texto)
            else:
                final = texto if actual is None else parte.quitar(texto)
        except _NoSePuede as error:
            self._anotar("a_mano", nombre, str(error))
            return
        if debe:
            self.partes[nombre] = {"huella": nueva, "creado": registro["creado"]}
        else:
            del self.partes[nombre]
        self.respaldar += [ruta] * cambiada
        if final == texto:
            if crudo is not None:
                self._anotar("igual", nombre)
        elif not debe and registro["creado"] and _vacio(final):
            self.borrar.append(ruta)
            self._anotar("borrar", nombre)
        else:
            self.escribir[ruta] = cerrar(final)
            self._anotar("crear" if crudo is None else "actualizar", nombre)

    def ejecutar(self, instalado: Instalado) -> None:
        marca = f"{datetime.now():%Y%m%d-%H%M%S}"
        for ruta in self.respaldar:
            nombre = self._nombre(ruta).replace(":", "").lstrip("/")
            _escribir(self.base / ".mlsas/respaldo" / marca / nombre, ruta.read_bytes())
        if self.respaldar and not (self.base / ".mlsas/.gitignore").exists():
            _escribir(self.base / ".mlsas/.gitignore", b"*\n")
        for ruta, datos in self.escribir.items():
            _escribir(ruta, datos)
        topes = {self.base, *(_personal(a) for a in ARNESES)}
        for ruta in self.borrar:
            _borrar(ruta, topes)
        registro = self.base / REGISTRO
        if not any(instalado.values()):
            _borrar(registro, topes)
            return
        contenido = {
            "acerca": "Lo que puso «mlsas instalar». Va a git y no se edita a mano.",
            "version": __version__,
            **{x: [a for a in ARNESES if a in instalado[x]] for x in _COSAS},
            "archivos": dict(sorted(self.archivos.items())),
            "partes": dict(sorted(self.partes.items())),
        }
        datos = (json.dumps(contenido, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if _leer(registro) != datos:
            _escribir(registro, datos)


def _escribir(ruta: Path, datos: bytes) -> None:
    temporal = ruta.with_name(f".{ruta.name}.tmp")
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        temporal.write_bytes(datos)
        os.replace(temporal, ruta)
    except OSError as error:
        temporal.unlink(missing_ok=True)
        raise ErrorMLSAS(
            f"No pude escribir {ruta}: {error.strerror}.",
            "Si otro programa tiene abierto el archivo, ciérralo. Después repite el comando: sigue "
            "donde quedó.",
        ) from error


def _borrar(ruta: Path, topes: set[Path]) -> None:
    """Borra el archivo y las carpetas que quedaron vacías, sin pasar de ``topes``."""
    try:
        ruta.unlink(missing_ok=True)
        carpeta = ruta.parent
        while carpeta not in topes and not any(carpeta.iterdir()):
            carpeta.rmdir()
            carpeta = carpeta.parent
    except OSError as error:
        raise ErrorMLSAS(
            f"No pude borrar {ruta}: {error.strerror}.",
            "Si otro programa tiene abierto el archivo, ciérralo. Después repite el comando.",
        ) from error


# --- API ------------------------------------------------------------------------------------


def instalar(
    carpeta: Path,
    para: Iterable[str] | None = None,
    *,
    usuario: bool = False,
    gancho: bool = False,
    mcp: bool = False,
    simular: bool = False,
    forzar: bool = False,
) -> Resultado:
    """Instala o actualiza el kit en un proyecto.

    ``para``: ``claude``, ``codex``, ``copilot`` o ``todos``. Sin él se actualiza lo que ya estaba,
    o se instala para los tres si es la primera vez. ``gancho`` y ``mcp`` se suman a lo instalado.
    Con ``usuario``, ``carpeta`` es la personal y sólo se copian skills y subagentes.
    """
    plan = _Plan(_comprobar(carpeta, usuario, gancho or mcp), usuario, forzar)
    elegidos = _elegidos(para, plan.antes)
    instalado = {
        "para": plan.antes["para"] | elegidos,
        "gancho": plan.antes["gancho"] | (elegidos if gancho else set()),
        "mcp": plan.antes["mcp"] | (elegidos if mcp else set()),
    }
    r = _aplicar(plan, instalado, usuario, simular)
    r.avisos = _avisos(r, usuario)
    r.siguientes = _siguientes(r, usuario)
    return r


def quitar(
    carpeta: Path,
    para: Iterable[str] | None = None,
    *,
    usuario: bool = False,
    gancho: bool = False,
    mcp: bool = False,
    simular: bool = False,
    forzar: bool = False,
) -> Resultado:
    """Quita lo instalado. Con ``gancho`` o ``mcp`` quita sólo eso y lo demás se queda."""
    plan = _Plan(_comprobar(carpeta, usuario, gancho or mcp), usuario, forzar)
    if not any(plan.antes.values()):
        raise ErrorConfiguracion(
            f"En {plan.base} no hay nada que haya puesto mlsas instalar.",
            "Indica la carpeta con --en, o usa --usuario si lo instalaste para toda tu cuenta.",
        )
    elegidos = _elegidos(para, plan.antes)
    cosas = [x for x, pedida in (("gancho", gancho), ("mcp", mcp)) if pedida] or _COSAS
    instalado = {x: plan.antes[x] - (elegidos if x in cosas else set()) for x in _COSAS}
    return _aplicar(plan, instalado, usuario, simular)


def _comprobar(carpeta: Path, usuario: bool, extras: bool) -> Path:
    base = Path(os.path.abspath(carpeta))
    if not base.is_dir():
        raise ErrorConfiguracion(f"No existe la carpeta {base}.", "Revisa cómo está escrita.")
    if usuario and extras:
        raise ErrorConfiguracion(
            "El gancho y el servidor MCP se instalan en cada proyecto, no para toda tu cuenta.",
            "Entra a la carpeta del proyecto y repite el comando sin --usuario.",
        )
    if not usuario and base == Path.home():
        raise ErrorConfiguracion(
            f"{base} es tu carpeta personal, no la de un proyecto.",
            "Entra a la carpeta del proyecto. Si las quieres en todos, usa --usuario.",
        )
    if (base / _PLUGIN).is_dir():
        raise ErrorConfiguracion(
            f"{base} es la carpeta del propio kit.", "Indica la de tu proyecto con --en CARPETA."
        )
    return base


def _elegidos(para: Iterable[str] | None, antes: Instalado) -> set[str]:
    pedidos = set(para or [])
    desconocidos = pedidos - {*ARNESES, "todos"}
    if desconocidos:
        raise ErrorConfiguracion(
            f"No conozco el programa {', '.join(sorted(desconocidos))}.",
            f"Usa uno o varios de estos: {', '.join([*ARNESES, 'todos'])}.",
        )
    return set(ARNESES) if "todos" in pedidos else pedidos or antes["para"] or set(ARNESES)


def _aplicar(plan: _Plan, instalado: Instalado, usuario: bool, simular: bool) -> Resultado:
    plan.propios(_propios(plan.base, instalado, usuario))
    if not usuario:
        for parte, debe in _compartidos(instalado):
            plan.compartido(parte, debe)
    if not simular:
        plan.ejecutar(instalado)
    lista = {x: [a for a in ARNESES if a in instalado[x]] for x in _COSAS}
    return Resultado(plan.base, lista, simular, plan.cambios)


# --- avisos y texto -------------------------------------------------------------------------

_PLUGIN_ACTIVO = re.compile(r'"kit-ml-sas@[^"]+"\s*(?::\s*true|\]\s*enabled\s*=\s*true)')
_QUITAR_PLUGIN = {
    "claude": "claude plugin uninstall kit-ml-sas@kit-ml-sas",
    "codex": "codex plugin remove kit-ml-sas@kit-ml-sas",
    "copilot": "copilot plugin uninstall kit-ml-sas@kit-ml-sas",
}


def con_plugin(base: Path) -> list[str]:
    """Programas que ya tienen el kit instalado como plugin."""
    lugares = {
        "claude": [
            _personal("claude") / "settings.json",
            base / ".claude/settings.json",
            base / ".claude/settings.local.json",
        ],
        "codex": [_personal("codex") / "config.toml"],
        "copilot": [_personal("copilot") / "settings.json"],
    }
    return [
        arnes
        for arnes, rutas in lugares.items()
        if any(_PLUGIN_ACTIVO.search((_leer(r) or b"").decode("utf-8", "replace")) for r in rutas)
    ]


def _avisos(r: Resultado, usuario: bool) -> list[str]:
    para = r.instalado["para"]
    avisos = [
        f"{ARNESES[a]} ya tiene el kit como plugin y vas a ver cada skill dos veces. Deja sólo una "
        f"forma; para quitar el plugin: {_QUITAR_PLUGIN[a]}"
        for a in con_plugin(r.carpeta)
        if a in para
    ]
    if not usuario and (Path.home() / REGISTRO).is_file():
        avisos.append(
            "También las tienes en tu carpeta personal, y Codex las va a mostrar dos veces. Para "
            "quitar esas: mlsas instalar --usuario --quitar"
        )
    if r.instalado["gancho"] or r.instalado["mcp"]:
        comando = shutil.which("mlsas")
        if comando is None:
            avisos.append(
                "Esta terminal no encuentra el comando mlsas y el agente tampoco lo va a "
                "encontrar: así no funcionan ni el gancho ni el servidor MCP. Si está en .venv, "
                "activa ese entorno; si usaste uv, corre uv tool update-shell y abre otra terminal."
            )
        elif sys.prefix != sys.base_prefix and Path(comando).parent == Path(sys.executable).parent:
            avisos.append(
                "mlsas está en el entorno de este proyecto. Abre el agente desde una terminal con "
                "el entorno activado; si no, no funcionan ni el gancho ni el servidor MCP."
            )
    if "codex" in para and len(_leer(r.carpeta / "AGENTS.md") or b"") > 32 * 1024:
        avisos.append(
            "AGENTS.md pasa de 32 KB. Codex sólo lee el comienzo y las reglas del kit van al "
            "final: recorta lo demás."
        )
    return avisos


def _siguientes(r: Resultado, usuario: bool) -> list[str]:
    para, gancho, mcp = (r.instalado[x] for x in _COSAS)
    donde = "" if usuario else " en esta carpeta"
    pasos = []
    if "claude" in para:
        paso = f"Claude Code: abre una sesión nueva{donde} y escribe /skills para verlas."
        if "claude" in mcp:
            paso += " En /mcp, acepta el servidor mlsas."
        pasos.append(paso)
    if "codex" in para:
        confia = "" if usuario else ", responde que confías en ella"
        paso = f"Codex: abre una sesión nueva{donde}{confia} y escribe /skills para verlas."
        if "codex" in gancho:
            paso += " En /hooks, aprueba el gancho: hasta entonces no corre, y Codex no lo dice."
        pasos.append(paso)
    if "copilot" in para:
        paso = "GitHub Copilot: en la terminal, copilot skill list las muestra."
        if not usuario:
            paso += " Ahí y en VS Code, responde que confías en la carpeta"
            paso += ": sin eso no corre el gancho." if "copilot" in gancho else "."
        pasos.append(paso)
    if not usuario:
        pasos.append("Guarda en git los archivos nuevos: así todo el equipo trabaja con lo mismo.")
    return pasos


_VERBOS = {
    "crear": "nuevos",
    "actualizar": "actualizados",
    "borrar": "borrados",
    "igual": "sin cambio",
    "tuyo": "tuyos",
    "distinto": "por revisar",
    "a_mano": "por revisar",
}


def como_texto(r: Resultado) -> str:
    """Resumen por carpeta. Con nombre salen sólo los archivos que alguien debe mirar."""
    grupos: dict[str, Counter[str]] = {}
    for c in r.cambios:
        fuera = Path(c.ruta).is_absolute()
        grupo = c.ruta.rsplit("/", 1)[0] if fuera else "/".join(c.ruta.split("/")[:2])
        grupos.setdefault(grupo, Counter())[_VERBOS[c.accion]] += 1
    titulo = f"En {r.carpeta} ya no queda nada que haya puesto mlsas instalar."
    if any(r.instalado.values()):
        nombres = {x: ", ".join(ARNESES[a] for a in r.instalado[x]) for x in _COSAS}
        titulo = f"En {r.carpeta}: {nombres['para']}."
        titulo += f" Gancho: {nombres['gancho']}." if nombres["gancho"] else ""
        titulo += f" Servidor MCP: {nombres['mcp']}." if nombres["mcp"] else ""
    if r.simulado:
        titulo = f"SIMULACIÓN: no se escribió nada. Quedaría así.\n{titulo}"
    texto = [titulo]
    nada_nuevo = all(c.accion == "igual" for c in r.cambios)
    if nada_nuevo:
        texto.append(f"Todo estaba al día ({len(r.cambios)} archivos).")
    else:
        filas = [[g, ", ".join(f"{v}: {n}" for v, n in x.items())] for g, x in grupos.items()]
        texto.append(salida.tabla(["dónde", "archivos"], filas))
    mirar = [c for c in r.cambios if c.accion in ("tuyo", "distinto", "a_mano")]
    if mirar:
        etiquetas = [("NOTA" if c.accion == "tuyo" else "AVISO") for c in mirar]
        texto.append(
            "\n".join(f"[{e}] {c.ruta}: {c.motivo}." for e, c in zip(etiquetas, mirar, strict=True))
        )
    if any(c.accion == "distinto" for c in mirar):
        texto.append(
            "Para quedarte con lo del kit, repite con --forzar: lo tuyo se guarda antes en "
            ".mlsas/respaldo."
        )
    texto += [f"[AVISO] {a}" for a in r.avisos]
    if r.siguientes and not r.simulado and not nada_nuevo:
        texto.append("Sigue:\n" + "\n".join(f"- {s}" for s in r.siguientes))
    return "\n\n".join(texto)
