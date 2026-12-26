"""Entrada de la línea de comandos: ``mlsas <comando>`` o ``python -m mlsas <comando>``."""

from __future__ import annotations

import argparse
import contextlib
import difflib
import importlib
import importlib.util
import os
import signal
import sys
import threading
import traceback
from types import FrameType
from typing import Any

from . import __version__, salida
from .errores import (
    SALIDA_CONFIGURACION,
    SALIDA_ERROR,
    SALIDA_TODAVIA_NO,
    ErrorMLSAS,
    explicar,
)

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

Empieza con:  mlsas demo demanda prueba                  (sin SAS, con datos inventados)
              mlsas nuevo mi-proyecto --tipo pronostico  (proyecto propio)
              mlsas estado                               (en qué paso vas y qué sigue)

Códigos de salida: 0 bien, 1 error, 2 hay que corregir algo, 3 atención, 4 todavía no.
"""


# Lo que argparse dice en inglés. Si una versión de Python cambia una frase, sale la original.
_FRASES = {
    "usage: ": "uso: ",
    "options": "opciones",
    "positional arguments": "argumentos",
    "show this help message and exit": "muestra esta ayuda",
    "show program's version number and exit": "muestra la versión",
    "the following arguments are required: %s": "falta %s",
    "unrecognized arguments: %s": "no se reconoce: %s",
    "expected one argument": "falta su valor",
    "expected at least one argument": "falta al menos un valor",
    "not allowed with argument %s": "no se puede usar junto con %s",
    "one of the arguments %s is required": "falta una de estas opciones: %s",
    "invalid %(type)s value: %(value)r": "%(value)r no es un valor válido",
    "argument %(argument_name)s: %(message)s": "%(argument_name)s: %(message)s",
}
argparse._ = lambda frase: _FRASES.get(frase, frase)  # type: ignore[attr-defined]


class _Analizador(argparse.ArgumentParser):
    """Errores de uso con la misma forma que los demás: qué pasó y qué hacer."""

    en_json = False

    def error(self, message: str) -> Any:
        mensaje = message[:1].upper() + message[1:] + ("" if message.endswith("?") else ".")
        ayuda = f"Mira cómo se usa con: {self.prog} --help"
        _decir(mensaje, ayuda, SALIDA_CONFIGURACION, self.en_json)
        raise SystemExit(SALIDA_CONFIGURACION)

    def _check_value(self, action: argparse.Action, value: Any) -> None:
        if action.choices is None or value in action.choices:
            return
        opciones = [str(x) for x in action.choices]
        parecido = difflib.get_close_matches(str(value), opciones, n=1)
        sugerencia = f"¿quisiste escribir '{parecido[0]}'?" if parecido else ""
        raise argparse.ArgumentError(
            None if isinstance(action, argparse._SubParsersAction) else action,
            f"no existe '{value}'; {sugerencia or 'hay: ' + ', '.join(opciones)}",
        )


def _decir(mensaje: str, que_hacer: str, codigo: int, en_json: bool) -> None:
    """Un error, para la persona en stderr y, si se pidió, como el único objeto de stdout."""
    if en_json:
        print(salida.volcar_json({"error": mensaje, "que_hacer": que_hacer, "codigo": codigo}))
    que = "TODAVÍA NO" if codigo == SALIDA_TODAVIA_NO else "ERROR"
    print(f"{que}: {ErrorMLSAS(mensaje, que_hacer)}", file=sys.stderr)


def construir() -> argparse.ArgumentParser:
    """Arma el analizador con los comandos de cada grupo."""
    parser = _Analizador(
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
    pedidos = sys.argv[1:] if argumentos is None else argumentos
    _Analizador.en_json = "--json" in pedidos
    parser = construir()
    args = parser.parse_args(pedidos)
    funcion = getattr(args, "funcion", None)
    if funcion is None:
        parser.print_help()
        return 0
    en_json = getattr(args, "json", False)
    try:
        if not en_json:
            return int(funcion(args) or 0)
        # Un print() en el código de variables del proyecto, o en una librería, rompería el JSON.
        args.salida = sys.stdout
        with contextlib.redirect_stdout(sys.stderr):
            return int(funcion(args) or 0)
    except KeyboardInterrupt:
        _decir("Interrumpido.", "", SALIDA_ERROR, en_json)
        return SALIDA_ERROR
    except BrokenPipeError:  # la salida se cortó con «| head»
        sys.stderr.close()
        return SALIDA_ERROR
    except Exception as error:
        if os.environ.get("MLSAS_DEPURAR"):
            traceback.print_exc()
        conocido = explicar(error)
        _decir(conocido.mensaje, conocido.que_hacer, conocido.codigo_salida, en_json)
        return conocido.codigo_salida
