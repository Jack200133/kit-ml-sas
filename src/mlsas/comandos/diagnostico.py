"""``mlsas diagnostico``."""

from __future__ import annotations

import argparse
from typing import Any

from .comun import emitir, nuevo

_DETALLE = """\
Revisa el equipo y la conexión con SAS, y dice qué hacer con cada problema.
No muestra claves, usuario ni servidor. Crea y borra una tabla pequeña de prueba
en la librería de trabajo.

Códigos de salida: 0 funciona, 2 hay que corregir algo, 4 SAS no responde.
"""


def agregar(sub: Any) -> None:
    parser = nuevo(
        sub, "diagnostico", _diagnostico, "Revisa si se puede trabajar con SAS", _DETALLE
    )
    parser.add_argument(
        "--sin-sesion", action="store_true", help="revisa sólo el equipo y la red, sin entrar a SAS"
    )


def _diagnostico(args: argparse.Namespace) -> int:
    from pathlib import Path

    from .. import config, diagnostico
    from ..errores import ErrorMLSAS

    p, problema = None, None
    try:
        carpeta = config.buscar_raiz(args.proyecto)
    except ErrorMLSAS:  # fuera de un proyecto también sirve
        if args.proyecto:
            raise
        carpeta = Path.cwd()
        try:
            config.cargar_env(carpeta)
        except UnicodeDecodeError:
            pass  # se informa en la revisión de .env
    else:
        try:
            p = config.cargar(carpeta)
        except (ErrorMLSAS, UnicodeDecodeError) as error:
            problema = error
    d = diagnostico.revisar(p, carpeta, args.sin_sesion or problema is not None)
    if isinstance(problema, ErrorMLSAS):
        d.fallo("proyecto.yaml", problema)
    emitir(args, diagnostico.como_dict(d), d.como_texto())
    return d.codigo
