"""Lo que comparten todos los comandos."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .. import salida

if TYPE_CHECKING:
    from ..config import Proyecto

Funcion = Callable[[argparse.Namespace], "int | None"]


def nuevo(
    sub: Any,
    nombre: str,
    funcion: Funcion | None,
    ayuda: str,
    detalle: str = "",
    proyecto: bool = True,
) -> argparse.ArgumentParser:
    """Crea un comando con las opciones comunes (``--json`` y ``--proyecto``)."""
    parser = sub.add_parser(
        nombre,
        help=ayuda,
        description=detalle or ayuda,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    if funcion is not None:
        parser.set_defaults(funcion=funcion)
        parser.add_argument(
            "--json", action="store_true", help="imprime el resultado como un objeto JSON"
        )
        if proyecto:
            parser.add_argument(
                "--proyecto",
                metavar="CARPETA",
                help="carpeta del proyecto (por defecto, la actual o la que esté más arriba)",
            )
    return parser


def grupo(sub: Any, nombre: str, ayuda: str) -> Any:
    """Comando con subcomandos (``mlsas catalogo ver ...``). Devuelve su ``subparsers``."""
    parser = nuevo(sub, nombre, None, ayuda)
    hijos = parser.add_subparsers(metavar="accion", required=True)
    return hijos


def cargar(args: argparse.Namespace) -> Proyecto:
    """Lee ``proyecto.yaml`` según ``--proyecto``."""
    from .. import config

    return config.cargar(getattr(args, "proyecto", None))


def emitir(args: argparse.Namespace, datos: Any, texto: str) -> None:
    """Imprime ``texto``, o ``datos`` como JSON si se pidió ``--json``."""
    en_json = getattr(args, "json", False)
    print(salida.volcar_json(datos) if en_json else texto, file=getattr(args, "salida", None))


def anotar(args: argparse.Namespace) -> Callable[[str], None]:
    """Función para avisar el avance. Va a stderr, así no ensucia el JSON de stdout."""

    def escribir(mensaje: str) -> None:
        print(mensaje, file=sys.stderr, flush=True)

    return escribir
