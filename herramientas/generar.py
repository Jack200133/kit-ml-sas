"""Genera los subagentes de cada programa a partir de ``agentes/*.md``, su única fuente.

    python herramientas/generar.py           escribe lo que cambió
    python herramientas/generar.py --check   no escribe; termina en 1 si algo quedó viejo

Cada archivo de ``agentes/`` lleva un encabezado y las instrucciones:

    ---
    name: ml-revisor
    description: "Qué hace y cuándo usarlo."
    acceso: lectura                  (lectura, ejecucion o escritura)
    skills: [ml-revisar-registrar]   (las skills que lo usan)
    ---

Claude Code y GitHub Copilot leen el mismo ``.md``; Codex necesita un ``.toml``. Además se deja
una copia de las instrucciones dentro de cada skill, porque hay formas de instalar que sólo traen
las skills y programas que no tienen subagentes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PLUGIN = Path("plugins/kit-ml-sas")
MARCA = "Generado por herramientas/generar.py"
CAMPOS = {"name", "description", "acceso", "skills"}

# Nombres de Claude Code; Copilot los traduce a los suyos. Codex no deja limitar herramientas por
# subagente: ahí el límite va escrito en las instrucciones.
HERRAMIENTAS = {
    "lectura": "Read, Grep, Glob",
    "ejecucion": "Read, Grep, Glob, Bash, PowerShell",
    "escritura": "Read, Grep, Glob, Bash, PowerShell, Edit, Write, Skill",
}
LIMITES = {
    "lectura": "Sólo lees: no cambies archivos ni ejecutes nada que los cambie.",
    "ejecucion": "Puedes ejecutar comandos, pero no edites los archivos del proyecto.",
    "escritura": "",
}


class ErrorFuente(Exception):
    """Un archivo de ``agentes/`` no se puede usar."""


@dataclass
class Agente:
    archivo: str
    nombre: str
    descripcion: str
    acceso: str
    skills: list[str]
    cuerpo: str


def leer_encabezado(texto: str) -> tuple[dict[str, object], str]:
    """Separa el encabezado del cuerpo. Entiende ``clave: valor`` y listas, no todo YAML."""
    partes = re.match(r"---\n(.*?)\n---\n+(.*)\Z", texto, re.S)
    if not partes:
        raise ErrorFuente("falta el encabezado entre líneas ---")
    datos: dict[str, object] = {}
    clave = ""
    for linea in partes[1].splitlines():
        if not linea.strip() or linea.lstrip().startswith("#"):
            continue
        elemento = re.match(r"\s+-\s+(.+)", linea)
        if elemento and isinstance(datos.get(clave), list):
            datos[clave].append(elemento[1].strip().strip("\"'"))  # type: ignore[attr-defined]
            continue
        clave, dos_puntos, valor = (x.strip() for x in linea.partition(":"))
        if not dos_puntos:
            raise ErrorFuente(f"no entiendo esta línea del encabezado: {linea.strip()}")
        if valor.startswith('"'):
            try:
                datos[clave] = json.loads(valor)
            except ValueError as error:
                raise ErrorFuente(f"las comillas de '{clave}' no cierran bien") from error
        elif valor.startswith("[") or not valor:
            datos[clave] = [
                x.strip().strip("\"'") for x in valor.strip("[]").split(",") if x.strip()
            ]
        else:
            datos[clave] = valor
    return datos, partes[2].rstrip() + "\n"


def leer(ruta: Path) -> Agente:
    """Lee un subagente y comprueba que esté completo."""
    datos, cuerpo = leer_encabezado(ruta.read_text(encoding="utf-8-sig"))
    if "skill" in datos:
        datos.setdefault("skills", [datos.pop("skill")])
    sobran, faltan = set(datos) - CAMPOS, CAMPOS - {"skills"} - set(datos)
    if sobran or faltan:
        detalle = [f"sobra '{x}'" for x in sorted(sobran)] + [
            f"falta '{x}'" for x in sorted(faltan)
        ]
        raise ErrorFuente(", ".join(detalle))
    if datos["name"] != ruta.stem:
        raise ErrorFuente(f"name dice '{datos['name']}' y el archivo se llama '{ruta.stem}'")
    if datos["acceso"] not in HERRAMIENTAS:
        raise ErrorFuente(f"acceso debe ser uno de: {', '.join(HERRAMIENTAS)}")
    skills = datos.get("skills") or []
    if not isinstance(skills, list):
        raise ErrorFuente("skills es una lista: [ml-entrenar, ml-reentrenar]")
    if not cuerpo.strip():
        raise ErrorFuente("no tiene instrucciones debajo del encabezado")
    return Agente(
        ruta.name, ruta.stem, str(datos["description"]), str(datos["acceso"]), skills, cuerpo
    )


def entre_comillas(texto: str) -> str:
    """Una cadena de JSON vale igual en YAML y en TOML."""
    return json.dumps(texto, ensure_ascii=False)


def _toml_largo(texto: str) -> str:
    seguro = texto.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    return f'"""\n{seguro}"""'


def salidas(raiz: Path = RAIZ) -> dict[Path, str]:
    """Todos los archivos generados, como ``{ruta relativa: texto}``."""
    archivos: dict[Path, str] = {}
    for ruta in sorted((raiz / "agentes").glob("*.md")):
        try:
            a = leer(ruta)
            for skill in a.skills:
                if not (raiz / PLUGIN / "skills" / skill).is_dir():
                    raise ErrorFuente(f"no existe la skill '{skill}'")
        except (ErrorFuente, UnicodeDecodeError) as error:
            raise ErrorFuente(f"agentes/{ruta.name}: {error}") from error
        aviso = f"{MARCA} desde agentes/{a.archivo}. No lo edites a mano."
        limite = f"{LIMITES[a.acceso]}\n\n" if LIMITES[a.acceso] else ""
        archivos[PLUGIN / "agents" / f"{a.nombre}.md"] = (
            f"---\n# {aviso}\nname: {a.nombre}\ndescription: {entre_comillas(a.descripcion)}\n"
            f"tools: {HERRAMIENTAS[a.acceso]}\ninclude-custom-instructions: true\n---\n\n{a.cuerpo}"
        )
        archivos[PLUGIN / "codex" / "agents" / f"{a.nombre}.toml"] = (
            f"# {aviso}\nname = {entre_comillas(a.nombre)}\n"
            f"description = {entre_comillas(a.descripcion)}\n"
            f"developer_instructions = {_toml_largo(limite + a.cuerpo)}\n"
        )
        for skill in a.skills:
            archivos[PLUGIN / "skills" / skill / "references" / f"agente-{a.nombre}.md"] = (
                f"<!-- {aviso} -->\n\n# {a.nombre}\n\n"
                "Instrucciones del subagente, para cuando tu programa no tiene subagentes.\n\n"
                f"{limite}{a.cuerpo}"
            )
    return archivos


def sobrantes(raiz: Path, esperados: dict[Path, str]) -> list[Path]:
    """Archivos donde van los generados que ya no salen de ninguna fuente."""
    hallados = [
        *(raiz / PLUGIN / "agents").glob("*.md"),
        *(raiz / PLUGIN / "codex" / "agents").glob("*.toml"),
        *(raiz / PLUGIN / "skills").glob("*/references/agente-*.md"),
    ]
    return sorted(r for r in (x.relative_to(raiz) for x in hallados) if r not in esperados)


def desactualizados(raiz: Path, esperados: dict[Path, str]) -> list[Path]:
    """Archivos generados que faltan o cambiaron. No cuenta el fin de línea de Windows."""

    def actual(ruta: Path) -> bytes | None:
        completa = raiz / ruta
        return completa.read_bytes().replace(b"\r\n", b"\n") if completa.is_file() else None

    return [r for r, texto in esperados.items() if actual(r) != texto.encode("utf-8")]


def main(argumentos: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--check", action="store_true", help="no escribe; falla si algo quedó viejo"
    )
    parser.add_argument("--raiz", type=Path, default=RAIZ, help="carpeta del repositorio")
    args = parser.parse_args(argumentos)
    raiz = args.raiz.resolve()
    try:
        esperados = salidas(raiz)
    except ErrorFuente as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    viejos, sobran = desactualizados(raiz, esperados), sobrantes(raiz, esperados)
    ajenos = [r for r in sobran if MARCA not in (raiz / r).read_text("utf-8", errors="replace")]
    if ajenos:
        print(
            "ERROR: estos archivos no salieron de agentes/. Muévelos o bórralos:", file=sys.stderr
        )
        print(*(f"  {r.as_posix()}" for r in ajenos), sep="\n", file=sys.stderr)
        return 1
    if args.check:
        if viejos or sobran:
            print(
                "ERROR: hay subagentes viejos. Corre: python herramientas/generar.py",
                file=sys.stderr,
            )
            print(*(f"  {r.as_posix()}" for r in [*viejos, *sobran]), sep="\n", file=sys.stderr)
        return 1 if viejos or sobran else 0
    for ruta in viejos:
        (raiz / ruta).parent.mkdir(parents=True, exist_ok=True)
        (raiz / ruta).write_bytes(esperados[ruta].encode("utf-8"))
        print(f"escrito  {ruta.as_posix()}")
    for ruta in sobran:
        (raiz / ruta).unlink()
        print(f"borrado  {ruta.as_posix()}")
    print(f"{len(esperados)} archivos al día.")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
