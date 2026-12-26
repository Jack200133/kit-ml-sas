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
from .config import Datos, Proyecto
from .datos import exigir_valida
from .errores import ErrorDatos
from .modelo import Modelo, sha256
from .periodos import Periodo

ARCHIVO = "predicciones.parquet"
MANIFIESTO = "manifiesto.json"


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
    campeon.exigir_misma_fuente(ficha, base.simulada)
    exigir_valida(revisar_entrada(p, modelo, base), "predicción")
    preparada = modelo.receta.preparar(base.df)
    tabla = modelo.predecir(preparada, base.corte)
    problemas = tabla["prediccion"].isna().sum()
    if problemas:
        raise ErrorDatos(f"{problemas:,} predicciones quedaron vacías: no se guarda la salida.")
    if "vigente" in tabla:
        tabla = _solo_vigentes(modelo, tabla, preparada, base.corte, anotar)
    final = _dar_formato(p, modelo, tabla, base.corte, str(ficha["version"]))
    anotar(f"{len(final):,} predicciones para el corte {base.corte}.")
    return _guardar(p, final, base, ficha)


def _solo_vigentes(
    modelo: Modelo,
    tabla: pd.DataFrame,
    historia: pd.DataFrame,
    corte: Periodo,
    anotar: Callable[[str], None],
) -> pd.DataFrame:
    """Quita las series que no se pronostican (ver ``Panel.vigentes``) y dice cuántas y por qué."""
    d = modelo.receta.datos
    fuera = tabla.loc[~tabla["vigente"], d.entidad].drop_duplicates()
    pasado = historia[historia[d.fecha] <= pd.Timestamp(corte.inicio)]
    con_valor = pasado.loc[pasado[d.objetivo].notna(), d.entidad].drop_duplicates()
    se_fueron = len(fuera.merge(con_valor, on=d.entidad))
    regla = f"trae fila en {corte}"
    if d.vigencia:
        regla = f"tiene {d.objetivo} en los últimos {d.vigencia} períodos"
    elif d.frecuencia == "diaria":
        regla = f"trae fila en la semana que termina el {corte}"
    if se_fueron:
        anotar(f"Sólo se pronostica a quien {regla}: {se_fueron:,} de la historia quedan fuera.")
    if len(fuera) > se_fueron:
        anotar(
            f"{len(fuera) - se_fueron:,} nuevos todavía no tienen ningún valor de {d.objetivo}: "
            "no se pronostican."
        )
    tabla = tabla[tabla["vigente"]].drop(columns="vigente")
    if tabla.empty:
        raise ErrorDatos(
            f"Nadie {regla}: no hay a quién pronosticar.",
            "Revisa datos.vigencia en proyecto.yaml."
            if d.vigencia
            else "Con datos.rellenar: nada, la base lleva una fila por cada caso vigente, aunque "
            "su valor venga vacío.",
        )
    return tabla


def revisar_entrada(p: Proyecto, modelo: Modelo, base: datos.Base) -> list[salida.Hallazgo]:
    """Revisión de la base con las reglas de quien va a predecir, no de quien entrena.

    En regresión y clasificación el objetivo del corte actual todavía no existe, así que no se
    exige. En pronóstico sí: la historia es la entrada del modelo.
    """
    con_objetivo = p.conjunto(p.sas.prediccion).con_objetivo and p.es_pronostico
    return datos.validar(p.datos, base.df, p.tipo, base.corte, con_objetivo, en_marcha=True)


def _dar_formato(
    p: Proyecto, modelo: Modelo, tabla: pd.DataFrame, corte: Periodo, version: str
) -> pd.DataFrame:
    d = p.datos
    tabla = tabla.drop(columns=[c for c in ("escala",) if c in tabla]).copy()
    tabla = en_rango(d, tabla)
    if p.tipo == "clasificacion":
        orden = tabla["prediccion"].rank(method="first", ascending=False, pct=True)
        tabla["decil"] = np.ceil(orden * 10).clip(1, 10).astype(int)
    tabla.insert(0, "corte", pd.Timestamp(corte.inicio))
    tabla["modelo"] = version
    return tabla.reset_index(drop=True)


def en_rango(d: Datos, tabla: pd.DataFrame) -> pd.DataFrame:
    """Recorta las predicciones a ``objetivo_minimo`` y ``objetivo_maximo``."""
    columnas = [c for c in ("prediccion", "bajo", "alto") if c in tabla]
    recortadas = tabla[columnas].clip(d.objetivo_minimo, d.objetivo_maximo)
    return tabla.assign(**{c: recortadas[c] for c in columnas})


def _guardar(p: Proyecto, df: pd.DataFrame, base: datos.Base, ficha: dict[str, Any]) -> Salida:
    """Deja la carpeta del corte con una sola versión.

    Todo se escribe primero aparte, así un disco lleno no toca lo que ya estaba. El manifiesto se
    quita al empezar el cambio y se pone al final: si está, los demás archivos son los suyos.
    """
    carpeta = p.carpeta_salida(base.corte)
    carpeta.mkdir(parents=True, exist_ok=True)
    final, csv, indice = carpeta / ARCHIVO, carpeta / "predicciones.csv", carpeta / MANIFIESTO
    nuevo, nuevo_csv = carpeta / f"{ARCHIVO}.tmp", carpeta / "predicciones.csv.tmp"
    try:
        df.to_parquet(nuevo, index=False)
        manifiesto = {
            "caso": p.nombre,
            "corte": str(base.corte),
            "conjunto": base.conjunto,
            "datos_simulados": base.simulada,
            "modelo": ficha["version"],
            "modelo_sha256": ficha["sha256"],
            "entrenado_hasta": ficha.get("entrenado_hasta"),
            "filas": len(df),
            "casos": int(df[p.datos.entidad].drop_duplicates().shape[0]),
            "columnas": list(df.columns),
            "sha256": sha256(nuevo),
            "base_sha256": sha256(base.carpeta / "base.parquet"),
            "creado": datetime.now().isoformat(timespec="seconds"),
            "version_kit": __version__,
        }
        if p.produccion.publicar_csv:
            # utf-8-sig: sin esa marca, Excel en Windows muestra mal los acentos
            df.to_csv(nuevo_csv, index=False, encoding="utf-8-sig", date_format="%Y-%m-%d")
        # El CSV va primero: es el que alguien puede tener abierto en Excel, que impide cambiarlo.
        if p.produccion.publicar_csv:
            salida.insistir(lambda: os.replace(nuevo_csv, csv))
        else:
            salida.insistir(lambda: csv.unlink(missing_ok=True))
        salida.insistir(lambda: indice.unlink(missing_ok=True))
        salida.insistir(lambda: os.replace(nuevo, final))
        salida.volcar_json(manifiesto, indice)
    finally:
        nuevo.unlink(missing_ok=True)
        nuevo_csv.unlink(missing_ok=True)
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
    partes = []
    raiz = p.ruta("datos", "salida")
    for archivo in sorted(raiz.glob(f"*/{ARCHIVO}")) if raiz.is_dir() else []:
        ficha = salida.leer_json(archivo.parent / MANIFIESTO) or {}
        if ficha.get("modelo") != version or ficha.get("caso") != p.nombre:
            continue
        try:
            partes.append(pd.read_parquet(archivo))
        except (OSError, ValueError):  # un corte dañado no impide revisar los demás
            continue
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
