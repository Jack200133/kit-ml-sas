"""Dónde vive el catálogo: en el proyecto, en una carpeta del equipo o en las dos.

Se leen todas las carpetas que existan y, si dos documentan la misma tabla, gana la primera:

1. ``catalogo.carpetas`` de ``proyecto.yaml``
2. la variable ``MLSAS_CATALOGO`` (varias carpetas se separan con ``;`` en Windows, ``:`` en Linux)
3. ``catalogo/`` del proyecto

Se escribe siempre en la primera que exista.
"""

from __future__ import annotations

import os
from pathlib import Path

from .. import recursos
from ..config import Proyecto
from ..errores import ErrorConfiguracion
from .texto import escribir, leer_texto

VARIABLE = "MLSAS_CATALOGO"


def _ruta(texto: str, base: Path) -> Path:
    ruta = Path(os.path.expandvars(texto.strip())).expanduser()
    return ruta if ruta.is_absolute() else base / ruta


def _configuradas(p: Proyecto | None) -> list[Path]:
    base = p.raiz if p else Path.cwd()
    textos = [*(p.catalogo.carpetas if p else []), *os.environ.get(VARIABLE, "").split(os.pathsep)]
    return [_ruta(texto, base) for texto in textos if texto.strip()]


def candidatas(p: Proyecto | None) -> list[Path]:
    """Carpetas donde puede estar el catálogo, existan o no, sin repetir."""
    vistas: dict[Path, Path] = {}
    for ruta in _configuradas(p) + ([p.ruta("catalogo")] if p else []):
        vistas.setdefault(ruta.resolve(), ruta)
    return list(vistas.values())


def de_lectura(p: Proyecto | None) -> list[Path]:
    """Las que existen, de la que manda a la que menos."""
    return [ruta for ruta in candidatas(p) if ruta.is_dir()]


def de_escritura(p: Proyecto | None) -> Path:
    """La única carpeta donde el kit escribe."""
    existentes = de_lectura(p)
    if existentes:
        return existentes[0]
    if p is None:
        raise ErrorConfiguracion(
            "No sé dónde está el catálogo.",
            f"Entra a la carpeta de tu proyecto, o define {VARIABLE} con la carpeta del catálogo.",
        )
    return p.ruta("catalogo")


def no_encontradas(p: Proyecto | None) -> list[Path]:
    """Carpetas configuradas que no están: una unidad de red sin conectar, un repo sin clonar."""
    return [ruta for ruta in _configuradas(p) if not ruta.is_dir()]


def crear(carpeta: Path) -> list[Path]:
    """Prepara un catálogo vacío. Devuelve lo que creó; lo que ya existe no se toca."""
    creados = []
    for modelo in sorted(recursos.carpeta("plantillas/proyecto/catalogo").glob("*.md")):
        destino = carpeta / modelo.name
        if not destino.exists():
            escribir(destino, leer_texto(modelo))
            creados.append(destino)
    (carpeta / "tablas").mkdir(parents=True, exist_ok=True)
    return creados
