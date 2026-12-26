"""Proceso hijo que tiene la única sesión de SAS: ``python -m mlsas.sas.trabajador``.

Lee un pedido JSON por renglón en stdin y contesta uno por renglón en stdout. Lo que escriban
saspy, Java o Python va a stderr, sin servidor, usuario ni clave. Si stdin se cierra (el padre
terminó), cierra SAS y sale. Lo lanza :class:`mlsas.sas.conexion.Trabajador`.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, TextIO

from .. import salida
from ..errores import ErrorMLSAS, ErrorSAS, del_disco
from . import conexion

if TYPE_CHECKING:
    from .sesion import Sesion

_CERRAR = 8  # lo que se espera a un cierre ordenado cuando ya no hay padre


def _tomar_canales() -> tuple[IO[bytes], IO[bytes]]:
    """Guarda los canales con el padre en descriptores propios y deja 0 y 1 inofensivos.

    Hay que hacerlo antes de importar saspy: su registro se queda con el stdout de ese momento.
    """
    entrada, respuesta = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    with open(os.devnull, "rb") as nada:
        os.dup2(nada.fileno(), 0)
    os.dup2(2, 1)
    if os.name == "nt":  # los programas que abra saspy heredan estos, no los de arriba
        import ctypes
        import msvcrt

        for estandar, descriptor in ((-10, 0), (-11, 1)):
            ctypes.windll.kernel32.SetStdHandle(
                estandar, ctypes.c_void_p(msvcrt.get_osfhandle(descriptor))
            )
    return entrada, respuesta


class _Tapado:
    """stderr que nunca escribe servidor, usuario ni clave."""

    def __init__(self, destino: TextIO) -> None:
        self._destino = destino
        self._secretos: list[str] = []

    def aprender(self) -> None:
        """Se llama antes de abrir: después la clave ya no está en el entorno."""
        valores = [
            *conexion.variable("SAS_HOST").split(","),
            conexion.variable("SAS_USUARIO"),
            os.environ.get("SAS_CLAVE", ""),
        ]
        try:
            valores += conexion.credenciales()
        except ErrorMLSAS:
            pass
        self._secretos = [
            f for v in valores if v.strip() for f in {v.strip(), v.strip().rpartition("\\")[2]}
        ]

    def write(self, texto: str) -> int:
        return self._destino.write(self.tapar(texto))

    def tapar(self, texto: str) -> str:
        return conexion.tapar(texto, self._secretos)

    def __getattr__(self, nombre: str) -> Any:
        return getattr(self._destino, nombre)


def _abrir(proyecto: str | None, tapado: _Tapado) -> Sesion:
    from .. import config

    p = config.cargar(proyecto) if proyecto else None
    tapado.aprender()
    if conexion.metodo_configurado() == "simulado":
        from .simulador import SesionSimulada

        return SesionSimulada.desde_entorno(p)
    from . import directa

    return directa.abrir(p)


def _atender(sesion: Sesion, op: str, a: dict[str, Any]) -> Any:
    if op == "enviar":
        return {"bitacora": sesion.enviar(a["codigo"])}
    if op == "leer":
        destino, columnas = Path(a["destino"]), a.get("columnas")
        donde = a.get("donde") or ""
        if sesion.metodo == "simulado":
            df = sesion.leer(a["libreria"], a["tabla"], columnas, donde)
            df.to_parquet(destino, index=False)
            return {"filas": len(df), "archivo": str(destino)}
        filas = sesion.bajar(a["libreria"], a["tabla"], destino, columnas, donde)
        return {"filas": filas, "archivo": str(destino)}
    if op == "subir":
        import pandas as pd

        df = pd.read_parquet(a["archivo"])
        sesion.subir(df, a["libreria"], a["tabla"])
        return {"filas": len(df)}
    if op == "librerias":
        return sesion.librerias()
    if op == "tablas":
        return sesion.tablas(a["libreria"])
    if op == "columnas":
        return sesion.columnas(a["libreria"], a["tabla"])
    if op == "resumir":
        from .resumen import resumir

        return resumir(sesion, a["libreria"], a["tabla"], a["columna"], a.get("por"))
    raise ErrorSAS(f"El trabajador no conoce la operación '{op}'.")


def _leer_pedidos(entrada: IO[bytes], pedidos: queue.SimpleQueue[dict | None]) -> None:
    for renglon in entrada:
        pedidos.put(json.loads(renglon))
    pedidos.put(None)
    time.sleep(_CERRAR)
    os._exit(1)  # el hilo principal sigue esperando a SAS


def principal() -> None:
    entrada, respuesta = _tomar_canales()
    tapado = _Tapado(sys.stderr)
    sys.stdout = sys.stderr = tapado  # type: ignore[assignment]
    pedidos: queue.SimpleQueue[dict | None] = queue.SimpleQueue()
    threading.Thread(target=_leer_pedidos, args=(entrada, pedidos), daemon=True).start()
    sesion: Sesion | None = None

    def contestar(contenido: dict[str, Any]) -> None:
        texto = json.dumps(salida.a_json(contenido), ensure_ascii=False)
        respuesta.write(texto.encode("utf-8", "replace") + b"\n")
        respuesta.flush()

    def fallar(error: ErrorMLSAS) -> None:
        contestar(
            {
                "error": {
                    "clase": type(error).__name__,
                    "mensaje": tapado.tapar(error.mensaje),
                    "que_hacer": error.que_hacer,
                }
            }
        )

    while (pedido := pedidos.get()) is not None and pedido.get("op") != "cerrar":
        op, argumentos = str(pedido.get("op")), pedido.get("args") or {}
        try:
            if op == "abrir":
                sesion = _abrir(argumentos.get("proyecto"), tapado)
                contestar(
                    {
                        "ok": {
                            "metodo": sesion.metodo,
                            "version": getattr(sesion, "version", "simulado"),
                            "codificacion": getattr(sesion, "codificacion", "utf-8"),
                        }
                    }
                )
            elif sesion is None:
                raise ErrorSAS("La sesión de SAS no está abierta.")
            else:
                contestar({"ok": _atender(sesion, op, argumentos)})
        except ErrorMLSAS as error:
            fallar(error)
        except Exception as error:
            if os.environ.get("MLSAS_DEPURAR"):
                traceback.print_exc()
            # Sin el texto del error: el de algunas bibliotecas copia filas de datos.
            fallar(
                del_disco(error)
                or ErrorSAS(
                    f"Fallo inesperado al hablar con SAS ({type(error).__name__}).",
                    "Repite el comando con la variable MLSAS_DEPURAR=1 para ver el detalle.",
                )
            )
    if sesion is not None:
        with contextlib.suppress(Exception):
            sesion.cerrar()
    if pedido is not None:
        contestar({"ok": True})
    tapado.flush()
    os._exit(0)  # saspy vuelve a cerrar al salir y podría esperar otra vez


if __name__ == "__main__":
    principal()
