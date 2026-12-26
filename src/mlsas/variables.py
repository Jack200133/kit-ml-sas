"""Ejecuta ``src/variables.py`` del proyecto y comprueba que no mire el futuro.

El archivo del proyecto define una función::

    def construir(df, contexto):
        df["precio_relativo"] = df["precio"] / df.groupby("producto")["precio"].transform(...)
        return df

El modelo guardado lleva una copia de ese texto. Al predecir se usa la copia, no el archivo:
si alguien edita las variables después, el modelo aprobado sigue calculando lo mismo.
"""

from __future__ import annotations

import re
import traceback
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from .config import Datos, Proyecto
from .datos import texto_clave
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
    except Exception as error:
        raise _explicar_falla(error, codigo) from error
    if not isinstance(salida, pd.DataFrame):
        raise ErrorDatos("construir() debe devolver la tabla (return df).")
    salida.columns = [str(c).strip().lower() for c in salida.columns]
    if salida.columns.duplicated().any():
        repetidas = sorted(set(salida.columns[salida.columns.duplicated()]))
        raise ErrorDatos(
            f"construir() deja columnas repetidas: {', '.join(repetidas)}.",
            "Las mayúsculas no cuentan. Suele venir de un merge o un concat: cambia el nombre.",
        )
    faltan = [c for c in df.columns if c in {*llave, d.objetivo} and c not in salida]
    if faltan:
        raise ErrorDatos(f"construir() quitó las columnas {', '.join(faltan)}.")
    if len(salida) != len(df):
        raise ErrorDatos(
            f"construir() cambió el número de filas: de {len(df):,} a {len(salida):,}.",
            "Un merge con llaves repetidas multiplica filas: usa validate='m:1'.",
        )
    salida.index = pd.RangeIndex(len(salida))
    salida = salida.sort_values(llave, kind="stable", ignore_index=True)
    # Sólo lo que se compara: otra copia de una base grande puede no caber en la memoria.
    original = df[[c for c in df.columns if c in {*llave, d.objetivo}]]
    original = original.sort_values(llave, kind="stable", ignore_index=True)
    if not salida[llave].equals(original[llave]):
        raise ErrorDatos("construir() cambió los valores de la llave.")
    if d.objetivo in df and not _iguales(salida[d.objetivo], original[d.objetivo]):
        raise ErrorDatos(
            f"construir() cambió la columna objetivo '{d.objetivo}'.",
            "El error se mediría contra un valor inventado. Si hay que corregirla, hazlo en SAS.",
        )
    for columna in salida.columns:
        if pd.api.types.is_bool_dtype(salida[columna]):
            salida[columna] = salida[columna].astype(float)
        elif pd.api.types.is_numeric_dtype(salida[columna]) and columna not in llave:
            salida[columna] = salida[columna].replace([np.inf, -np.inf], np.nan).astype(float)
    return salida


def _explicar_falla(error: Exception, codigo: str) -> ErrorDatos:
    """Dice dónde falló ``construir`` sin repetir el texto del error, que puede traer un dato."""
    if isinstance(error, KeyError):
        # También falla así buscar un valor en un diccionario: sólo se nombra lo que está escrito
        # en el código.
        nombres = [f"'{n}'" for n in re.findall(r"'([^']+)'", str(error)) if n in codigo]
        if nombres:
            return ErrorDatos(
                f"src/variables.py usa la columna {', '.join(nombres)}, que no está en la base.",
                "Si SAS ya no la trae, agrégala en el último paso o quítala de src/variables.py. "
                "Si es el objetivo: al predecir no existe, y una variable no puede depender de él.",
            )
    lineas = [
        x.lineno
        for x in traceback.extract_tb(error.__traceback__)
        if x.filename == "src/variables.py" and x.lineno
    ]
    donde = f" en la línea {lineas[-1]}: {codigo.splitlines()[lineas[-1] - 1].strip()}"
    return ErrorDatos(
        f"src/variables.py falló ({type(error).__name__}){donde if lineas else ''}",
        "El detalle puede traer datos y no se muestra. Para verlo en tu pantalla, repite el "
        "comando con MLSAS_DEPURAR=1.",
    )


