"""El modelo en producción, al que el kit llama *campeón*.

``modelos/campeon.yaml`` dice cuál es, con su huella y con quién lo aprobó. Va en git junto a
los archivos del modelo: así el historial del repo es el historial de lo que estuvo en
producción, y cambiarlo pasa por la misma revisión que cualquier otro cambio.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import salida
from .config import Proyecto
from .errores import ErrorConfiguracion, ErrorModelo
from .modelo import ARCHIVO as MODELO
from .modelo import Modelo, leer_ficha
from .modelo import cargar as _abrir

ARCHIVO = "campeon.yaml"
CARPETA = "campeon"
SIN_COMPARACION = "sin_comparacion"  # recomendación cuando el campeón ya no se puede medir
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
    que_hacer = (
        "Recupéralo con git. Si no usas git, borra ese archivo y vuelve a aprobar un candidato "
        "con mlsas promover."
    )
    try:
        ficha = yaml.safe_load(archivo.read_text(encoding="utf-8-sig"))
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ErrorModelo(
            f"{ARCHIVO} no se puede leer: está dañado o quedó a medias al unir dos ramas.",
            que_hacer,
        ) from error
    if not ficha:
        return None
    if not isinstance(ficha, dict) or not ficha.get("version") or not ficha.get("sha256"):
        raise ErrorModelo(f"{ARCHIVO} no tiene la versión o la huella del modelo.", que_hacer)
    if not isinstance(ficha.get("aprobacion") or {}, dict):
        raise ErrorModelo(f"{ARCHIVO} no dice bien quién aprobó el modelo.", que_hacer)
    # Sin comillas, YAML lee 20260112 como número.
    return ficha | {"version": str(ficha["version"]), "sha256": str(ficha["sha256"])}


def exigir(p: Proyecto) -> dict[str, Any]:
    ficha = leer(p)
    if ficha is None:
        raise ErrorModelo("Todavía no hay un modelo aprobado para producción.", _sin_aprobar(p))
    return ficha


def _sin_aprobar(p: Proyecto) -> str:
    candidatos = sorted(p.ruta("modelos", "candidatos").glob("*/ficha.json"))
    if not candidatos:
        return (
            "Entrena (mlsas entrenar), revisa el reporte y pide la aprobación: "
            "mlsas proponer VERSION"
        )
    version = candidatos[-1].parent.name
    trae = ", que ya trae los totales por venir" if p.es_pronostico else ""
    return (
        f"Enseña a quien aprueba el reporte del candidato{trae}: "
        f"reportes/entrenamiento/{version}/reporte.html. Si está de acuerdo: "
        f"mlsas proponer {version}"
    )


def cargar(p: Proyecto) -> tuple[Modelo, dict[str, Any]]:
    """Abre el campeón, sólo si su huella es la aprobada."""
    ficha = exigir(p)
    donde = carpeta(p, ficha)
    if not (donde / MODELO).is_file():
        raise ErrorModelo(
            f"Falta el archivo del modelo en producción ({donde / MODELO}).",
            "Recupéralo con git. Si se cortó 'mlsas promover' a la mitad, repite ese comando.",
        )
    modelo = _abrir(donde, ficha["sha256"])
    if modelo.version != ficha["version"]:
        raise ErrorModelo(
            f"{ARCHIVO} dice que está en producción {ficha['version']}, pero el archivo es de "
            f"{modelo.version}.",
            "Alguien lo editó a mano. Recupéralo con git, o repite la aprobación.",
        )
    if modelo.receta.tipo != p.tipo:
        raise ErrorModelo(
            f"El modelo en producción es de {modelo.receta.tipo} y el proyecto es de {p.tipo}.",
            "Entrena y aprueba uno nuevo.",
        )
    return modelo, ficha


def exigir_misma_fuente(ficha: dict[str, Any], simulados: bool) -> None:
    """Un modelo de práctica no decide sobre datos de verdad, ni uno de verdad con inventados."""
    if "datos_simulados" not in ficha or bool(ficha["datos_simulados"]) == simulados:
        return
    if simulados:
        raise ErrorConfiguracion(
            f"El modelo {ficha['version']} aprendió de tu SAS, y estos datos son los de práctica.",
            "Revisa SAS_METODO en .env: vale 'simulado'.",
        )
    raise ErrorConfiguracion(
        f"El modelo {ficha['version']} se entrenó con datos inventados: sólo sirve para practicar.",
        "Con tu SAS conectado, extrae y entrena (mlsas extraer, mlsas entrenar), y que una "
        "persona apruebe ese modelo.",
    )


def hay_rival(actual: dict[str, Any] | None, nuevo: dict[str, Any]) -> bool:
    """¿El modelo en uso compite con ``nuevo``? Uno de práctica no, si el nuevo aprendió de SAS."""
    if actual is None:
        return False
    return bool(nuevo.get("datos_simulados")) or not actual.get("datos_simulados")


def carpeta(p: Proyecto, ficha: dict[str, Any] | None = None) -> Path:
    return p.ruta(str((ficha or {}).get("carpeta") or f"modelos/{CARPETA}"))


def escribir(p: Proyecto, ficha: dict[str, Any]) -> None:
    """Reemplaza ``campeon.yaml`` de una sola vez."""
    import yaml

    texto = _CABECERA + yaml.safe_dump(salida.a_json(ficha), allow_unicode=True, sort_keys=False)
    salida.escribir_texto(ruta(p), texto)


def ficha_candidato(p: Proyecto, version: str) -> dict[str, Any]:
    """La ficha de un candidato sin abrir su modelo; vacía si no está en este equipo."""
    return salida.leer_json(p.ruta("modelos", "candidatos", version, "ficha.json")) or {}


def abrir_candidato(p: Proyecto, version: str) -> tuple[Modelo, dict[str, Any], Path]:
    """Abre un candidato guardado por ``mlsas entrenar``."""
    donde = p.ruta("modelos", "candidatos", version)
    if not (donde / "ficha.json").is_file():
        raise ErrorModelo(
            f"No existe el candidato {version}.", "Mira los que hay con: mlsas modelos"
        )
    return abrir_guardado(donde, version)


def abrir_guardado(donde: Path, version: str) -> tuple[Modelo, dict[str, Any], Path]:
    """Abre el modelo de una carpeta y comprueba que sea de verdad el de ``version``."""
    modelo = _abrir(donde)
    if modelo.version != version:
        raise ErrorModelo(
            f"La carpeta {donde} se llama {version}, pero guarda el modelo {modelo.version}.",
            "Alguien la copió o le cambió el nombre. Usa el candidato original: mlsas modelos",
        )
    return modelo, leer_ficha(donde), donde
