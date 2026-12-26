"""Errores del kit.

Cada error lleva dos partes: qué pasó y qué hacer. La línea de comandos imprime las dos,
porque quien lee puede ser una persona o un agente y ambos necesitan el siguiente paso.

Códigos de salida (los usan los programadores de tareas para decidir):

====  =========================================================================
0     Todo bien.
1     Error: algo falló y no hay resultado confiable.
2     Uso o configuración: falta un dato en ``proyecto.yaml``, en ``.env`` o en el comando.
3     Atención: el proceso terminó, pero una persona debe revisar (alerta del monitoreo).
4     Datos no listos: la fuente todavía no tiene el corte pedido; reintentar más tarde.
====  =========================================================================
"""

from __future__ import annotations

SALIDA_OK = 0
SALIDA_ERROR = 1
SALIDA_CONFIGURACION = 2
SALIDA_ATENCION = 3
SALIDA_DATOS_NO_LISTOS = 4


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


class ErrorSAS(ErrorMLSAS):
    """No se pudo abrir la sesión de SAS o el programa terminó con ``ERROR``."""


class ErrorGuardia(ErrorSAS):
    """El programa SAS intenta escribir fuera de las librerías permitidas."""


class ErrorDatos(ErrorMLSAS):
    """Los datos no cumplen el contrato (llave repetida, columnas faltantes, corte vacío...)."""


class DatosNoListos(ErrorDatos):
    """La fuente todavía no tiene el corte pedido."""

    codigo_salida = SALIDA_DATOS_NO_LISTOS


class ErrorModelo(ErrorMLSAS):
    """No se pudo entrenar, guardar, cargar o verificar un modelo."""


class ErrorAprobacion(ErrorMLSAS):
    """La acción cambia el modelo en producción y falta la decisión de una persona."""


class DependenciaFaltante(ErrorMLSAS):
    """Falta un paquete opcional."""

    codigo_salida = SALIDA_CONFIGURACION

    def __init__(self, paquete: str, para: str, instalar: str) -> None:
        super().__init__(f"Falta el paquete '{paquete}', necesario para {para}.", instalar)