def buscar_fuga(
    codigo: str, d: Datos, df: pd.DataFrame, tipo: str, completa: pd.DataFrame | None = None
) -> list[Hallazgo]:
    """Tres pruebas que delatan variables imposibles de calcular a tiempo.

    1. *Truncar*: se borra el futuro y se recalcula, en varias fechas. Si el valor de una variable
       en el pasado cambia, esa variable estaba mirando adelante.
    2. *Sin objetivo* (regresión y clasificación): se calcula sin la columna objetivo, como
       ocurrirá al predecir.
    3. *Futuro tapado* (pronóstico): una columna declarada en ``conocidas_futuro`` no puede
       cambiar cuando se vacían los datos que en esa fecha todavía no existen.

    ``completa`` es la base con sus variables, si ya se calculó.
    """
    hallazgos: list[Hallazgo] = []
    if completa is None:
        completa = aplicar(codigo, d, df)
    llave = [*d.entidad, d.fecha]
    fechas = np.sort(df[d.fecha].dropna().unique())
    if len(fechas) >= 4:
        permitidas = {*llave, d.objetivo}
        if tipo == "pronostico":
            permitidas |= {*d.conocidas_futuro}
        culpables: dict[str, None] = {}
        for limite in _limites(d, df, fechas):
            parcial = aplicar(codigo, d, df[df[d.fecha] <= limite].reset_index(drop=True))
            antes = completa[completa[d.fecha] <= limite].reset_index(drop=True)
            for columna in (c for c in completa.columns if c not in permitidas):
                if columna not in parcial or not _iguales(antes[columna], parcial[columna]):
                    culpables[columna] = None
        hallazgos += [
            Hallazgo(
                "error",
                columna,
                "cambia cuando se borran los períodos posteriores: usa información futura",
                "Calcúlala sólo con filas anteriores (shift o rolling por entidad).",
            )
            for columna in culpables
        ]
        if tipo == "pronostico" and d.conocidas_futuro:
            hallazgos += _futuro_tapado(codigo, d, df, completa, fechas[int(len(fechas) * 0.7)])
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


def _limites(d: Datos, df: pd.DataFrame, fechas: np.ndarray) -> list[Any]:
    """Dónde cortar. Un solo corte no ve un máximo que ya había ocurrido antes, ni un relleno
    hacia atrás si justo ahí no falta nada: por eso son varios y uno cae en el último vacío."""
    limites = {fechas[int(len(fechas) * parte)] for parte in (0.3, 0.7, 0.9)}
    propias = [c for c in df.columns if c != d.objetivo]
    con_vacios = df.loc[df[propias].isna().any(axis=1), d.fecha]
    con_vacios = con_vacios[con_vacios < fechas[-1]]
    if len(con_vacios):
        limites.add(con_vacios.max().to_datetime64())
    return sorted(limites)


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


def _auc(x: pd.Series, y: pd.Series) -> float:
    """Qué tan bien ordena ``x`` a los dos grupos, en el sentido que sea; 0.5 si no se sabe."""
    from sklearn.metrics import roc_auc_score

    usar = x.notna() & y.notna()
    if usar.sum() < 50 or x[usar].nunique() < 2 or y[usar].nunique() < 2:
        return 0.5
    valor = float(roc_auc_score(y[usar], x[usar]))
    return max(valor, 1 - valor)


def _promedio_por_categoria(x: pd.Series, y: pd.Series) -> pd.Series:
    """Cada categoría vale el promedio de su objetivo; las muy chicas, el promedio general."""
    clave = texto_clave(x)
    grupos = y.groupby(clave).agg(["mean", "count"])
    return clave.map(grupos["mean"].where(grupos["count"] >= 20)).astype(float).fillna(y.mean())


def sospechosas(df: pd.DataFrame, y: pd.Series, columnas: list[str], tipo: str) -> list[Hallazgo]:
    """Variables que por sí solas casi adivinan el objetivo. Suelen ser fuga."""
    salida = []
    for columna in columnas:
        x = df[columna]
        if not pd.api.types.is_numeric_dtype(x):
            x = _promedio_por_categoria(x, y)
        if tipo == "clasificacion":
            # Que falte el dato también delata: una fecha de baja sólo la tiene quien se fue.
            fuerza = max(_auc(x.isna().astype(float), y), _auc(x, y))
            raro, texto = fuerza > 0.97, f"ella sola tiene AUC {fuerza:.3f}"
        else:
            usar = x.notna() & y.notna()
            if usar.sum() < 50 or x[usar].nunique() < 2:
                continue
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
