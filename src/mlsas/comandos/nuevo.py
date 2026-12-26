"""``mlsas nuevo``."""

from __future__ import annotations

import argparse
from typing import Any

from ..errores import SALIDA_ATENCION
from .comun import emitir, nuevo

DETALLE = """\
Crea la carpeta de un proyecto, o completa la que ya tienes sin tocar tus archivos.

  mlsas nuevo mi-proyecto --tipo pronostico
  mlsas nuevo . --tipo clasificacion          (en la carpeta actual)

Tipos:
  pronostico      cuánto habrá en los próximos períodos, si ya hay historia: ventas por semana
  regresion       cuánto vale algo que no tiene su propia historia: lo que venderá una tienda nueva
  clasificacion   qué tan probable es que algo ocurra: que un cliente cancele

Termina con código 3 si algo necesita que lo mires, como un .gitignore que no protege las claves.
"""


def agregar(sub: Any) -> None:
    c = nuevo(
        sub, "nuevo", _nuevo, "Crea la carpeta de un proyecto propio", DETALLE, proyecto=False
    )
    c.add_argument("carpeta", help="carpeta del proyecto; un punto es la actual")
    c.add_argument("--tipo", metavar="TIPO", help="pronostico, regresion o clasificacion")
    c.add_argument("--nombre", help="nombre del caso (por defecto, el de la carpeta)")
    c.add_argument(
        "--frecuencia",
        help="diaria, semanal o mensual (por defecto: semanal en pronóstico y mensual en lo demás)",
    )
    c.add_argument(
        "--arneses",
        nargs="+",
        metavar="PROGRAMA",
        help="para quién se copian las skills: claude, codex, copilot (por defecto, los tres) "
        "o ninguno",
    )
    c.add_argument("--sin-git", action="store_true", help="no inicia un repositorio de git")
    c.add_argument("--simular", action="store_true", help="sólo dice qué haría")


def _nuevo(args: argparse.Namespace) -> int:
    from .. import proyecto_nuevo

    r = proyecto_nuevo.crear(
        args.carpeta,
        args.tipo,
        nombre=args.nombre,
        frecuencia=args.frecuencia,
        arneses=args.arneses,
        git=not args.sin_git,
        simular=args.simular,
    )
    emitir(args, r, proyecto_nuevo.como_texto(r))
    return SALIDA_ATENCION if r.pendientes else 0
