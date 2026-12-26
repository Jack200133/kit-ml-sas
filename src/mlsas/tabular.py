"""Regresión y clasificación con una fila por caso y período."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from . import estimadores, metricas
from .config import Datos
from .datos import SIN_DATO, numeros, texto_clave
from .errores import ErrorDatos, ErrorModelo

OTROS = "(otros)"
_MAX_CODIGOS = 200
_MINIMO = 20


class EstimadorTabular:
    """Prepara las columnas, entrena y predice. Todo lo aprendido viaja dentro del objeto."""

    def __init__(
        self,
        d: Datos,
        tipo: str,
        algoritmo: str,
        transformacion: str = "ninguna",
        semilla: int = 42,
        parametros: dict[str, Any] | None = None,
        excluir: tuple[str, ...] = (),
    ):
        self.d = d
        self.tipo = tipo
        self.algoritmo = algoritmo
        self.transformacion = transformacion
        self.semilla = semilla
        self.parametros = dict(parametros or {})
        self.excluir = {*d.excluir, *excluir}
        self.numericas: list[str] = []
        self.categoricas: list[str] = []
        self.codigos: dict[str, dict[str, int]] = {}
        self.estimador: Any = None
        self.no_negativo = False
        self.filas = 0
        # Rango probable: límites de predicción y error bajo/alto en cada tramo.
        self.bandas: list[tuple[float, float, float]] = []

    # --- columnas ---------------------------------------------------------------------

    def _elegir_columnas(self, df: pd.DataFrame) -> None:
        d = self.d
        propias = {*d.entidad, d.fecha, d.objetivo, *self.excluir}
        self.numericas, self.categoricas = [], []
        for columna in (c for c in df.columns if c not in propias):
            serie = df[columna]
            if pd.api.types.is_datetime64_any_dtype(serie):
                continue  # una fecha suelta no se usa: conviértela en días en src/variables.py
            if columna in d.categoricas or not pd.api.types.is_numeric_dtype(serie):
                self.categoricas.append(columna)
            elif serie.nunique(dropna=True) > 1:
                self.numericas.append(columna)
        if not self.numericas and not self.categoricas:
            raise ErrorModelo("No queda ninguna columna para entrenar.")

    @property
    def columnas(self) -> list[str]:
        return [*self.numericas, *self.categoricas]

    def _aprender_codigos(self, df: pd.DataFrame) -> None:
        self.codigos = {}
        for columna in self.categoricas:
            conteo = texto_clave(df[columna]).value_counts()
            frecuentes = conteo[conteo >= _MINIMO].head(_MAX_CODIGOS)
            valores = sorted(str(v) for v in frecuentes.index)
            self.codigos[columna] = {v: i for i, v in enumerate([*valores, OTROS])}

    def matriz(self, df: pd.DataFrame) -> np.ndarray:
        """Números listos para el modelo, siempre con las mismas columnas y códigos."""
        faltan = [c for c in self.columnas if c not in df]
        if faltan:
            raise ErrorDatos(
                f"Faltan columnas que el modelo necesita: {', '.join(faltan)}.",
                "La extracción cambió desde que se entrenó. No se rellenan solas a propósito.",
            )
        X = np.empty((len(df), len(self.columnas)))
        for i, columna in enumerate(self.numericas):
            X[:, i] = numeros(df[columna]).to_numpy(dtype=float, na_value=np.nan)
        for i, columna in enumerate(self.categoricas, len(self.numericas)):
            mapa = self.codigos[columna]
            valores, distintos = pd.factorize(texto_clave(df[columna]).astype("string[pyarrow]"))
            codigos = [mapa.get(str(v), mapa[OTROS]) for v in distintos]
            X[:, i] = np.array(codigos, dtype=float)[valores]
        return X

    def desconocidas(self, df: pd.DataFrame) -> dict[str, float]:
        """Parte de las filas con una categoría que no se vio al entrenar."""
        salida = {}
        for columna in self.categoricas:
            valores = texto_clave(df[columna])
            nuevas = ~valores.isin(self.codigos[columna]) & (valores != SIN_DATO)
            if nuevas.any():
                salida[columna] = float(nuevas.mean())
        return salida

    # --- ajuste y uso -----------------------------------------------------------------

    def preparar(self, df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        """Elige columnas y códigos, y deja en números las filas que tienen objetivo."""
        conocido = df[self.d.objetivo].notna()
        df = df if conocido.all() else df[conocido]
        if len(df) < 50:
            raise ErrorModelo(
                f"Sólo hay {len(df)} filas con objetivo para entrenar.",
                "Amplía la historia o revisa los filtros.",
            )
        y = df[self.d.objetivo].to_numpy(dtype=float, copy=True)  # suelta de la tabla
        if self.tipo == "clasificacion" and len(np.unique(y)) < 2:
            raise ErrorModelo("En el entrenamiento todas las filas tienen el mismo objetivo.")
        if self.transformacion == "log1p" and (y < 0).any():
            raise ErrorModelo(*estimadores.LOG_CON_NEGATIVOS)
        self._elegir_columnas(df)
        self._aprender_codigos(df)
        self.no_negativo = self.tipo == "regresion" and bool((y >= 0).all())
        return self.matriz(df), np.log1p(y) if self.transformacion == "log1p" else y

    def ajustar(self, X: np.ndarray, objetivo: np.ndarray) -> EstimadorTabular:
        """Entrena con lo que devuelve ``preparar``."""
        categorica = [False] * len(self.numericas) + [True] * len(self.categoricas)
        self.estimador = estimadores.crear(
            self.algoritmo,
            categorica,
            self.semilla,
            clasificacion=self.tipo == "clasificacion",
            parametros=self.parametros,
        )
        self.estimador.fit(X, objetivo, None)
        self.filas = len(X)
        return self

    def _predecir_matriz(self, X: np.ndarray) -> np.ndarray:
        salida = self.estimador.predict(X)
        if self.transformacion == "log1p" and self.tipo == "regresion":
            salida = np.expm1(salida)
        return np.maximum(salida, 0) if self.no_negativo else salida

    def predecir(self, df: pd.DataFrame) -> pd.DataFrame:
        """Una fila por caso: entidad, fecha, horizonte (0) y predicción."""
        if self.estimador is None:
            raise ErrorModelo("El modelo todavía no se ha entrenado.")
        if df.empty:
            raise ErrorDatos(
                "No hay ninguna fila que predecir.",
                "Falta un período completo en la base: compruébalo con mlsas datos perfil.",
            )
        salida = df[[*self.d.entidad, self.d.fecha]].reset_index(drop=True)
        salida["horizonte"] = 0
        salida["prediccion"] = self._predecir_matriz(self.matriz(df))
        if self.bandas:
            tope = np.array([b[0] for b in self.bandas[:-1]])
            tramo = np.searchsorted(tope, salida["prediccion"].to_numpy(), side="right")
            abajo = np.array([b[1] for b in self.bandas])[tramo]
            arriba = np.array([b[2] for b in self.bandas])[tramo]
            salida["bajo"] = salida["prediccion"] + np.minimum(abajo, 0)
            salida["alto"] = salida["prediccion"] + np.maximum(arriba, 0)
            if self.no_negativo:
                salida["bajo"] = salida["bajo"].clip(lower=0)
        return salida

    def aprender_bandas(self, evaluado: pd.DataFrame, cobertura: float = 0.80) -> None:
        """Rango probable en regresión, medido con los errores de validación.

        El error suele crecer con el tamaño de la predicción, así que se mide por tramos.
        """
        self.bandas = []
        limpio = evaluado.dropna(subset=["real", "prediccion"])
        if self.tipo != "regresion" or len(limpio) < 100:
            return
        cola = (1 - cobertura) / 2
        bordes = np.unique(limpio["prediccion"].quantile([0.2, 0.4, 0.6, 0.8]))
        tramo = np.searchsorted(bordes, limpio["prediccion"].to_numpy(), side="right")
        error = (limpio["real"] - limpio["prediccion"]).to_numpy()
        for i in range(len(bordes) + 1):
            propios = error[tramo == i]
            propios = propios if len(propios) >= 20 else error
            tope = float(bordes[i]) if i < len(bordes) else float("inf")
            self.bandas.append(
                (tope, float(np.quantile(propios, cola)), float(np.quantile(propios, 1 - cola)))
            )

    def importancia(self, df: pd.DataFrame, metrica: str) -> dict[str, float]:
        """Cuánto empeora la métrica al desordenar cada variable."""
        df = df[df[self.d.objetivo].notna()]
        if len(df) < 20:
            return {}
        if len(df) > 20_000:
            df = df.sample(20_000, random_state=self.semilla)
        y = df[self.d.objetivo].to_numpy(dtype=float)
        X = self.matriz(df)
        base = metricas.calcular(y, self._predecir_matriz(X), [metrica])[metrica]
        signo = 1 if metrica in metricas.MENOR_ES_MEJOR else -1
        azar = np.random.default_rng(self.semilla)
        salida = {}
        for i, columna in enumerate(self.columnas):
            movida = X.copy()
            movida[:, i] = X[azar.permutation(len(X)), i]
            nuevo = metricas.calcular(y, self._predecir_matriz(movida), [metrica])[metrica]
            salida[columna] = float(signo * (nuevo - base))
        return dict(sorted(salida.items(), key=lambda kv: -kv[1]))


def linea_base(
    d: Datos,
    entrenamiento: pd.DataFrame,
    df: pd.DataFrame,
    metodo: str,
    columna: str = "",
    ordena: bool = False,
) -> pd.DataFrame:
    """Lo que se estimaría sin modelo, con el formato de :meth:`EstimadorTabular.predecir`."""
    salida = df[[*d.entidad, d.fecha]].reset_index(drop=True)
    salida["horizonte"] = 0
    y = entrenamiento[d.objetivo].dropna()
    if metodo == "columna":
        if columna not in df:
            raise ErrorDatos(f"La línea base usa la columna '{columna}', que no viene en la base.")
        propia = numeros(df[columna]).to_numpy(dtype=float)
        # Suele faltar en los casos nuevos, que son los difíciles. Con un promedio ahí, se mide en
        # los mismos casos que el modelo. Si la columna sólo ordena (meses sin uso), tiene que ser
        # el suyo: el del objetivo está en otra escala y los mandaría a todos al final de la lista.
        relleno = numeros(entrenamiento[columna]).mean() if ordena else math.nan
        salida["sin_dato"] = ~np.isfinite(propia)
        salida["prediccion"] = np.where(
            salida["sin_dato"], relleno if math.isfinite(relleno) else y.mean(), propia
        )
    elif metodo == "mediana":
        salida["prediccion"] = float(y.median())
    elif metodo in ("media", "tasa"):
        salida["prediccion"] = float(y.mean())
    else:
        raise ErrorModelo(f"Línea base desconocida: {metodo}")
    return salida
