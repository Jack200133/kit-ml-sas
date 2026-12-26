"""Errores del kit.

Cada error lleva dos partes: qué pasó y qué hacer. La línea de comandos imprime las dos,
porque quien lee puede ser una persona o un agente y ambos necesitan el siguiente paso.

Códigos de salida (los usan los programadores de tareas para decidir):

====  =========================================================================
0     Todo bien.
1     Error: algo falló y no hay resultado confiable.
2     Uso, configuración, credenciales o una aprobación que falta: hay que corregir algo;
      reintentar no sirve.
3     Atención: el proceso terminó, pero una persona debe revisar (alerta del monitoreo).
4     Todavía no: la fuente no tiene el corte, SAS no responde u otra corrida sigue en
      marcha. No hay nada que corregir; se reintenta más tarde.
====  =========================================================================
"""

from __future__ import annotations

import errno
import traceback
from pathlib import Path

SALIDA_OK = 0
SALIDA_ERROR = 1
SALIDA_CONFIGURACION = 2
SALIDA_ATENCION = 3
SALIDA_TODAVIA_NO = 4


class ErrorMLSAS(Exception):
    """Base de los errores esperables del kit."""

    codigo_salida = SALIDA_ERROR

    def __init__(self, mensaje: str, que_hacer: str = "") -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.que_hacer = que_hacer

    def __str__(self) -> str:
        if self.que_hacer:
            return f"{self.mensaje}\nQué hacer: {self.que_hacer}"
        return self.mensaje


class ErrorConfiguracion(ErrorMLSAS):
    """Falta o sobra algo en ``proyecto.yaml``, ``.env`` o en los argumentos."""

    codigo_salida = SALIDA_CONFIGURACION


class EnMarcha(ErrorMLSAS):
    """Otra corrida del mismo proyecto todavía no termina."""

    codigo_salida = SALIDA_TODAVIA_NO


class ErrorSAS(ErrorMLSAS):
    """El programa terminó con ``ERROR`` o la sesión se cortó."""


class ErrorConexion(ErrorSAS):
    """SAS rechazó la conexión: usuario, clave, permisos o configuración.

    No se reintenta: repetir una clave equivocada puede bloquear la cuenta.
    """

    codigo_salida = SALIDA_CONFIGURACION


class SASNoDisponible(ErrorSAS):
    """No se llega al servidor o no respondió a tiempo (VPN, red, servidor caído)."""

    codigo_salida = SALIDA_TODAVIA_NO


class ErrorGuardia(ErrorSAS):
    """El programa SAS intenta escribir fuera de las librerías permitidas."""


class ErrorDatos(ErrorMLSAS):
    """Los datos no cumplen el contrato (llave repetida, columnas faltantes, corte vacío...)."""


class DatosNoListos(ErrorDatos):
    """La fuente todavía no tiene el corte pedido."""

    codigo_salida = SALIDA_TODAVIA_NO


class ErrorModelo(ErrorMLSAS):
    """No se pudo entrenar, guardar, cargar o verificar un modelo."""


class ErrorAprobacion(ErrorMLSAS):
    """La acción cambia el modelo en producción y falta la decisión de una persona."""

    codigo_salida = SALIDA_CONFIGURACION


class DependenciaFaltante(ErrorMLSAS):
    """Falta un paquete opcional."""

    codigo_salida = SALIDA_CONFIGURACION

    def __init__(self, paquete: str, para: str, instalar: str) -> None:
        super().__init__(f"Falta el paquete '{paquete}', necesario para {para}.", instalar)


def explicar(error: Exception) -> ErrorMLSAS:
    """Cualquier error, en palabras de quien lo puede resolver.

    De uno inesperado se dice el tipo y el lugar, nunca su texto: pandas, por ejemplo, copia ahí
    el valor que no pudo convertir, y lo que se imprime puede llegar a un modelo de lenguaje.
    """
    conocido = error if isinstance(error, ErrorMLSAS) else del_disco(error)
    if conocido:
        return conocido
    if isinstance(error, MemoryError):
        return ErrorMLSAS(
            "No alcanzó la memoria de este equipo.",
            "Cierra otros programas y repite. Si no basta, trae menos: baja sas.historia o quita "
            "del último programa SAS las columnas que no uses.",
        )
    kit = Path(__file__).parent
    pasos = [
        x for x in traceback.extract_tb(error.__traceback__) if Path(x.filename).is_relative_to(kit)
    ]
    donde = f" en {Path(pasos[-1].filename).name}, línea {pasos[-1].lineno}" if pasos else ""
    return ErrorMLSAS(
        f"Error inesperado: {type(error).__name__}{donde}.",
        "Repite el comando con la variable MLSAS_DEPURAR=1 para ver el detalle. Ese detalle "
        "puede traer datos: léelo antes de compartirlo.",
    )


def del_disco(error: Exception) -> ErrorMLSAS | None:
    """Disco lleno o archivo sin permiso, en palabras de quien lo puede resolver."""
    if not isinstance(error, OSError):
        return None
    if error.errno in (errno.ENOSPC, errno.EDQUOT):
        return ErrorMLSAS("No queda espacio en el disco.", "Libera espacio y repite el comando.")
    if isinstance(error, PermissionError) or error.errno == errno.EROFS:
        return ErrorMLSAS(
            f"No hay permiso para escribir o leer {error.filename or 'un archivo'}.",
            "Si está abierto en otro programa, como Excel, ciérralo. Si no, revisa los permisos "
            "de la carpeta.",
        )
    return None
