"""Dónde están las skills, los subagentes y las plantillas que trae el kit.

En el paquete instalado viajan dentro de ``mlsas/recursos``. Al trabajar sobre el repositorio
se leen de sus carpetas originales, para no mantener copias.
"""

from __future__ import annotations

from pathlib import Path

from .errores import ErrorMLSAS

_PAQUETE = Path(__file__).resolve().parent


def raices() -> list[Path]:
    """Carpetas donde buscar, en orden: la del paquete instalado y la del repositorio."""
    repositorio = _PAQUETE.parent.parent
    candidatas = [_PAQUETE / "recursos"]
    if (repositorio / "pyproject.toml").is_file() and (repositorio / "plantillas").is_dir():
        candidatas.append(repositorio)
    return [c for c in candidatas if c.is_dir()]


def carpeta(relativa: str) -> Path:
    """Ruta de un recurso, por ejemplo ``carpeta("plantillas/proyecto")``."""
    for raiz in raices():
        ruta = raiz / relativa
        if ruta.exists():
            return ruta
    raise ErrorMLSAS(
        f"No encuentro '{relativa}' dentro del kit.",
        "La instalación quedó incompleta: vuelve a instalar kit-ml-sas.",
    )
