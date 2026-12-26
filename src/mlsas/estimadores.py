"""Los algoritmos candidatos, con la misma forma: ``fit(X, y, w)`` y ``predict(X)``.

``X`` es siempre una matriz de números con vacíos (``nan``); las categorías llegan ya como
códigos. En clasificación ``predict`` devuelve la probabilidad del caso positivo.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import hilos
from .errores import DependenciaFaltante, ErrorModelo


class Lineal:
    """Ridge o regresión logística sobre variables estandarizadas; categorías como 0/1."""

    def __init__(self, categorica: list[bool], clasificacion: bool = False, alfa: float = 10.0):
        self.categorica = np.array(categorica, dtype=bool)
        self.clasificacion = clasificacion
        self.alfa = alfa

    def _preparar(self, X: np.ndarray) -> np.ndarray:
        numerica = X[:, ~self.categorica]
        vacia = np.isnan(numerica)
        numerica = np.where(vacia, self.mediana, numerica)
        numerica = np.clip((numerica - self.media) / self.desviacion, -8, 8)
        partes = [numerica, vacia[:, self.con_vacios].astype(float)]
        for columna, valores in zip(np.flatnonzero(self.categorica), self.valores, strict=True):
            partes.append((X[:, [columna]] == valores[None, :]).astype(float))
        return np.hstack(partes)

    def fit(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None) -> Lineal:
        from sklearn.linear_model import Ridge

        numerica = X[:, ~self.categorica]
        todo_vacio = np.isnan(numerica).all(axis=0)
        self.mediana = np.nanmedian(np.where(todo_vacio, 0.0, numerica), axis=0)
        lleno = np.where(np.isnan(numerica), self.mediana, numerica)
        # Los extremos se recortan antes de estandarizar para que un dato raro no mande.
        abajo, arriba = np.quantile(lleno, [0.005, 0.995], axis=0)
        recortado = np.clip(lleno, abajo, arriba)
        desviacion = recortado.std(axis=0)
        self.media = recortado.mean(axis=0)
        self.desviacion = np.where(desviacion > 1e-12, desviacion, 1.0)
        self.con_vacios = np.isnan(numerica).any(axis=0) & ~todo_vacio
        self.valores = [
            np.unique(X[~np.isnan(X[:, c]), c]) for c in np.flatnonzero(self.categorica)
        ]
        if self.clasificacion:
            self.modelo: Any = _logistica(self.alfa)
        else:
            self.modelo = Ridge(alpha=self.alfa)
            abajo_y, arriba_y = np.quantile(y, [0.001, 0.999])
            y = np.clip(y, abajo_y, arriba_y)
        with hilos.limitar():
            self.modelo.fit(self._preparar(X), y, sample_weight=w)
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        matriz = self._preparar(X)
        with hilos.limitar():
            if self.clasificacion:
                return self.modelo.predict_proba(matriz)[:, 1]
            return self.modelo.predict(matriz)


def _logistica(alfa: float) -> Any:
    """Regresión logística con la misma penalización en versiones viejas y nuevas."""
    import inspect

    from sklearn.linear_model import LogisticRegression

    # scikit-learn 1.10 cambió C por alpha = 1/C.
    if "alpha" in inspect.signature(LogisticRegression).parameters:
        return LogisticRegression(alpha=alfa, max_iter=1000)
    return LogisticRegression(C=1.0 / alfa, max_iter=1000)


class HGB:
    """Árboles potenciados de scikit-learn. No necesita instalar nada más."""

    def __init__(
        self,
        categorica: list[bool],
        semilla: int,
        clasificacion: bool = False,
        parametros: dict[str, Any] | None = None,
    ):
        self.categorica = list(categorica)
        self.clasificacion = clasificacion
        self.parametros = {
            "learning_rate": 0.05,
            "max_iter": 350,
            "max_leaf_nodes": 31,
            "min_samples_leaf": 40,
            "l2_regularization": 1.0,
            # Sin parada temprana: scikit-learn separa las filas al azar y eso mezcla el tiempo.
            "early_stopping": False,
            "random_state": semilla,
            **(parametros or {}),
        }

    def fit(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None) -> HGB:
        from sklearn.ensemble import (
            HistGradientBoostingClassifier,
            HistGradientBoostingRegressor,
        )

        clase = (
            HistGradientBoostingClassifier if self.clasificacion else HistGradientBoostingRegressor
        )
        self.modelo = clase(
            categorical_features=self.categorica if any(self.categorica) else None,
            **self.parametros,
        )
        with hilos.limitar():
            self.modelo.fit(X, y, sample_weight=w)
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        with hilos.limitar():
            if self.clasificacion:
                return self.modelo.predict_proba(X)[:, 1]
            return self.modelo.predict(X)


class LightGBM:
    """Árboles potenciados de LightGBM: suele ganar por poco, a cambio de otra instalación."""

    def __init__(
        self,
        categorica: list[bool],
        semilla: int,
        clasificacion: bool = False,
        parametros: dict[str, Any] | None = None,
    ):
        self.categorica = [i for i, c in enumerate(categorica) if c]
        self.clasificacion = clasificacion
        self.parametros = {
            "n_estimators": 500,
            "learning_rate": 0.04,
            "num_leaves": 31,
            "min_child_samples": 40,
            "subsample": 0.8,
            "subsample_freq": 1,
            "colsample_bytree": 0.8,
            "reg_lambda": 1.0,
            "random_state": semilla,
            "verbosity": -1,
            "deterministic": True,
            "force_row_wise": True,
            **(parametros or {}),
        }

    def fit(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None) -> LightGBM:
        try:
            from lightgbm import LGBMClassifier, LGBMRegressor
        except ImportError as error:
            raise DependenciaFaltante("lightgbm", "entrenar con LightGBM", "lightgbm") from error
        clase = LGBMClassifier if self.clasificacion else LGBMRegressor
        parametros = {"n_jobs": hilos.cuantos(), **self.parametros}
        self.modelo = clase(**parametros)
        self.modelo.fit(
            X,
            y,
            sample_weight=w,
            categorical_feature=self.categorica if self.categorica else "auto",
        )
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        return self.modelo.booster_.predict(X, num_threads=hilos.cuantos())


def crear(
    algoritmo: str,
    categorica: list[bool],
    semilla: int,
    clasificacion: bool = False,
    parametros: dict[str, Any] | None = None,
) -> Lineal | HGB | LightGBM:
    """Construye un candidato por su nombre en ``modelo.candidatos``."""
    if algoritmo == "hgb":
        return HGB(categorica, semilla, clasificacion, parametros)
    if algoritmo == "lightgbm":
        return LightGBM(categorica, semilla, clasificacion, parametros)
    if algoritmo == "lineal":
        return Lineal(categorica, clasificacion, **(parametros or {}))
    raise ErrorModelo(f"Algoritmo desconocido: {algoritmo}")
