"""Los algoritmos candidatos, con la misma forma: ``fit(X, y, w)`` y ``predict(X)``.

``X`` es siempre una matriz de números con vacíos (``nan``); las categorías llegan ya como
códigos. En clasificación ``predict`` devuelve la probabilidad del caso positivo.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from . import hilos
from .errores import DependenciaFaltante, ErrorConfiguracion, ErrorModelo

LOG_CON_NEGATIVOS = (
    "Hay valores negativos en el objetivo y log1p no los admite.",
    "Usa modelo.transformacion: ninguna, o decide en SAS qué hacer con ellos (¿devoluciones?).",
)
_BLOQUE = 20_000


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
        resumen = [_resumir(X[:, c]) for c in np.flatnonzero(~self.categorica)]
        columnas = np.array(resumen, dtype=float).reshape(-1, 4).T
        self.mediana, self.media, self.desviacion = columnas[:3]
        self.con_vacios = columnas[3].astype(bool)
        self.valores = [
            np.unique(X[~np.isnan(X[:, c]), c]) for c in np.flatnonzero(self.categorica)
        ]
        with hilos.limitar():
            if self.clasificacion:
                self._ajustar_logistica(X, y, w)
            else:
                self._ajustar_ridge(X, np.clip(y, *np.quantile(y, [0.001, 0.999])), w)
        return self

    # Las categorías como 0/1 ocupan mucho: 600,000 filas con 200 productos son más de 1 GB, y
    # scikit-learn copia la matriz. Por eso se trabaja por bloques y nunca existe completa.

    def _ajustar_ridge(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None) -> None:
        """Lo mismo que ``Ridge(alpha=alfa)``, sumando los productos cruzados por bloques."""
        w = np.ones(len(y)) if w is None else w
        total, media_y = w.sum(), np.average(y, weights=w)
        media = sum(w[b] @ self._preparar(X[b]) for b in _bloques(len(X))) / total
        cruzado, hacia_y = np.diag(np.full(len(media), self.alfa)), np.zeros(len(media))
        for b in _bloques(len(X)):
            centrado = self._preparar(X[b]) - media
            pesado = centrado * w[b][:, None]
            cruzado += pesado.T @ centrado
            hacia_y += pesado.T @ (y[b] - media_y)
        self.coeficientes = np.linalg.solve(cruzado, hacia_y)
        self.constante = float(media_y - media @ self.coeficientes)

    def _ajustar_logistica(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None) -> None:
        from scipy import sparse

        matriz = sparse.vstack(
            [sparse.csr_matrix(self._preparar(X[b])) for b in _bloques(len(X))], format="csr"
        )
        modelo = _logistica(self.alfa).fit(matriz, y, sample_weight=w)
        self.coeficientes, self.constante = modelo.coef_[0], float(modelo.intercept_[0])

    def predict(self, X: np.ndarray) -> np.ndarray:
        with hilos.limitar():
            lineal = np.concatenate(
                [self._preparar(X[b]) @ self.coeficientes for b in _bloques(len(X))]
            )
        lineal += self.constante
        return 1 / (1 + np.exp(-lineal)) if self.clasificacion else lineal


def _resumir(x: np.ndarray) -> tuple[float, float, float, bool]:
    """Mediana, media, dispersión y si le faltan datos, de una columna.

    De una en una: de todas juntas harían falta cuatro copias de la matriz.
    """
    vacia = np.isnan(x)
    if vacia.all():
        return 0.0, 0.0, 1.0, False
    mediana = np.median(x[~vacia])
    lleno = np.where(vacia, mediana, x)
    # Los extremos se recortan antes de estandarizar para que un dato raro no mande.
    recortado = np.clip(lleno, *np.quantile(lleno, [0.005, 0.995]))
    desviacion = recortado.std()
    return mediana, recortado.mean(), desviacion if desviacion > 1e-12 else 1.0, vacia.any()


def _bloques(filas: int) -> list[slice]:
    return [slice(i, i + _BLOQUE) for i in range(0, filas, _BLOQUE)]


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
        try:
            self.modelo = clase(
                categorical_features=self.categorica if any(self.categorica) else None,
                **self.parametros,
            )
            self.modelo._validate_params()
        except (TypeError, ValueError) as error:
            raise _parametro_malo("hgb", error) from error
        # Hasta la 1.9, la última para Python 3.11, scikit-learn falla si una columna viene toda
        # vacía. Vuelta constante no entra en ningún corte: al predecir da igual lo que traiga.
        vacias = np.isnan(X).all(axis=0)
        if vacias.any():
            X = np.where(vacias, 0.0, X)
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
            from lightgbm.basic import LightGBMError
        except ImportError as error:
            raise DependenciaFaltante(
                "lightgbm",
                "entrenar con LightGBM",
                'Instálalo con: python -m pip install "lightgbm>=4.3"',
            ) from error
        clase = LGBMClassifier if self.clasificacion else LGBMRegressor
        parametros = {"n_jobs": hilos.cuantos(), **self.parametros}
        self.modelo = clase(**parametros)
        try:
            self.modelo.fit(
                X,
                y,
                sample_weight=w,
                categorical_feature=self.categorica if self.categorica else "auto",
            )
        except LightGBMError as error:
            raise _parametro_malo("lightgbm", error) from error
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        return self.modelo.booster_.predict(X, num_threads=hilos.cuantos())


def _parametro_malo(candidato: str, error: Exception) -> ErrorConfiguracion:
    return ErrorConfiguracion(
        f"modelo.parametros.{candidato} tiene algo que no se entiende: {error}",
        "Corrígelo o quítalo de proyecto.yaml: los valores por defecto casi siempre bastan.",
    )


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
        parametros = parametros or {}
        alfa = parametros.get("alfa", 10.0)
        if set(parametros) - {"alfa"} or not isinstance(alfa, (int, float)) or alfa <= 0:
            raise ErrorConfiguracion(
                "modelo.parametros.lineal tiene algo que no se entiende.",
                "Sólo acepta alfa, un número mayor que 0. Más alto es más prudente.",
            )
        return Lineal(categorica, clasificacion, float(alfa))
    raise ErrorModelo(f"Algoritmo desconocido: {algoritmo}")
