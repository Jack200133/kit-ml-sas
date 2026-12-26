"""Revisa que las skills, los documentos y los manifiestos del kit cuadren entre sí.

    python herramientas/revisar.py      termina en 1 si encontró algo

Encuentra lo que se rompe sin que falle ninguna prueba: una skill que un programa no carga, un
enlace a un archivo que no está, un comando ``mlsas`` que no existe con esas opciones, subagentes
sin regenerar, versiones distintas o la ficha de una tabla real que se coló al repositorio.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAIZ / "herramientas"), str(RAIZ / "src")]

import generar  # noqa: E402

SKILLS = generar.PLUGIN / "skills"
CAMPOS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
MAXIMO_DESCRIPCION = 1024
MAXIMO_SKILL = 7500
IGNORADAS = {".git", ".venv", ".ruff_cache", ".pytest_cache", "__pycache__", "node_modules", "dist"}


@dataclass(order=True)
class Hallazgo:
    archivo: str
    linea: int
    mensaje: str

    def __str__(self) -> str:
        lugar = f"{self.archivo}:{self.linea}" if self.linea else self.archivo
        return f"{lugar}: {self.mensaje}"


def documentos(raiz: Path) -> list[Path]:
    """Todos los ``.md`` del repositorio."""
    return sorted(
        r for r in raiz.rglob("*.md") if not IGNORADAS & set(r.relative_to(raiz).parts[:-1])
    )


def _leer(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")


# --- skills ---------------------------------------------------------------------------------


def revisar_skills(raiz: Path) -> Iterator[Hallazgo]:
    for carpeta in sorted(r for r in (raiz / SKILLS).glob("*") if r.is_dir()):
        ruta = carpeta / "SKILL.md"
        nombre = ruta.relative_to(raiz).as_posix()
        if not ruta.is_file():
            yield Hallazgo(nombre, 0, "falta este archivo")
            continue
        for mensaje in _revisar_skill(ruta, carpeta.name):
            yield Hallazgo(nombre, 0, mensaje)


def _revisar_skill(ruta: Path, carpeta: str) -> Iterator[str]:
    datos = ruta.read_bytes()
    if datos.startswith(b"\xef\xbb\xbf"):
        yield "tiene BOM y Codex no la carga: guárdala como UTF-8 sin BOM"
    peso = len(datos.replace(b"\r\n", b"\n"))
    if peso > MAXIMO_SKILL:
        yield f"pesa {peso} bytes y el máximo es {MAXIMO_SKILL}: pasa detalle a references/"
    partes = re.match(r"\ufeff?---\n(.*?)\n---\n", _leer(ruta), re.S)
    if not partes:
        yield "falta el encabezado entre líneas ---"
        return
    campos = dict(re.findall(r"^([\w-]+):[ ]*(.*)$", partes[1], re.M))
    if sobran := sorted(set(campos) - CAMPOS):
        yield f"campos que el formato no tiene: {', '.join(sobran)}"
    if campos.get("name") != carpeta:
        yield f"name dice '{campos.get('name', '')}' y la carpeta se llama '{carpeta}'"
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", carpeta):
        yield "el nombre sólo lleva minúsculas sin acento, números y guiones"
    try:
        descripcion = json.loads(campos.get("description", ""))
    except ValueError:
        descripcion = None
    if not isinstance(descripcion, str):
        yield "description va entre comillas dobles y en un solo renglón"
    elif not 0 < len(descripcion) <= MAXIMO_DESCRIPCION:
        yield f"description tiene {len(descripcion)} caracteres; van de 1 a {MAXIMO_DESCRIPCION}"


# --- enlaces --------------------------------------------------------------------------------

_ENLACE = re.compile(r"\]\(<?([^)\s>]+)>?\)")
_DE_SKILL = re.compile(r"`((?:references|assets|scripts)/[\w./-]+)`")


def revisar_enlaces(raiz: Path) -> Iterator[Hallazgo]:
    """Los enlaces entre archivos. Una skill no puede enlazar fuera de su carpeta: viaja sola."""
    for ruta in documentos(raiz):
        relativa = ruta.relative_to(raiz)
        de_skill = relativa.is_relative_to(SKILLS)
        skill = raiz / SKILLS / relativa.relative_to(SKILLS).parts[0] if de_skill else None
        for numero, renglon in enumerate(_leer(ruta).splitlines(), 1):
            destinos = [
                (ruta.parent, d) for d in _ENLACE.findall(renglon) if not re.match(r"\w+:|#", d)
            ]
            if skill:
                destinos += [(skill, d) for d in _DE_SKILL.findall(renglon)]
            for desde, destino in destinos:
                final = (desde / destino.partition("#")[0]).resolve()
                if not final.exists():
                    mensaje = f"enlaza a {destino}, que no existe"
                elif skill and not final.is_relative_to(skill.resolve()):
                    mensaje = f"enlaza a {destino}, fuera de la skill: al instalarla no va a estar"
                else:
                    continue
                yield Hallazgo(relativa.as_posix(), numero, mensaje)


# --- comandos -------------------------------------------------------------------------------

_CITADO = re.compile(r"(?:^|[\s/\\(])mlsas(?:\.exe)?[ ]+(\S.*)")


def citas(texto: str) -> Iterator[tuple[int, str]]:
    """Lo que sigue a ``mlsas`` en el código citado: entre acentos graves o en un bloque."""
    cerca = ""
    for numero, renglon in enumerate(texto.splitlines(), 1):
        if marca := re.match(r"\s*(`{3,}|~{3,})", renglon):
            if not cerca:
                cerca = marca[1]
            elif marca[1].startswith(cerca):
                cerca = ""
            continue
        for codigo in [renglon] if cerca else re.findall(r"`([^`]+)`", renglon):
            if hallado := _CITADO.search(codigo):
                # Después de dos espacios o de # viene una explicación, no el comando.
                yield numero, re.split(r"\s{2,}|\s#|\s[|>&]|[;)]", hallado[1])[0].strip()


def _hijos(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for accion in parser._actions:
        if isinstance(accion, argparse._SubParsersAction):
            return accion.choices
    return {}


def revisar_comando(parser: argparse.ArgumentParser, orden: str) -> str | None:
    """Qué tiene de malo ``mlsas <orden>``, o ``None``.

    No exige los argumentos obligatorios: los textos nombran comandos sin escribirlos completos.
    """
    dicho = "mlsas"
    opcion: argparse.Action | None = None
    for pieza in re.findall(r'"[^"]*"|\S+', orden):
        pieza = pieza.rstrip(",.:")
        if pieza.startswith("--"):
            nombre, igual, valor = pieza.partition("=")
            opcion = parser._option_string_actions.get(nombre)
            if opcion is None:
                return f"'{dicho}' no tiene la opción {nombre}"
            if not igual:
                continue
            pieza = valor
        elif hijos := _hijos(parser):
            if not re.fullmatch(r"[a-z][a-z-]*(\|[a-z-]+)*", pieza):
                return None  # un hueco por llenar: <accion>, ...
            if faltan := [x for x in pieza.split("|") if x not in hijos]:
                return f"no existe el comando '{dicho} {faltan[0]}'"
            parser, dicho, opcion = hijos[pieza.split("|")[0]], f"{dicho} {pieza}", None
            continue
        validos = opcion.choices if opcion is not None and opcion.nargs != 0 else None
        if validos and re.fullmatch(r"[a-z_]+", pieza) and pieza not in validos:
            return f"'{dicho}' no acepta {opcion.option_strings[-1]} {pieza}"  # type: ignore
        if opcion is not None and opcion.nargs not in ("+", "*"):
            opcion = None
    return None


def revisar_comandos(raiz: Path) -> Iterator[Hallazgo]:
    from mlsas import cli

    parser = cli.construir()
    for ruta in documentos(raiz):
        texto = _leer(ruta)
        if generar.MARCA in texto:  # se corrige en agentes/, que también se revisa
            continue
        for numero, orden in citas(texto):
            if problema := revisar_comando(parser, orden):
                yield Hallazgo(ruta.relative_to(raiz).as_posix(), numero, problema)


# --- lo demás -------------------------------------------------------------------------------


def revisar_generados(raiz: Path) -> Iterator[Hallazgo]:
    try:
        esperados = generar.salidas(raiz)
    except generar.ErrorFuente as error:
        yield Hallazgo("agentes", 0, str(error))
        return
    for ruta in generar.desactualizados(raiz, esperados):
        yield Hallazgo(ruta.as_posix(), 0, "está viejo; corre: python herramientas/generar.py")
    for ruta in generar.sobrantes(raiz, esperados):
        yield Hallazgo(ruta.as_posix(), 0, "ya no sale de agentes/; bórralo")


def revisar_versiones(raiz: Path) -> Iterator[Hallazgo]:
    """La versión y el nombre del plugin se repiten en varios archivos."""
    version = tomllib.loads(_leer(raiz / "pyproject.toml"))["project"]["version"]
    paquete = re.search(r'__version__ = "(.+?)"', _leer(raiz / "src/mlsas/__init__.py"))
    manifiesto = generar.PLUGIN / ".claude-plugin/plugin.json"
    plugin = json.loads(_leer(raiz / manifiesto))
    dichas = {
        "src/mlsas/__init__.py": paquete[1] if paquete else None,
        manifiesto.as_posix(): plugin.get("version"),
    }
    # Codex tiene su propia forma de catálogo, sin versión. Los tres programas leen la primera.
    for tienda in (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
        datos = json.loads(_leer(raiz / tienda))
        (entrada,) = datos["plugins"]
        dichas[tienda] = entrada.get("version", version)
        origen = entrada["source"]
        origen = origen["path"] if isinstance(origen, dict) else origen
        if (raiz / origen).resolve() != (raiz / generar.PLUGIN).resolve():
            yield Hallazgo(tienda, 0, f"apunta a {origen} y el plugin está en {generar.PLUGIN}")
        if not datos["name"] == entrada["name"] == plugin["name"]:
            yield Hallazgo(tienda, 0, f"el catálogo y el plugin se llaman '{plugin['name']}'")
    for archivo, dicha in dichas.items():
        if dicha != version:
            yield Hallazgo(archivo, 0, f"dice versión {dicha} y pyproject.toml dice {version}")


def revisar_fichas(raiz: Path) -> Iterator[Hallazgo]:
    """Las fichas describen tablas internas: sólo van las inventadas."""
    for ruta in documentos(raiz):
        relativa = ruta.relative_to(raiz)
        encabezado = re.match(r"\ufeff?---\n(.*?)\n---", _leer(ruta), re.S)
        if relativa.parts[0] in ("plantillas", "docs", "tests") or not encabezado:
            continue
        if re.search(r"^type:\s*[\"']?Tabla SAS", encabezado[1], re.M):
            yield Hallazgo(relativa.as_posix(), 0, "es la ficha de una tabla: no va en el kit")


REVISIONES = (
    revisar_skills,
    revisar_enlaces,
    revisar_comandos,
    revisar_generados,
    revisar_versiones,
    revisar_fichas,
)


def revisar(raiz: Path = RAIZ) -> list[Hallazgo]:
    return sorted(h for revision in REVISIONES for h in revision(raiz))


def main(argumentos: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--raiz", type=Path, default=RAIZ, help="carpeta del repositorio")
    hallazgos = revisar(parser.parse_args(argumentos).raiz.resolve())
    print(*hallazgos, sep="\n", end="\n" if hallazgos else "")
    print(f"{len(hallazgos)} por corregir." if hallazgos else "Todo cuadra.")
    return 1 if hallazgos else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
