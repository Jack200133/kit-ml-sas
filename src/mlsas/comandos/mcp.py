"""``mlsas mcp``: el servidor de consulta que registran los agentes."""

from __future__ import annotations

import argparse
from typing import Any

from .comun import anotar, emitir, nuevo


def agregar(sub: Any) -> None:
    c = nuevo(
        sub,
        "mcp",
        _mcp,
        "Servidor de consulta para el agente: sólo lee",
        "Deja que el agente vea tablas, columnas y resúmenes de SAS, y el catálogo. Nunca filas.\n"
        "Lo arranca el agente; para conectarlo: mlsas instalar --mcp\n"
        "Para comprobar que funciona: mlsas mcp --probar",
    )
    c.add_argument(
        "--probar", action="store_true", help="lo prueba de punta a punta, con SAS, y termina"
    )


def _mcp(args: argparse.Namespace) -> int:
    from .. import servidor_mcp

    if not args.probar:
        servidor_mcp.servir(args.proyecto)
        return 0

    import asyncio
    import shutil

    from ..catalogo.texto import contar

    datos = asyncio.run(servidor_mcp.probar(args.proyecto, anotar(args)))
    tablas = ", ".join(f"{lib} ({contar(n, 'tabla')})" for lib, n in datos["librerias"].items())
    texto = [
        "El servidor funciona, con los datos inventados de práctica: no es SAS."
        if datos["metodo"] == "simulado"
        else "El servidor funciona y SAS responde.",
        f"  Proyecto: {datos['proyecto']}",
        f"  Herramientas: {', '.join(datos['herramientas'])}",
        f"  Librerías que ve el agente: {tablas}",
        f"  Catálogo: {contar(datos['tablas_en_catalogo'], 'tabla')}",
    ]
    if shutil.which("mlsas") is None:
        texto.append(
            "OJO: esta terminal no encuentra el comando mlsas, y el agente lo arranca por ese "
            "nombre. Activa el entorno donde lo instalaste y abre el agente desde ahí."
        )
    texto.append("Para conectarlo a tu agente: mlsas instalar --mcp")
    emitir(args, datos, "\n".join(texto))
    return 0
