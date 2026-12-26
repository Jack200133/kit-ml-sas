"""El modelo en producción, al que el kit llama *campeón*.

``modelos/campeon.yaml`` dice cuál es, con su huella y con quién lo aprobó. Va en git junto a
los archivos del modelo: así el historial del repo es el historial de lo que estuvo en
producción, y cambiarlo pasa por la misma revisión que cualquier otro cambio.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .config import Proyecto
from .errores import ErrorModelo
from .modelo import Modelo, leer_ficha
from .modelo import cargar as _abrir

ARCHIVO = "campeon.yaml"
CARPETA = "campeon"
_CABECERA = (
    "# Modelo en producción. Lo escriben 'mlsas proponer' y 'mlsas promover'; no lo edites.\n"
    "# Cambiarlo necesita la aprobación de una persona.\n"
)


def ruta(p: Proyecto) -> Path:
    return p.ruta("modelos", ARCHIVO)


def leer(p: Proyecto) -> dict[str, Any] | None:
    """Ficha del campeón, o ``None`` si todavía no hay modelo en producción."""
    import yaml

    archivo = ruta(p)
    if not archivo.is_file():
        return None
    ficha = yaml.safe_load(archivo.read_text(encoding="utf-8-sig"))
    if not ficha:
        return None
    if not isinstance(ficha, dict) or not ficha.get("version") or not ficha.get("sha256"):
        raise ErrorModelo(
            f"{ARCHIVO} no tiene la versión o la huella del modelo.",
            "Recupéralo con git, o vuelve a aprobar un candidato: mlsas promover",
        )
    return ficha


def exigir(p: Proyecto) -> dict[str, Any]:
    ficha = leer(p)
    if ficha is None:
        raise ErrorModelo(
            "Todavía no hay un modelo aprobado para producción.",
            "Entrena (mlsas entrenar), revisa el reporte y pide la aprobación: "
            "mlsas proponer VERSION",
        )
    return ficha


def cargar(p: Proyecto) -> tuple[Modelo, dict[str, Any]]:
    """Abre el campeón, sólo si su huella es la aprobada."""
    ficha = exigir(p)
    modelo = _abrir(carpeta(p, ficha), str(ficha["sha256"]))
    if modelo.receta.tipo != p.tipo:
        raise ErrorModelo(
            f"El modelo en producción es de {modelo.receta.tipo} y el proyecto es de {p.tipo}.",
            "Entrena y aprueba uno nuevo.",
        )
    return modelo, ficha


def carpeta(p: Proyecto, ficha: dict[str, Any] | None = None) -> Path:
    return p.ruta(str((ficha or {}).get("carpeta") or f"modelos/{CARPETA}"))


def escribir(p: Proyecto, ficha: dict[str, Any]) -> None:
    """Reemplaza ``campeon.yaml`` de una sola vez."""
    import yaml

    destino = ruta(p)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(".tmp")
    texto = _CABECERA + yaml.safe_dump(ficha, allow_unicode=True, sort_keys=False)
    temporal.write_text(texto, encoding="utf-8", newline="\n")
    os.replace(temporal, destino)


def abrir_candidato(p: Proyecto, version: str) -> tuple[Modelo, dict[str, Any], Path]:
    """Abre un candidato guardado por ``mlsas entrenar``."""
    donde = p.ruta("modelos", "candidatos", version)
    if not (donde / "ficha.json").is_file():
        raise ErrorModelo(
            f"No existe el candidato {version}.", "Mira los que hay con: mlsas modelos"
        )
    return _abrir(donde), leer_ficha(donde), donde
