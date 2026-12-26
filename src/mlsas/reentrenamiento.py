"""Paso 8: entrena de nuevo, compara contra el modelo en producción y propone.

Termina siempre en una recomendación con su evidencia. Cambiar el modelo es otro paso, y lo da
una persona (ver :mod:`mlsas.promocion`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import campeon, comparacion, entrenamiento
from .config import Proyecto
from .periodos import Periodo


def reentrenar(
    p: Proyecto, corte: Periodo | None = None, anotar: Callable[[str], None] = lambda _: None
) -> dict[str, Any]:
    """Entrena un candidato con los datos más recientes y lo enfrenta al campeón."""
    nuevo = entrenamiento.entrenar(p, corte, anotar=anotar)
    resultado: dict[str, Any] = {
        "version": nuevo.version,
        "veredicto": nuevo.datos["veredicto"],
        "ganador": nuevo.datos["ganador"],
        "reporte_entrenamiento": nuevo.carpeta_reporte,
        "comparacion": None,
    }
    actual = campeon.leer(p)
    if not campeon.hay_rival(actual, {"datos_simulados": nuevo.datos["datos"]["simulados"]}):
        cambiar = nuevo.apto
        sin_rival = (
            "El modelo en uso es de práctica: no se compara con uno que aprendió de tu SAS."
            if actual
            else "No hay un modelo en producción contra el cual medir."
        )
        motivos = nuevo.datos["motivos"] or [sin_rival]
    else:
        comparado = comparacion.comparar(p, nuevo.version, corte, anotar)
        resultado["comparacion"] = comparado
        cambiar, motivos = comparado["recomendacion"] == "cambiar", comparado["motivos"]
    # 'proponer' no acepta sin un motivo un candidato que no cumple lo acordado.
    por_que = "" if nuevo.apto else ' --motivo "..."'
    resultado |= {
        "recomendacion": "cambiar" if cambiar else "mantener",
        "motivos": motivos,
        "siguiente": (
            f"Muestra la evidencia a quien aprueba y prepara el cambio: "
            f"mlsas proponer {nuevo.version}{por_que}"
            if cambiar
            else "Se mantiene el modelo actual."
        ),
    }
    return resultado
