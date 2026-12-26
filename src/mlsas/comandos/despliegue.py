"""``mlsas desplegar``: los archivos para que la corrida se programe."""

from __future__ import annotations

import argparse
from typing import Any

from .comun import cargar, emitir, nuevo


def agregar(sub: Any) -> None:
    c = nuevo(
        sub,
        "desplegar",
        _desplegar,
        "Prepara la corrida programada: en una PC, Docker, Posit Connect o GitHub Actions",
        "Revisa lo que la haría fallar y escribe los archivos que hacen falta:\n"
        "  pc        tarea de Windows, systemd o launchd; úsalo en el equipo donde va a correr\n"
        "  docker    imagen con Java y el proyecto, para un servidor\n"
        "  posit     carpeta lista para publicar en Posit Connect\n"
        "  actions   flujos de GitHub Actions para un runner dentro de tu red\n"
        "No registra tareas ni publica nada. Se puede repetir: no toca lo que hayas cambiado.",
    )
    c.add_argument("destino", nargs="?", default="", help="pc, docker, posit o actions")
    c.add_argument("--forzar", action="store_true", help="reemplaza también lo que cambiaste")
    c.add_argument("--simular", action="store_true", help="dice qué escribiría, sin escribir")


def _desplegar(args: argparse.Namespace) -> int:
    from .. import despliegue

    p = cargar(args)
    r = despliegue.preparar(p, args.destino, args.forzar, args.simular)
    emitir(args, r, despliegue.como_texto(r))
    return 0
