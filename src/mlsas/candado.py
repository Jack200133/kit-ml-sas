"""Impide que dos corridas del mismo proyecto se pisen.

La reserva la lleva el sistema operativo sobre un archivo abierto, no el archivo en sí: si la
corrida muere por un apagón o alguien termina el proceso, el sistema la suelta solo y el proyecto
nunca queda bloqueado. Lo que hay escrito dentro es para que una persona sepa quién lo tiene.
"""

from __future__ import annotations

import json
import os
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .errores import EnMarcha, ErrorMLSAS
from .salida import leer_json

try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]
    import fcntl

# En Windows los bytes reservados no se pueden leer desde otro proceso. Se reserva uno muy lejos
# del contenido para que quien espera pueda leer quién está corriendo.
_LUGAR = 1 << 30


@contextmanager
def tomar(ruta: Path, que: str) -> Iterator[None]:
    """Reserva ``ruta`` mientras dure el bloque; si otro proceso la tiene, :class:`EnMarcha`."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor = _reservar(ruta)
    try:
        ficha = {
            "que": que,
            "proceso": os.getpid(),
            "equipo": socket.gethostname(),
            "inicio": time.strftime("%Y-%m-%d %H:%M"),
        }
        os.ftruncate(descriptor, 0)
        os.lseek(descriptor, 0, os.SEEK_SET)
        os.write(descriptor, json.dumps(ficha, ensure_ascii=False).encode("utf-8"))
        yield
    finally:
        _soltar(ruta, descriptor)


def _reservar(ruta: Path) -> int:
    while True:
        descriptor = os.open(ruta, os.O_RDWR | os.O_CREAT, 0o666)
        try:
            _bloquear(descriptor)
        except (BlockingIOError, PermissionError):
            os.close(descriptor)
            raise EnMarcha(*_quien(ruta)) from None
        except OSError as error:
            os.close(descriptor)
            raise ErrorMLSAS(
                f"La carpeta {ruta.parent} no permite reservar archivos (error {error.errno}).",
                "Suele pasar en algunas carpetas de red. Define MLSAS_TRABAJO con una carpeta "
                "del disco local.",
            ) from error
        # Quien lo tenía pudo borrarlo entre que se abrió y se reservó: esa reserva no vale.
        try:
            if os.path.samestat(os.fstat(descriptor), ruta.stat()):
                return descriptor
        except FileNotFoundError:
            pass
        os.close(descriptor)


def _bloquear(descriptor: int) -> None:
    if msvcrt is None:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        os.lseek(descriptor, _LUGAR, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)


def _soltar(ruta: Path, descriptor: int) -> None:
    if msvcrt is None:
        # Se borra antes de soltarlo: después podría ser ya el archivo de otra corrida.
        ruta.unlink(missing_ok=True)
        os.close(descriptor)
        return
    os.lseek(descriptor, _LUGAR, os.SEEK_SET)
    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    os.close(descriptor)
    try:
        ruta.unlink(missing_ok=True)
    except PermissionError:  # Windows no borra un archivo abierto: ya lo tomó otra corrida
        pass


def _quien(ruta: Path) -> tuple[str, str]:
    dueno: dict[str, Any] = leer_json(ruta) or {}
    return (
        f"Ya hay una corrida en marcha ({dueno.get('que', 'desconocida')}, "
        f"desde {dueno.get('inicio', '?')}).",
        "Espera a que termine. Si se quedó colgada, termina el proceso "
        f"{dueno.get('proceso', '?')} del equipo {dueno.get('equipo', '?')}.",
    )
