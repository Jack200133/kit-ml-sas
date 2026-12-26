"""El kit y sus versiones, listos para viajar con el proyecto.

Donde corre el modelo (una imagen de Docker, Posit Connect, un runner) hay que instalar este mismo
kit y las mismas versiones de los paquetes: un modelo guardado con una versión de scikit-learn no
se abre con otra. Aquí se arma la rueda (``.whl``) con lo que esté instalado, sin internet, y el
archivo de requisitos que la acompaña.
"""

from __future__ import annotations

import base64
import hashlib
import io
import re
import tomllib
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

from . import __version__, campeon, recursos
from .config import Proyecto
from .modelo import leer_ficha

DISTRIBUCION = "kit-ml-sas"
_PAQUETE = Path(__file__).resolve().parent
SOBRAN = {"__pycache__", ".DS_Store", "Thumbs.db"}
# zip no acepta fechas anteriores a 1980. Con una fija, el mismo kit da siempre la misma rueda.
_FECHA = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class _Requisito:
    """Una línea ``nombre>=1.0; condición``, con el extra al que pertenece aparte."""

    nombre: str
    version: str
    condicion: str
    extra: str


# --- la rueda -------------------------------------------------------------------------------


def rueda() -> tuple[str, bytes]:
    """Nombre y contenido de la rueda de este kit, con sus skills y plantillas.

    La versión lleva la huella del contenido (``0.1.0+h1a2b3c4d``): así pip y Posit Connect notan
    que cambió aunque el número sea el mismo.
    """
    archivos = _archivos()
    resumen = hashlib.sha256()
    for nombre, datos in archivos.items():
        resumen.update(f"{nombre}\0{len(datos)}\0".encode() + datos)
    resumen.update("\n".join(_declarados()).encode())
    version = f"{__version__}+h{resumen.hexdigest()[:8]}"
    base = f"kit_ml_sas-{version}"
    ficha = f"{base}.dist-info"
    archivos |= {
        f"{ficha}/METADATA": _metadatos(version),
        f"{ficha}/WHEEL": b"Wheel-Version: 1.0\nGenerator: mlsas\n"
        b"Root-Is-Purelib: true\nTag: py3-none-any\n",
        f"{ficha}/entry_points.txt": b"[console_scripts]\nmlsas = mlsas.cli:principal\n",
    }
    renglones = [f"{n},sha256={_huella(d)},{len(d)}\n" for n, d in archivos.items()]
    archivos[f"{ficha}/RECORD"] = "".join([*renglones, f"{ficha}/RECORD,,\n"]).encode()

    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w", zipfile.ZIP_DEFLATED) as paquete:
        for nombre, datos in archivos.items():
            entrada = zipfile.ZipInfo(nombre, _FECHA)
            entrada.compress_type = zipfile.ZIP_DEFLATED
            entrada.external_attr = 0o644 << 16
            paquete.writestr(entrada, datos)
    return f"{base}-py3-none-any.whl", memoria.getvalue()


def _archivos() -> dict[str, bytes]:
    """Todo lo que lleva la rueda. En el repositorio, las skills y plantillas viven fuera de src."""
    carpetas = {"mlsas": _PAQUETE}
    if not (_PAQUETE / "recursos").is_dir():
        carpetas |= {f"mlsas/recursos/{x}": recursos.carpeta(x) for x in ("plugins", "plantillas")}
    encontrados = {
        f"{destino}/{ruta.relative_to(origen).as_posix()}": ruta.read_bytes()
        for destino, origen in carpetas.items()
        for ruta in origen.rglob("*")
        if ruta.is_file() and not SOBRAN & set(ruta.relative_to(origen).parts)
    }
    return dict(sorted(encontrados.items()))


def _huella(datos: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(datos).digest()).rstrip(b"=").decode()


def _metadatos(version: str) -> bytes:
    declarados = [_leer(x) for x in _declarados()]
    renglones = ["Metadata-Version: 2.1", f"Name: {DISTRIBUCION}", f"Version: {version}"]
    renglones.append("Requires-Python: >=3.11")
    renglones += [f"Provides-Extra: {x}" for x in sorted({r.extra for r in declarados} - {""})]
    renglones += [f"Requires-Dist: {x}" for x in _declarados()]
    return ("\n".join(renglones) + "\n").encode()


