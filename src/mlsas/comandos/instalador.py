"""``mlsas instalar``: pone las skills y los subagentes al alcance de cada agente."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ..errores import SALIDA_ATENCION, ErrorConfiguracion
from .comun import emitir, nuevo

_DETALLE = """\
Copia al proyecto las skills, los subagentes y las reglas del kit, donde las busca cada programa:
Claude Code, Codex y GitHub Copilot. Se puede repetir para actualizar. Lo que tú cambiaste no se
toca: avisa y sigue.

  mlsas instalar                          en este proyecto, para los tres
  mlsas instalar --para codex             sólo para Codex
  mlsas instalar --usuario                en tu carpeta personal, para todos tus proyectos
  mlsas instalar --gancho                 además, frena acciones peligrosas del agente
  mlsas instalar --quitar                 quita todo lo que puso

Código de salida 3: terminó, pero hay archivos que debes revisar.
"""


def agregar(sub: Any) -> None:
    c = nuevo(
        sub,
        "instalar",
        _instalar,
        "Instala las skills en Claude Code, Codex y GitHub Copilot",
        _DETALLE,
        proyecto=False,
    )
    c.add_argument(
        "--para",
        nargs="+",
        choices=["claude", "codex", "copilot", "todos"],
        metavar="PROGRAMA",
        help="claude, codex, copilot o todos (por defecto, los que ya estaban o los tres)",
    )
    donde = c.add_mutually_exclusive_group()
    donde.add_argument("--en", metavar="CARPETA", help="carpeta del proyecto (por defecto, esta)")
    donde.add_argument(
        "--usuario", action="store_true", help="en tu carpeta personal, para todos tus proyectos"
    )
    c.add_argument(
        "--gancho", action="store_true", help="revisa lo que el agente hará y frena lo peligroso"
    )
    c.add_argument(
        "--mcp", action="store_true", help="conecta el servidor de consulta de tablas (mlsas mcp)"
    )
    c.add_argument("--simular", action="store_true", help="dice qué haría, sin escribir nada")
    c.add_argument(
        "--forzar", action="store_true", help="reemplaza también lo que cambiaste (guarda copia)"
    )
    c.add_argument(
        "--quitar", action="store_true", help="quita lo instalado; con --gancho o --mcp, sólo eso"
    )


def _carpeta(args: argparse.Namespace) -> Path:
    from ..config import buscar_raiz

    if args.usuario:
        return Path.home()
    if args.en:
        return Path(args.en).expanduser()
    try:
        return buscar_raiz()
    except ErrorConfiguracion:
        return Path.cwd()


def _instalar(args: argparse.Namespace) -> int:
    from .. import instalador

    funcion = instalador.quitar if args.quitar else instalador.instalar
    r = funcion(
        _carpeta(args),
        args.para,
        usuario=args.usuario,
        gancho=args.gancho,
        mcp=args.mcp,
        simular=args.simular,
        forzar=args.forzar,
    )
    emitir(args, r, instalador.como_texto(r))
    return SALIDA_ATENCION if r.pendientes else 0
