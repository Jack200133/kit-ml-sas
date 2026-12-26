"""Entrada de la línea de comandos: ``mlsas <comando>`` o ``python -m mlsas <comando>``."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import os
import signal
import sys
import threading
import traceback
from types import FrameType

from . import __version__, salida
from .errores import SALIDA_ERROR, ErrorMLSAS

# El orden es el de la ayuda: sigue los pasos del proceso.
GRUPOS = (
    "demo",
    "nuevo",
    "proyecto",
    "diagnostico",
    "sas",
    "catalogo",
    "datos",
    "modelo",
    "operacion",
    "despliegue",
    "instalador",
    "gancho",
    "mcp",
)

DESCRIPCION = """\
Un modelo de machine learning con datos de SAS, de punta a punta.

Empieza con:  mlsas demo demanda prueba      (sin SAS, con datos inventados)
              mlsas nuevo mi-proyecto        (proyecto propio)
              mlsas estado                   (en qué paso vas y qué sigue)

Códigos de salida: 0 bien, 1 error, 2 hay que corregir algo, 3 atención, 4 todavía no.
"""


def construir() -> argparse.ArgumentParser:
    """Arma el analizador con los comandos de cada grupo."""
    parser = argparse.ArgumentParser(
        prog="mlsas", description=DESCRIPCION, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", action="version", version=f"mlsas {__version__}")
    sub = parser.add_subparsers(metavar="comando", title="comandos")
    for grupo in GRUPOS:
        nombre = f"{__package__}.comandos.{grupo}"
        if importlib.util.find_spec(nombre) is not None:
            importlib.import_module(nombre).agregar(sub)
    return parser


def _terminar(numero: int, _: FrameType | None) -> None:
    raise SystemExit(128 + numero)


def principal(argumentos: list[str] | None = None) -> int:
    """Ejecuta un comando y devuelve el código de salida."""
    salida.preparar_consola()
    if threading.current_thread() is threading.main_thread():
        # Docker y systemd detienen con SIGTERM: así se cierran la sesión de SAS y el candado.
        signal.signal(signal.SIGTERM, _terminar)
    parser = construir()
    args = parser.parse_args(argumentos)
    funcion = getattr(args, "funcion", None)
    if funcion is None:
        parser.print_help()
        return 0
    try:
        return int(funcion(args) or 0)
    except ErrorMLSAS as error:
        if getattr(args, "json", False):
            print(
                salida.volcar_json(
                    {
                        "error": error.mensaje,
                        "que_hacer": error.que_hacer,
                        "codigo": error.codigo_salida,
                    }
                )
            )
        print(f"ERROR: {error}", file=sys.stderr)
        return error.codigo_salida
    except KeyboardInterrupt:
        print("Interrumpido.", file=sys.stderr)
        return SALIDA_ERROR
    except BrokenPipeError:  # la salida se cortó con «| head»
        sys.stderr.close()
        return SALIDA_ERROR
    except Exception as error:
        if os.environ.get("MLSAS_DEPURAR"):
            traceback.print_exc()
        else:
            print(
                f"ERROR inesperado: {type(error).__name__}: {error}\n"
                "Qué hacer: repite el comando con la variable MLSAS_DEPURAR=1 para ver el detalle.",
                file=sys.stderr,
            )
        return SALIDA_ERROR