# --- los requisitos -------------------------------------------------------------------------


def requisitos(p: Proyecto, archivo_rueda: str, ademas: Iterable[str] = ()) -> str:
    """``requirements.txt`` con el kit y las versiones exactas con que funciona aquí.

    Las del modelo aprobado mandan sobre las instaladas, por si se entrenó en otro equipo.
    """
    ficha = campeon.exigir(p)
    del_modelo = leer_ficha(campeon.carpeta(p, ficha)).get("versiones") or {}
    extras = {"", "sas"}
    if "lightgbm" in (ficha.get("candidato"), *p.modelo.candidatos):
        extras.add("lightgbm")
    lineas = {}
    for r in map(_leer, _declarados()):
        if r.extra in extras:
            exacta = del_modelo.get(r.nombre) or _instalada(r.nombre)
            condicion = f"; {r.condicion}" if r.condicion else ""
            fija = f"=={exacta}" if exacta else r.version
            lineas[_normal(r.nombre)] = f"{r.nombre}{fija}{condicion}"
    for linea in [*_del_proyecto(p), *ademas]:
        nombre = _leer(linea).nombre
        exacta = _instalada(nombre) if re.fullmatch(r"[\w.-]+[^@/;\[]*", linea) else ""
        lineas.setdefault(_normal(nombre), f"{nombre}=={exacta}" if exacta else linea)
    return "\n".join(
        [
            "# Lo escribe 'mlsas desplegar' con las versiones que abren el modelo aprobado.",
            "# No lo cambies: los paquetes se agregan en el requirements.txt del proyecto.",
            "# El kit va como archivo, así que no hace falta publicarlo en ningún lado.",
            f"./{archivo_rueda}",
            *sorted(lineas.values(), key=str.lower),
            "",
        ]
    )


def _del_proyecto(p: Proyecto) -> list[str]:
    """Paquetes que el proyecto agregó por su cuenta, por ejemplo para ``src/variables.py``."""
    archivo = p.ruta("requirements.txt")
    if not archivo.is_file():
        return []
    lineas = [
        re.sub(r"(^|\s)#.*", "", x).strip()
        for x in archivo.read_text(encoding="utf-8-sig").splitlines()
    ]
    # Una ruta como ./carpeta/x.whl no existe donde se va a instalar; las opciones, tampoco sirven.
    return [
        x
        for x in lineas
        if x and x[0].isalnum() and _normal(_leer(x).nombre) not in (DISTRIBUCION, "pytest")
    ]


def _declarados() -> list[str]:
    """Dependencias del kit: del ``pyproject.toml`` si se trabaja sobre él, o de lo instalado."""
    proyecto = _PAQUETE.parent.parent / "pyproject.toml"
    if (_PAQUETE / "recursos").is_dir() or not proyecto.is_file():
        return metadata.requires(DISTRIBUCION) or []
    datos = tomllib.loads(proyecto.read_text(encoding="utf-8"))["project"]
    todos = list(datos["dependencies"])
    for extra, lista in datos["optional-dependencies"].items():
        for texto in lista:
            nombre, _, condicion = (x.strip() for x in texto.partition(";"))
            condicion = f"({condicion}) and " if condicion else ""
            todos.append(f'{nombre}; {condicion}extra == "{extra}"')
    return todos


def _leer(texto: str) -> _Requisito:
    paquete, _, condicion = (x.strip() for x in texto.partition(";"))
    nombre = re.match(r"[\w.-]+", paquete)
    if nombre is None:
        return _Requisito(paquete, "", condicion, "")
    es_extra = r"""extra\s*==\s*["']([\w-]+)["']"""
    extra = re.search(es_extra, condicion)
    resto = re.sub(rf"\s*(and\s+)?{es_extra}(\s+and)?\s*", "", condicion).strip()
    resto = re.sub(r"^\((.*)\)$", r"\1", resto)
    version = re.sub(r"^\[[^]]*\]", "", paquete[nombre.end() :].strip()).strip()
    return _Requisito(nombre[0], version, resto, extra[1] if extra else "")


def _normal(nombre: str) -> str:
    return re.sub(r"[-_.]+", "-", nombre).lower()


def _instalada(nombre: str) -> str:
    try:
        return metadata.version(nombre)
    except metadata.PackageNotFoundError:
        return ""
