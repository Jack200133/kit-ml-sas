"""Usa el modelo en producción: valida los datos nuevos, predice y deja la salida lista.

La salida de un corte es siempre la misma carpeta (``datos/salida/<corte>/``) y se reemplaza
completa: repetir una corrida no duplica nada.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import __version__, campeon, datos, salida
from .config import Proyecto
from .datos import exigir_valida
from .errores import ErrorDatos
from .modelo import Modelo, sha256
from .periodos import Periodo

ARCHIVO = "predicciones.parquet"


@dataclass
class Salida:
    """Predicciones de un corte, ya escritas en disco."""

    corte: Periodo
    carpeta: Path
    df: pd.DataFrame
    manifiesto: dict[str, Any]


def predecir(
    p: Proyecto, corte: Periodo | None = None, anotar: Callable[[str], None] = lambda _: None
) -> Salida:
    """Predice con el campeón a partir de los datos del conjunto ``sas.prediccion``."""
    modelo, ficha = campeon.cargar(p)
    base = datos.cargar(p, p.sas.prediccion, corte)
    exigir_valida(revisar_entrada(p, modelo, base), "predicción")
    preparada = modelo.receta.preparar(base.df)
    tabla = modelo.predecir(preparada, base.corte)
    problemas = tabla["prediccion"].isna().sum()
    if problemas:
        raise ErrorDatos(f"{problemas:,} predicciones quedaron vacías: no se guarda la salida.")
    final = _dar_formato(p, modelo, tabla, base.corte, str(ficha["version"]))
    anotar(f"{len(final):,} predicciones para el corte {base.corte}.")
    return _guardar(p, final, base, ficha)


def revisar_entrada(p: Proyecto, modelo: Modelo, base: datos.Base) -> list[salida.Hallazgo]:
    """Revisión de la base con las reglas de quien va a predecir, no de quien entrena.

    En regresión y clasificación el objetivo del corte actual todavía no existe, así que no se
    exige. En pronóstico sí: la historia es la entrada del modelo.
    """
    con_objetivo = p.conjunto(p.sas.prediccion).con_objetivo and p.es_pronostico
    return datos.validar(p.datos, base.df, p.tipo, base.corte, con_objetivo)


def _dar_formato(
    p: Proyecto, modelo: Modelo, tabla: pd.DataFrame, corte: Periodo, version: str
) -> pd.DataFrame:
    d = p.datos
    tabla = tabla.drop(columns=[c for c in ("escala",) if c in tabla]).copy()
    if modelo.receta.es_pronostico and "con_historia" in tabla:
        # Una serie sin ninguna venta registrada no se pronostica: no hay de dónde.
        tabla = tabla[tabla["con_historia"]].drop(columns="con_historia")
    for limite, funcion in ((d.objetivo_minimo, np.maximum), (d.objetivo_maximo, np.minimum)):
        if limite is not None:
            for columna in (c for c in ("prediccion", "bajo", "alto") if c in tabla):
                tabla[columna] = funcion(tabla[columna], limite)
    if p.tipo == "clasificacion":
        orden = tabla["prediccion"].rank(method="first", ascending=False, pct=True)
        tabla["decil"] = np.ceil(orden * 10).clip(1, 10).astype(int)
    tabla.insert(0, "corte", pd.Timestamp(corte.inicio))
    tabla["modelo"] = version
    return tabla.reset_index(drop=True)


def _guardar(p: Proyecto, df: pd.DataFrame, base: datos.Base, ficha: dict[str, Any]) -> Salida:
    carpeta = p.carpeta_salida(base.corte)
    carpeta.mkdir(parents=True, exist_ok=True)
    temporal = carpeta / f"{ARCHIVO}.tmp"
    df.to_parquet(temporal, index=False)
    os.replace(temporal, carpeta / ARCHIVO)
    if p.produccion.publicar_csv:
        temporal = carpeta / "predicciones.csv.tmp"
        # utf-8-sig: sin esa marca, Excel en Windows muestra mal los acentos
        df.to_csv(temporal, index=False, encoding="utf-8-sig", date_format="%Y-%m-%d")
        os.replace(temporal, carpeta / "predicciones.csv")
    manifiesto = {
        "caso": p.nombre,
        "corte": str(base.corte),
        "conjunto": base.conjunto,
        "modelo": ficha["version"],
        "modelo_sha256": ficha["sha256"],
        "entrenado_hasta": ficha.get("entrenado_hasta"),
        "filas": len(df),
        "casos": int(df[p.datos.entidad].drop_duplicates().shape[0]),
        "columnas": list(df.columns),
        "sha256": sha256(carpeta / ARCHIVO),
        "base_sha256": sha256(base.carpeta / "base.parquet"),
        "creado": datetime.now().isoformat(timespec="seconds"),
        "version_kit": __version__,
    }
    salida.volcar_json(manifiesto, carpeta / "manifiesto.json")
    return Salida(base.corte, carpeta, df, manifiesto)


def resumen(p: Proyecto, s: Salida) -> dict[str, Any]:
    """Cifras agregadas de la salida, sin mostrar casos."""
    df = s.df
    valores = df["prediccion"]
    ficha: dict[str, Any] = {
        "corte": str(s.corte),
        "modelo": s.manifiesto["modelo"],
        "filas": len(df),
        "casos": s.manifiesto["casos"],
        "carpeta": s.carpeta,
    }
    if p.es_pronostico:
        por_fecha = df.groupby(p.datos.fecha)["prediccion"].sum()
        ficha["total_por_periodo"] = {
            str(datos.periodo_de(p.datos, f)): round(float(v), 2) for f, v in por_fecha.items()
        }
    else:
        ficha |= {
            "promedio": round(float(valores.mean()), 4),
            "mediana": round(float(valores.median()), 4),
            "p10": round(float(valores.quantile(0.10)), 4),
            "p90": round(float(valores.quantile(0.90)), 4),
        }
    return ficha


def leer_emitidas(p: Proyecto, version: str) -> pd.DataFrame:
    """Predicciones que ya se entregaron con ``version``, de todos los cortes guardados."""
    import json

    partes = []
    raiz = p.ruta("datos", "salida")
    for archivo in sorted(raiz.glob(f"*/{ARCHIVO}")) if raiz.is_dir() else []:
        ficha = archivo.parent / "manifiesto.json"
        if ficha.is_file():
            contenido = json.loads(ficha.read_text(encoding="utf-8"))
            if contenido.get("modelo") == version and contenido.get("caso") == p.nombre:
                partes.append(pd.read_parquet(archivo))
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
