"""Métricas de error, siempre calculadas igual en entrenamiento, comparación y monitoreo."""

from __future__ import annotations

import math
from collections.abc import Iterable

import numpy as np

MENOR_ES_MEJOR = frozenset({"wape", "mae", "rmse", "mase", "mape", "brier", "logloss"})
EN_PORCENTAJE = frozenset({"wape", "mape", "sesgo", "dentro_20"})

EXPLICACION = {
    "wape": "Error total sobre venta total: 20% significa que se falla 20 de cada 100 unidades.",
    "mae": "Error promedio, en la unidad del objetivo.",
    "rmse": "Como el MAE, pero castiga más los errores grandes.",
    "mase": "Error comparado con repetir el pasado: menos de 1 es mejor que no hacer nada.",
    "sesgo": "Si es positivo se pronostica de más; si es negativo, de menos.",
    "r2": "Parte de la variación que explica el modelo (1 es perfecto, 0 es usar el promedio).",
    "mape": "Error porcentual promedio; se infla con valores reales pequeños.",
    "dentro_20": "Parte de los casos con error de 20% o menos.",
    "auc": "Probabilidad de ordenar bien un caso positivo y uno negativo (0.5 es azar).",
    "gini": "Lo mismo que el AUC en escala de 0 a 1.",
    "ks": "Mayor distancia entre las curvas de positivos y negativos.",
    "ap": "Precisión promedio: útil cuando los positivos son pocos.",
    "brier": "Error cuadrático de la probabilidad: mide si está bien calibrada.",
    "logloss": "Castiga mucho estar seguro y equivocado.",
    "lift_10": "Cuántas veces más positivos hay en el 10% con mayor puntaje que en el total.",
}


def _auc(real: np.ndarray, pred: np.ndarray) -> float:
    from sklearn.metrics import roc_auc_score

    return float(roc_auc_score(real, pred))


def _ks(real: np.ndarray, pred: np.ndarray) -> float:
    from sklearn.metrics import roc_curve

    falsos, verdaderos, _ = roc_curve(real, pred)
    return float(np.max(np.abs(verdaderos - falsos)))


def calcular(
    real: Iterable[float],
    pred: Iterable[float],
    nombres: Iterable[str],
    escala: float | None = None,
) -> dict[str, float]:
    """Calcula las métricas pedidas. Lo que no se puede calcular queda en ``nan``.

    ``escala`` es el error de repetir el pasado dentro del entrenamiento (sólo para ``mase``).
    """
    y = np.asarray(real, dtype=float)
    f = np.asarray(pred, dtype=float)
    valido = np.isfinite(y) & np.isfinite(f)
    y, f = y[valido], f[valido]
    salida: dict[str, float] = {}
    if len(y) == 0:
        return dict.fromkeys(nombres, math.nan)

    error = f - y
    total = float(np.abs(y).sum())
    no_cero = np.abs(y) > 0
    dos_clases = len(np.unique(y)) == 2
    for nombre in nombres:
        valor = math.nan
        if nombre == "wape":
            valor = float(np.abs(error).sum() / total) if total else math.nan
        elif nombre == "sesgo":
            valor = float(error.sum() / total) if total else math.nan
        elif nombre == "mae":
            valor = float(np.abs(error).mean())
        elif nombre == "rmse":
            valor = float(np.sqrt((error**2).mean()))
        elif nombre == "mase":
            valor = float(np.abs(error).mean() / escala) if escala else math.nan
        elif nombre == "r2":
            varianza = float(((y - y.mean()) ** 2).sum())
            valor = 1 - float((error**2).sum()) / varianza if varianza else math.nan
        elif nombre == "mape":
            valor = (
                float((np.abs(error[no_cero]) / np.abs(y[no_cero])).mean())
                if no_cero.any()
                else math.nan
            )
        elif nombre == "dentro_20":
            valor = (
                float((np.abs(error[no_cero]) <= 0.2 * np.abs(y[no_cero])).mean())
                if no_cero.any()
                else math.nan
            )
        elif nombre in ("auc", "gini", "ks", "ap", "lift_10", "logloss", "brier"):
            valor = _clasificacion(nombre, y, f, dos_clases)
        else:
            raise ValueError(f"métrica desconocida: {nombre}")
        salida[nombre] = valor
    return salida


def _clasificacion(nombre: str, y: np.ndarray, f: np.ndarray, dos_clases: bool) -> float:
    if nombre == "brier":
        return float(((f - y) ** 2).mean())
    if nombre == "logloss":
        p = np.clip(f, 1e-6, 1 - 1e-6)
        return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
    if not dos_clases:
        return math.nan
    if nombre == "auc":
        return _auc(y, f)
    if nombre == "gini":
        return 2 * _auc(y, f) - 1
    if nombre == "ks":
        return _ks(y, f)
    if nombre == "ap":
        from sklearn.metrics import average_precision_score

        return float(average_precision_score(y, f))
    # lift_10: con empates en el puntaje se reparte el promedio, para no depender del orden
    n = max(1, round(len(y) * 0.10))
    corte = np.sort(f)[::-1][n - 1]
    arriba, empate = f > corte, f == corte
    positivos = y[arriba].sum() + (n - arriba.sum()) * y[empate].mean()
    return float((positivos / n) / y.mean())


def mejora(nombre: str, nuevo: float, referencia: float) -> float:
    """Mejora relativa de ``nuevo`` sobre ``referencia``: 0.10 es «10% mejor»; negativa, peor."""
    if not (math.isfinite(nuevo) and math.isfinite(referencia)) or referencia == 0:
        return math.nan
    diferencia = referencia - nuevo if nombre in MENOR_ES_MEJOR else nuevo - referencia
    return diferencia / abs(referencia)


def texto_mejora(nombre: str, nuevo: float | None, referencia: float | None) -> str:
    """La diferencia en palabras: ``58.4% menos error``, o ``+0.255`` si más es mejor."""
    if nuevo is None or referencia is None:
        return "sin dato"
    if nombre not in MENOR_ES_MEJOR:
        if not (math.isfinite(nuevo) and math.isfinite(referencia)):
            return "sin dato"
        return f"{nuevo - referencia:+.3f}"
    cambio = mejora(nombre, nuevo, referencia)
    if not math.isfinite(cambio):
        return "sin dato"
    return f"{abs(cambio):.1%} {'menos' if cambio >= 0 else 'más'} error"


def es_mejor(nombre: str, a: float, b: float) -> bool:
    """¿``a`` es mejor que ``b``? Un valor vacío nunca gana."""
    if not math.isfinite(a):
        return False
    if not math.isfinite(b):
        return True
    return a < b if nombre in MENOR_ES_MEJOR else a > b


def cumple(nombre: str, valor: float, limite: float | None) -> bool | None:
    """¿``valor`` está en el límite o mejor? ``None`` si no hay límite o no hay valor."""
    if limite is None or not math.isfinite(valor):
        return None
    return valor <= limite if nombre in MENOR_ES_MEJOR else valor >= limite


def texto(nombre: str, valor: float | None) -> str:
    """Valor listo para leer: ``18.4%`` o ``12.3``."""
    if valor is None or not math.isfinite(valor):
        return "sin dato"
    if nombre in EN_PORCENTAJE:
        return f"{valor * 100:.1f}%"
    if nombre in ("mae", "rmse"):
        # Un objetivo entre 0 y 1 (una tasa, un índice) saldría siempre como 0.00.
        return f"{valor:,.2f}" if abs(valor) >= 1 or valor == 0 else f"{valor:.3g}"
    return f"{valor:.3f}"
