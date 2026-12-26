"""Impide que dos corridas del mismo proyecto se pisen.

Es un archivo con el proceso y la hora. Si la corrida que lo dejó ya no existe, o es muy vieja,
se ignora: un apagón no debe dejar el proyecto bloqueado.
"""

from __future__ import annotations

import json
import os
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .errores import ErrorMLSAS

_HORAS = 12


@contextmanager
def tomar(ruta: Path, que: str) -> Iterator[None]:
    """Reserva ``ruta`` mientras dure el bloque."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    for intento in (1, 2):
        try:
            descriptor = os.open(ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            dueno = _leer(ruta)
            if intento == 1 and _abandonado(ruta, dueno):
                ruta.unlink(missing_ok=True)
                continue
            raise ErrorMLSAS(
                f"Ya hay una corrida en marcha ({dueno.get('que', 'desconocida')}, "
                f"desde {dueno.get('inicio', '?')}).",
                f"Espera a que termine. Si estás seguro de que se cayó, borra {ruta}.",
            ) from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
        json.dump(
            {
                "que": que,
                "proceso": os.getpid(),
                "equipo": socket.gethostname(),
                "inicio": time.strftime("%Y-%m-%d %H:%M"),
            },
            archivo,
            ensure_ascii=False,
        )
    try:
        yield
    finally:
        ruta.unlink(missing_ok=True)


def _leer(ruta: Path) -> dict:
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _abandonado(ruta: Path, dueno: dict) -> bool:
    try:
        if time.time() - ruta.stat().st_mtime > _HORAS * 3600:
            return True
    except OSError:
        return True
    if dueno.get("equipo") != socket.gethostname() or not dueno.get("proceso"):
        return False
    return not _vive(int(dueno["proceso"]))


def _vive(proceso: int) -> bool:
    if os.name == "nt":
        # En Windows os.kill(pid, 0) termina el proceso en vez de preguntar por él.
        import ctypes

        nucleo = ctypes.windll.kernel32  # type: ignore[attr-defined]
        abierto = nucleo.OpenProcess(0x1000, False, proceso)
        if not abierto:
            return False
        codigo = ctypes.c_ulong()
        nucleo.GetExitCodeProcess(abierto, ctypes.byref(codigo))
        nucleo.CloseHandle(abierto)
        return codigo.value == 259
    try:
        os.kill(proceso, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
