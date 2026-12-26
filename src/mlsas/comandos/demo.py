"""``mlsas demo``: un proyecto de práctica con datos inventados."""

from __future__ import annotations

import argparse
from typing import Any

from .comun import anotar, emitir, nuevo


def agregar(sub: Any) -> None:
    c = nuevo(
        sub,
        "demo",
        _demo,
        "Crea un proyecto de práctica con datos inventados, sin SAS",
        "Crea un proyecto completo y listo para correr, con un SAS simulado.\n"
        "  demanda       pronostica las ventas semanales de un distribuidor\n"
        "  cancelacion   estima qué clientes van a cancelar un servicio",
        proyecto=False,
    )
    c.add_argument("caso", help="demanda o cancelacion")
    c.add_argument("carpeta", nargs="?", help="dónde crearlo (por defecto, demo-CASO)")
    c.add_argument(
        "--hasta",
        metavar="AAAA-MM-DD",
        help="inventa datos como si hoy fuera esa fecha (por defecto, hoy)",
    )
    c.add_argument(
        "--solo-datos",
        action="store_true",
        help="agrega los períodos nuevos a un demo que ya existe, sin tocar sus archivos",
    )


def _demo(args: argparse.Namespace) -> int:
    from .. import demo

    hasta = _fecha(args.hasta) if args.hasta else None
    carpeta = args.carpeta or f"demo-{args.caso}"
    r = demo.crear(args.caso, carpeta, hasta, args.solo_datos, anotar(args))
    corte = f" --corte {r['datos_hasta']}" if hasta else ""
    pasos = [
        f'cd "{r["carpeta"]}"',
        f"mlsas extraer{corte}",
        "mlsas datos validar",
        "mlsas entrenar",
        'mlsas promover VERSION --aprobado-por "Tu Nombre"',
        f"mlsas correr{corte}",
    ]
    verbo = "actualizado" if args.solo_datos else "listo"
    texto = [f"Demo {verbo}, con datos hasta {r['datos_hasta']}. Son inventados: no es SAS."]
    texto += [f"AVISO: {x}" for x in r["avisos"]]
    if args.solo_datos:
        texto.append(f"Sigue con:  mlsas correr{corte}")
    else:
        texto += ["", "Pruébalo con estos comandos, en orden:", *(f"  {x}" for x in pasos)]
    emitir(args, r, "\n".join(texto))
    return 0


def _fecha(texto: str) -> Any:
    from datetime import date

    from ..errores import ErrorConfiguracion

    try:
        return date.fromisoformat(texto)
    except ValueError:
        raise ErrorConfiguracion(
            f"'{texto}' no es una fecha.", "Escríbela así: --hasta 2026-01-31"
        ) from None
