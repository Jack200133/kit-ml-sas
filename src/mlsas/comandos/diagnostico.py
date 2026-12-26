"""``mlsas diagnostico``."""

from __future__ import annotations

import argparse
from typing import Any

from .. import salida
from ..errores import SALIDA_CONFIGURACION, SALIDA_OK
from .comun import emitir, nuevo

_DETALLE = """\
Revisa el equipo y la conexión con SAS, y dice qué hacer con cada problema.
No muestra claves, usuario ni servidor. Crea y borra una tabla pequeña de prueba
en la librería de trabajo.

Con --aviso no revisa nada de eso: manda un mensaje de prueba a donde avisa
mlsas correr, y dice por dónde salió. Le llega a todos los de AVISO_CORREO.

Códigos de salida: 0 funciona, 2 hay que corregir algo, 4 SAS no responde.
"""


def agregar(sub: Any) -> None:
    parser = nuevo(
        sub, "diagnostico", _diagnostico, "Revisa si se puede trabajar con SAS", _DETALLE
    )
    parser.add_argument(
        "--sin-sesion", action="store_true", help="revisa sólo el equipo y la red, sin entrar a SAS"
    )
    parser.add_argument(
        "--aviso", action="store_true", help="sólo prueba el aviso, por correo o a un canal de chat"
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
        config.cargar_env(carpeta)
    else:
        try:
            config.cargar_env(carpeta)  # antes que proyecto.yaml, que puede estar roto
            p = config.cargar(carpeta)
        except ErrorMLSAS as error:
            problema = error
    if args.aviso:
        config.cargar_env(carpeta)  # si .env no se puede leer, que falle aquí
        return _aviso(args, p.nombre if p else "")
    d = diagnostico.revisar(p, carpeta, args.sin_sesion or problema is not None)
    if problema:
        d.fallo("proyecto.yaml", problema)
    emitir(args, diagnostico.como_dict(d), d.como_texto())
    return d.codigo


def _aviso(args: argparse.Namespace, nombre: str) -> int:
    from .. import notificar

    hallazgos = notificar.probar(nombre or "mlsas")
    if salida.hay_errores(hallazgos):
        codigo = SALIDA_CONFIGURACION
        final = "Hay algo que corregir (código 2). Después repite: mlsas diagnostico --aviso"
    else:
        codigo = SALIDA_OK
        final = "El aviso de prueba salió. Confirma que llegó: aquí sólo se sabe que lo aceptaron."
    texto = "\n".join([*map(str, hallazgos), "", final])
    emitir(args, {"codigo": codigo, "hallazgos": hallazgos}, texto)
    return codigo
