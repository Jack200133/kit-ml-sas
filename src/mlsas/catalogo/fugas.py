"""Busca en una carpeta lo que no debería hacerse público: fichas, diccionarios y sus nombres.

Primero busca archivos del catálogo por su forma. Después, los nombres de tablas y columnas de tu
catálogo dentro de los demás archivos. El resultado dice archivo y línea, pero no repite el nombre
encontrado: la bitácora de un repositorio público también se lee.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from ..config import Proyecto
from ..errores import ErrorConfiguracion, ErrorMLSAS
from . import automatico, documentos
from .almacen import Catalogo
from .codigos import CAMPOS as DE_CODIGOS
from .ficha import TIPO
from .importar import CAMPOS as DE_DICCIONARIO
from .nombres import generalizar, separar
from .texto import contar, leer_texto

MAXIMO_MB = 5  # un archivo de texto más grande son datos
MINIMO_NOMBRE = 8  # letras: uno más corto aparece en cualquier programa
MAXIMO_LINEAS = 5
MAXIMO_ARCHIVOS = 40  # los que se listan en pantalla; con --json salen todos
_PALABRA = re.compile(r"(?:[A-Z_][A-Z0-9_]*\.)?[A-Z_][A-Z0-9_]*(?:\{\w+\}|&\w+)?")
_ENCABEZADO = re.compile(r"\A\s*---\n(.*?)\n---", re.S)
_MARCA = re.compile(
    rf"^\s*(?:privado:\s*[\"']?true|type:\s*[\"']?{TIPO}\b(?!.*^\s*privado:\s*[\"']?false))",
    re.M | re.S,
)
_COMIENZOS = tuple(
    ",".join(campos)
    for campos in (
        automatico.TABLAS,
        automatico.LIBRERIAS,
        *automatico.CAMPOS.values(),
        DE_CODIGOS,
        DE_DICCIONARIO[:-1],  # «notas» va al final: los importados antes no la traen
    )
) + (automatico.CAMBIOS, "<!-- privado: true")
_DELICADOS = {
    ".sas7bdat": "tabla de SAS",
    ".sas7bcat": "catálogo de SAS",
    ".egp": "proyecto de Enterprise Guide: trae programas y a veces datos",
    ".env": "archivo de claves",
    ".authinfo": "archivo de claves",
    "_authinfo": "archivo de claves",
    "sascfg_personal.py": "configuración de la conexión",
}
_IGNORADAS = {".git", ".venv", "node_modules", "__pycache__"}


def buscar(p: Proyecto | None, carpeta: Path | str) -> dict[str, Any]:
    """Archivos de ``carpeta`` que parecen privados y las líneas que nombran tus tablas."""
    raiz = Path(carpeta).expanduser().resolve()
    if not raiz.is_dir():
        raise ErrorConfiguracion(f"No existe la carpeta {raiz}.", "Revisa la ruta.")
    nombres = _nombres(Catalogo.abrir(p))
    rutas, con_git = _archivos(raiz)
    hallados: list[dict[str, Any]] = []
    sin_leer: list[str] = []
    for ruta in rutas:
        corta = ruta.relative_to(raiz).as_posix()
        motivo = _por_nombre(ruta)
        lineas: list[int] = []
        if not motivo:
            texto = _texto(ruta)
            if texto is None:
                sin_leer.append(corta)
                continue
            motivo = _por_forma(ruta, texto)
            lineas = [] if motivo else _menciones(texto, nombres)
        if motivo or lineas:
            hallados.append(
                {
                    "archivo": corta,
                    "motivo": motivo or "nombra tablas o columnas de tu catálogo",
                    "lineas": lineas,
                }
            )
    return {
        "carpeta": raiz.as_posix(),
        "archivos": len(rutas),
        "segun_git": con_git,
        "nombres_buscados": len(nombres),
        "hallados": hallados,
        "sin_leer": sin_leer,
    }


def _archivos(raiz: Path) -> tuple[list[Path], bool]:
    """Lo que git publicaría: lo guardado y lo nuevo que no está en ``.gitignore``."""
    try:
        lista = subprocess.run(
            ["git", "-C", str(raiz), "ls-files", "-z", "-co", "--exclude-standard"],
            capture_output=True,
            timeout=60,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        todos = (x for x in raiz.rglob("*") if x.is_file())
        rutas = [x for x in todos if not _IGNORADAS & set(x.relative_to(raiz).parts)]
        return sorted(rutas), False
    nombres = {x for x in lista.decode("utf-8", "surrogateescape").split("\0") if x}
    return [raiz / x for x in sorted(nombres) if (raiz / x).is_file()], True


def _nombres(catalogo: Catalogo) -> set[str]:
    """Nombres que sólo pueden venir de tus tablas; ``FECHA`` o ``CLIENTES`` los usa cualquiera."""
    salida: set[str] = set()
    for tabla in catalogo.tablas:
        salida.add(generalizar(tabla))
        sueltos = {separar(tabla)[1], *(c.nombre for c in catalogo.columnas(tabla))}
        salida |= {
            generalizar(x)
            for x in sueltos
            if len(x) >= MINIMO_NOMBRE and re.search(r"[A-Z0-9]_[A-Z0-9]|\d", x)
        }
    return salida


def _por_nombre(ruta: Path) -> str:
    nombre = ruta.name.lower()
    if nombre.endswith(".mapeo.yaml"):
        return "mapeo de un diccionario importado"
    return _DELICADOS.get(nombre) or _DELICADOS.get(ruta.suffix.lower(), "")


def _texto(ruta: Path) -> str | None:
    """El contenido, o ``None`` si no se puede leer por dentro (imagen, PDF, archivo enorme)."""
    try:
        if ruta.suffix.lower() in (".xlsx", ".xlsm", ".docx"):
            documento = documentos.abrir(ruta)
            filas = (" ".join(fila) for hoja in documento.hojas.values() for fila in hoja)
            return "\n".join([documento.texto, *filas])
        if ruta.stat().st_size > MAXIMO_MB * 1_000_000:
            return None
        texto = leer_texto(ruta)
    except (ErrorMLSAS, OSError, UnicodeError):
        return None
    return None if "\0" in texto else texto


def _por_forma(ruta: Path, texto: str) -> str:
    encabezado = _ENCABEZADO.match(texto) if ruta.suffix.lower() == ".md" else None
    if encabezado and _MARCA.search(encabezado[1]):
        return "ficha o índice de un catálogo privado"
    if texto.lstrip().startswith(_COMIENZOS):
        return "archivo automático o importado de un catálogo"
    return ""


def _menciones(texto: str, nombres: set[str]) -> list[int]:
    lineas = []
    for n, linea in enumerate(texto.splitlines(), 1):
        for palabra in _PALABRA.findall(linea.upper()):
            partes = {palabra, *palabra.split(".")}
            if any(generalizar(parte) in nombres for parte in partes):
                lineas.append(n)
                break
    return lineas


def como_texto(d: dict[str, Any]) -> str:
    lineas = []
    for hallado in d["hallados"]:
        numeros = hallado["lineas"]
        donde = ""
        if numeros:
            resto = len(numeros) - MAXIMO_LINEAS
            vistos = ", ".join(map(str, numeros[:MAXIMO_LINEAS]))
            donde = f" ({'línea' if len(numeros) == 1 else 'líneas'} {vistos}"
            donde += f" y {resto} más)" if resto > 0 else ")"
        lineas.append(f"  {hallado['archivo']}: {hallado['motivo']}{donde}")
    revisados = contar(d["archivos"], "archivo revisado", "archivos revisados")
    if lineas:
        bloques = [f"NO LO PUBLIQUES TODAVÍA: {contar(len(lineas), 'archivo')} por mirar"]
        bloques[0] += f" ({revisados})\n" + "\n".join(lineas[:MAXIMO_ARCHIVOS])
        if len(lineas) > MAXIMO_ARCHIVOS:
            bloques[0] += f"\n  ... y {len(lineas) - MAXIMO_ARCHIVOS} más"
    else:
        bloques = [f"Nada privado a la vista ({revisados})."]
    if not d["nombres_buscados"]:
        bloques.append(
            "No encontré tu catálogo, así que no busqué nombres de tablas ni de columnas. Corre "
            "este comando desde tu proyecto, o define MLSAS_CATALOGO."
        )
    if d["sin_leer"]:
        bloques.append(
            f"Míralos tú, no se pueden leer por dentro: {', '.join(d['sin_leer'][:15])}"
            + (f" y {len(d['sin_leer']) - 15} más" if len(d["sin_leer"]) > 15 else "")
        )
    if d["segun_git"]:
        bloques.append(
            "Sólo se miró cómo están los archivos hoy. Lo que se borró sigue en la historia de "
            "git: si alguna vez guardaste algo privado, publica una copia nueva sin historia."
        )
    return "\n\n".join(bloques)
