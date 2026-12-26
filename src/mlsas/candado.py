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
    """Reserva ``ruta`` mientras dure el bloque; si otro proceso la tiene, :class:`EnMarcha`.

    Al terminar el archivo queda, vacío. Borrarlo le daría a otro proceso que lo esté abriendo un
    error de permiso (Windows) o una reserva sobre un archivo que ya no existe (los demás).
    """
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(ruta, os.O_RDWR | os.O_CREAT, 0o666)
    try:
        _reservar(ruta, descriptor)
        ficha = {
            "que": que,
            "proceso": os.getpid(),
            "equipo": socket.gethostname(),
            "inicio": time.strftime("%Y-%m-%d %H:%M"),
        }
        try:
            _escribir(descriptor, json.dumps(ficha, ensure_ascii=False))
            yield
        finally:
            _escribir(descriptor, "")
            if msvcrt is not None:  # al cerrarlo también lo suelta, pero a veces tarda
                _reserva_windows(descriptor, msvcrt.LK_UNLCK)
    finally:
        os.close(descriptor)


def _escribir(descriptor: int, texto: str) -> None:
    os.ftruncate(descriptor, 0)
    os.lseek(descriptor, 0, os.SEEK_SET)
    os.write(descriptor, texto.encode("utf-8"))


def _reservar(ruta: Path, descriptor: int) -> None:
    try:
        _bloquear(descriptor)
    except (BlockingIOError, PermissionError):
        raise EnMarcha(*_quien(ruta)) from None
    except OSError as error:
        raise ErrorMLSAS(
            f"La carpeta {ruta.parent} no permite reservar archivos (error {error.errno}).",
            "Suele pasar en algunas carpetas de red. Define MLSAS_TRABAJO con una carpeta "
            "del disco local.",
        ) from error


def _bloquear(descriptor: int) -> None:
    if msvcrt is None:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        _reserva_windows(descriptor, msvcrt.LK_NBLCK)


def _reserva_windows(descriptor: int, modo: int) -> None:
    os.lseek(descriptor, _LUGAR, os.SEEK_SET)
    msvcrt.locking(descriptor, modo, 1)


def _quien(ruta: Path) -> tuple[str, str]:
    dueno: dict[str, Any] = leer_json(ruta) or {}
    if "proceso" not in dueno:  # la otra apenas está empezando o terminando
        return "Ya hay una corrida en marcha.", "Espera a que termine y repite."
    return (
        f"Ya hay una corrida en marcha ({dueno.get('que', 'desconocida')}, "
        f"desde {dueno.get('inicio', '?')}).",
        "Espera a que termine. Si se quedó colgada, termina el proceso "
        f"{dueno.get('proceso', '?')} del equipo {dueno.get('equipo', '?')}.",
    )
