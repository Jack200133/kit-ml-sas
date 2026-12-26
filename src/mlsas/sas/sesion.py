"""La sesión de SAS, igual para todo el kit sin importar cómo se conecte.

Hay dos implementaciones: :class:`mlsas.sas.conexion.SesionSaspy` (SAS de verdad, por COM o por
IOM) y :class:`mlsas.sas.simulador.SesionSimulada` (una base SQLite para practicar y para las
pruebas). El resto del código sólo conoce esta clase.
"""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from ..config import Proyecto
from ..errores import ErrorConfiguracion, ErrorSAS
from . import bitacora, guardia

if TYPE_CHECKING:
    import pandas as pd

METODOS = ("auto", "com", "iom", "cfg", "simulado")
_NOMBRE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")


def nombre_valido(nombre: str) -> str:
    """Devuelve el nombre en mayúsculas, o falla si no es un nombre de SAS."""
    if not _NOMBRE.fullmatch(nombre or ""):
        raise ErrorSAS(f"'{nombre}' no es un nombre de librería, tabla o columna de SAS.")
    return nombre.upper()


class Sesion(ABC):
    """Una conexión abierta. Úsala con ``with`` para que siempre se cierre."""

    metodo: str = ""

    # --- lo que cada implementación define ----------------------------------------------

    @abstractmethod
    def enviar(self, codigo: str) -> str:
        """Ejecuta código SAS y devuelve la bitácora completa, sin revisarla."""

    @abstractmethod
    def leer(
        self,
        libreria: str,
        tabla: str,
        columnas: list[str] | None = None,
        donde: str = "",
    ) -> pd.DataFrame:
        """Trae una tabla a memoria. ``donde`` es una condición de SAS sin la palabra WHERE."""

    @abstractmethod
    def subir(self, df: pd.DataFrame, libreria: str, tabla: str) -> None:
        """Crea (o reemplaza) una tabla con el contenido de ``df``."""

    @abstractmethod
    def librerias(self) -> list[str]:
        """Librerías asignadas en esta sesión, en mayúsculas."""

    @abstractmethod
    def tablas(self, libreria: str) -> list[dict[str, Any]]:
        """``{"nombre", "tipo", "filas", "etiqueta", "modificada"}`` por tabla.

        ``filas`` es ``None`` cuando SAS no lo sabe (pasa con librerías de Oracle o SQL Server).
        """

    @abstractmethod
    def columnas(self, libreria: str, tabla: str) -> list[dict[str, Any]]:
        """``{"nombre", "tipo", "largo", "formato", "etiqueta"}``; el tipo es ``num`` o ``char``."""

    @abstractmethod
    def cerrar(self) -> None:
        """Termina la sesión. Llamarla dos veces no falla."""

    # --- lo común -----------------------------------------------------------------------

    def ejecutar(
        self,
        codigo: str,
        nombre: str = "programa",
        escribibles: Iterable[str] | None = None,
        valores: dict[str, str] | None = None,
        permitidos: Iterable[str] = (),
    ) -> bitacora.Bitacora:
        """Revisa el código con la guardia, lo ejecuta y falla si la bitácora trae errores.

        Con ``escribibles`` en ``None`` no se pasa la guardia: sólo para código del propio kit.
        """
        if escribibles is not None:
            guardia.exigir(codigo, escribibles, valores or {}, nombre)
        texto = self.enviar(codigo)
        leida = bitacora.leer(texto, permitidos)
        if leida.errores:
            detalle = "\n".join(f"  {linea}" for linea in leida.errores[:5])
            raise ErrorSAS(
                f"SAS terminó con error en {nombre}:\n{detalle}",
                "Lee la bitácora completa en .mlsas/bitacoras/ y corrige el programa.",
            )
        return leida

    def consultar(self, select: str, nombre: str = "consulta") -> pd.DataFrame:
        """Ejecuta un SELECT y trae el resultado. Sólo para consultas pequeñas o agregadas."""
        destino = "_MLSAS_CONSULTA"
        limpio = select.strip().rstrip(";")
        codigo = f"proc sql noprint; create table work.{destino} as {limpio}; quit;"
        self.ejecutar(codigo, nombre, escribibles={"WORK"})
        try:
            return self.leer("WORK", destino)
        finally:
            self.enviar(f"proc sql; drop table work.{destino}; quit;")

    def existe(self, libreria: str, tabla: str) -> bool:
        buscada = nombre_valido(tabla)
        return any(t["nombre"].upper() == buscada for t in self.tablas(libreria))

    def __enter__(self) -> Sesion:
        return self

    def __exit__(self, *_: object) -> None:
        self.cerrar()


def metodo_configurado() -> str:
    """Valor de ``SAS_METODO``; ``auto`` si no está definido."""
    metodo = (os.environ.get("SAS_METODO") or "auto").strip().lower()
    if metodo not in METODOS:
        raise ErrorConfiguracion(
            f"SAS_METODO vale '{metodo}' y debe ser uno de: {', '.join(METODOS)}.",
            "Corrígelo en el archivo .env del proyecto.",
        )
    return metodo


def practicando() -> bool:
    """¿El proyecto usa la base inventada? Con ``SAS_METODO`` mal escrito se supone que no."""
    try:
        return metodo_configurado() == "simulado"
    except ErrorConfiguracion:
        return False


def abrir(p: Proyecto | None = None) -> Sesion:
    """Abre la sesión que indique la configuración."""
    if metodo_configurado() == "simulado":
        from .simulador import SesionSimulada

        return SesionSimulada.desde_entorno(p)
    from .conexion import SesionSaspy

    return SesionSaspy.desde_entorno(p)
