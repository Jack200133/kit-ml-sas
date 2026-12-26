"""Ejecuta ``src/variables.py`` del proyecto y comprueba que no mire el futuro.

El archivo del proyecto define una función::

    def construir(df, contexto):
        df["precio_relativo"] = df["precio"] / df.groupby("producto")["precio"].transform(...)
        return df

El modelo guardado lleva una copia de ese texto. Al predecir se usa la copia, no el archivo:
si alguien edita las variables después, el modelo aprobado sigue calculando lo mismo.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from .config import Datos, Proyecto
from .errores import ErrorDatos
from .salida import Hallazgo

SIN_VARIABLES = '''"""Este proyecto no agrega variables propias."""


def construir(df, contexto):
    return df
'''


@dataclass(frozen=True)
class Contexto:
    """Lo que ``construir`` puede saber además de la tabla."""

    entidad: tuple[str, ...]
    fecha: str
    objetivo: str
    frecuencia: str

    @classmethod
    def desde(cls, d: Datos) -> Contexto:
        return cls(tuple(d.entidad), d.fecha, d.objetivo, d.frecuencia)


def leer_codigo(p: Proyecto) -> str:
    """Texto de ``src/variables.py``, o una función que no hace nada si no existe."""
    ruta = p.ruta(p.modelo.variables)
    return ruta.read_text(encoding="utf-8-sig") if ruta.is_file() else SIN_VARIABLES


def aplicar(codigo: str, d: Datos, df: pd.DataFrame) -> pd.DataFrame:
    """Corre ``construir`` y revisa que respete las filas, la llave y el objetivo."""
    espacio: dict[str, Any] = {"__name__": "variables_del_proyecto"}
    try:
        exec(compile(codigo, "src/variables.py", "exec"), espacio)  # código del propio proyecto
    except Exception as error:
        raise ErrorDatos(f"src/variables.py no se pudo cargar: {error}") from error
    construir = espacio.get("construir")
    if not callable(construir):
        raise ErrorDatos(
            "src/variables.py no define la función construir(df, contexto).",
            "Mira el ejemplo de la plantilla: mlsas nuevo crea uno.",
        )
    llave = [*d.entidad, d.fecha]
    try:
        salida = construir(df.copy(), Contexto.desde(d))
    except KeyError as error:
        raise ErrorDatos(
            f"src/variables.py usa la columna {error}, que no está en la base.",
            "Si es el objetivo: al predecir no existe, y una variable no puede depender de él.",
        ) from error
    except Exception as error:
        raise ErrorDatos(f"src/variables.py falló: {type(error).__name__}: {error}") from error
    if not isinstance(salida, pd.DataFrame):
        raise ErrorDatos("construir() debe devolver la tabla (return df).")
    faltan = [c for c in df.columns if c in llave and c not in salida]
    if faltan:
        raise ErrorDatos(f"construir() quitó las columnas de la llave: {', '.join(faltan)}.")
    if len(salida) != len(df):
        raise ErrorDatos(
            f"construir() cambió el número de filas: de {len(df):,} a {len(salida):,}.",
            "Un merge con llaves repetidas multiplica filas: usa validate='m:1'.",
        )
    salida = salida.sort_values(llave, kind="stable").reset_index(drop=True)
    if not salida[llave].equals(df.sort_values(llave, kind="stable").reset_index(drop=True)[llave]):
        raise ErrorDatos("construir() cambió los valores de la llave.")
    for columna in salida.columns:
        if pd.api.types.is_bool_dtype(salida[columna]):
            salida[columna] = salida[columna].astype(float)
        elif pd.api.types.is_numeric_dtype(salida[columna]) and columna not in llave:
            salida[columna] = salida[columna].replace([np.inf, -np.inf], np.nan).astype(float)
    return salida


def buscar_fuga(codigo: str, d: Datos, df: pd.DataFrame, tipo: str) -> list[Hallazgo]:
    """Tres pruebas que delatan variables imposibles de calcular a tiempo.

    1. *Truncar*: se borra el futuro y se recalcula. Si el valor de una variable en el pasado
       cambia, esa variable estaba mirando adelante.
    2. *Sin objetivo* (regresión y clasificación): se calcula sin la columna objetivo, como
       ocurrirá al predecir.
    3. *Futuro tapado* (pronóstico): una columna declarada en ``conocidas_futuro`` no puede
       cambiar cuando se vacían los datos que en esa fecha todavía no existen.
    """
    hallazgos: list[Hallazgo] = []
    completa = aplicar(codigo, d, df)
    llave = [*d.entidad, d.fecha]
    fechas = np.sort(df[d.fecha].dropna().unique())
    if len(fechas) >= 4:
        limite = fechas[int(len(fechas) * 0.7)]
        parcial = aplicar(codigo, d, df[df[d.fecha] <= limite].reset_index(drop=True))
        antes = completa[completa[d.fecha] <= limite].reset_index(drop=True)
        permitidas = {*llave, d.objetivo, *d.conocidas_futuro}
        for columna in (c for c in parcial.columns if c not in permitidas):
            if columna in antes and not _iguales(antes[columna], parcial[columna]):
                hallazgos.append(
                    Hallazgo(
                        "error",
                        columna,
                        "cambia cuando se borran los períodos posteriores: usa información futura",
                        "Calcúlala sólo con filas anteriores (shift o rolling por entidad).",
                    )
                )
        if tipo == "pronostico" and d.conocidas_futuro:
            hallazgos += _futuro_tapado(codigo, d, df, completa, limite)
    if tipo != "pronostico" and d.objetivo in df:
        try:
            ciega = aplicar(codigo, d, df.drop(columns=[d.objetivo]))
        except ErrorDatos as error:
            hallazgos.append(
                Hallazgo("error", "src/variables.py", f"no funciona sin el objetivo: {error}")
            )
        else:
            for columna in (c for c in completa.columns if c not in {*llave, d.objetivo}):
                if columna not in ciega or not _iguales(completa[columna], ciega[columna]):
                    hallazgos.append(Hallazgo("error", columna, "se calcula a partir del objetivo"))
    return hallazgos


def _futuro_tapado(
    codigo: str, d: Datos, df: pd.DataFrame, completa: pd.DataFrame, limite: Any
) -> list[Hallazgo]:
    tapada = df.copy()
    futuras = tapada[d.fecha] > limite
    visibles = {*d.entidad, d.fecha, *d.categoricas, *d.conocidas_futuro}
    for columna in (c for c in df.columns if c not in visibles):
        tapada[columna] = tapada[columna].mask(futuras)
    recalculada = aplicar(codigo, d, tapada)
    return [
        Hallazgo(
            "error",
            columna,
            "está en conocidas_futuro, pero se calcula con datos que aún no existen",
            "Quítala de datos.conocidas_futuro o calcúlala sólo con lo que ya se sabe.",
        )
        for columna in d.conocidas_futuro
        if columna in completa and not _iguales(completa[columna], recalculada[columna])
    ]


def _iguales(a: pd.Series, b: pd.Series) -> bool:
    if pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b):
        return bool(
            np.allclose(a.to_numpy(float), b.to_numpy(float), rtol=1e-6, atol=1e-9, equal_nan=True)
        )
    return bool((a.astype("string").fillna("") == b.astype("string").fillna("")).all())


def sospechosas(df: pd.DataFrame, y: pd.Series, numericas: list[str], tipo: str) -> list[Hallazgo]:
    """Variables que por sí solas casi adivinan el objetivo. Suelen ser fuga."""
    salida = []
    for columna in numericas:
        x = df[columna]
        usar = x.notna() & y.notna()
        if usar.sum() < 50 or x[usar].nunique() < 2:
            continue
        if tipo == "clasificacion":
            if y[usar].nunique() < 2:
                continue
            from sklearn.metrics import roc_auc_score

            fuerza = float(roc_auc_score(y[usar], x[usar]))
            fuerza = max(fuerza, 1 - fuerza)
            raro, texto = fuerza > 0.97, f"ella sola tiene AUC {fuerza:.3f}"
        else:
            fuerza = abs(float(x[usar].corr(y[usar], method="spearman")))
            raro, texto = fuerza > 0.97, f"correlación {fuerza:.3f} con el objetivo"
        if raro:
            salida.append(
                Hallazgo(
                    "aviso",
                    columna,
                    f"{texto}: puede ser fuga",
                    "Confirma en qué momento se conoce. Si es después de predecir, exclúyela.",
                )
            )
    return salida
