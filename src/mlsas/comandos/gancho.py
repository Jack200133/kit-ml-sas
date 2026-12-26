"""``mlsas gancho``: revisa lo que un agente está por hacer. Lo llaman los agentes."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from .comun import emitir, nuevo

_DETALLE = """\
Lee por la entrada estándar el evento que Claude Code, Codex o GitHub Copilot mandan antes de usar
una herramienta. Si lo que van a hacer muestra contraseñas, edita a mano el modelo en producción o
los datos de SAS, promueve un modelo o sube directo a la rama principal, lo niega y dice por qué.

No lo ejecutas tú: se instala con  mlsas instalar --gancho
Para ver qué haría con un comando:  mlsas gancho --probar "cat .env"

Es una ayuda contra descuidos, no una barrera de seguridad.
Códigos de salida: 0 deja pasar, 2 lo niega.
"""


def agregar(sub: Any) -> None:
    c = nuevo(
        sub,
        "gancho",
        _gancho,
        "Frena acciones peligrosas del agente (lo llama el agente, no tú)",
        _DETALLE,
        proyecto=False,
    )
    c.add_argument("--probar", metavar="COMANDO", help="dice si dejaría pasar este comando")


def _gancho(args: argparse.Namespace) -> int:
    from .. import gancho

    if args.probar is not None:
        negacion = gancho.revisar_comando(args.probar)
        if negacion is None:
            emitir(args, {"permitido": True}, "Pasa.")
            return 0
        datos = {"permitido": False, "regla": negacion.regla, "motivo": negacion.motivo}
        emitir(args, datos, f"Negado ({negacion.regla}): {negacion.motivo}")
        return gancho.CODIGO_NEGAR
    if sys.stdin is None or sys.stdin.isatty():
        print(_DETALLE, file=sys.stderr)
        return 0
    codigo, respuesta, aviso = gancho.responder(sys.stdin.buffer.read())
    if aviso:
        print(aviso, file=sys.stderr)
    if respuesta:
        print(respuesta)
    return codigo
