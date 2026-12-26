"""Proyectos pequeños, con datos inventados, para probar el recorrido completo sin SAS."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from mlsas import config

SEMANAS = 80
MESES = 14


def _escribir(raiz: Path, contenido: dict, tablas: dict[tuple[str, str], pd.DataFrame]) -> None:
    raiz.mkdir(parents=True, exist_ok=True)
    (raiz / "proyecto.yaml").write_text(
        yaml.safe_dump(contenido, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    for (conjunto, corte), df in tablas.items():
        guardar_base(raiz, conjunto, corte, df)


def guardar_base(raiz: Path, conjunto: str, corte: str, df: pd.DataFrame) -> None:
    """Deja una extracción como la dejaría ``mlsas extraer``."""
    carpeta = raiz / "datos" / "crudo" / conjunto / corte
    carpeta.mkdir(parents=True, exist_ok=True)
    df.to_parquet(carpeta / "base.parquet", index=False)
    (carpeta / "manifiesto.json").write_text(
        json.dumps({"conjunto": conjunto, "corte": corte, "filas": len(df)}), encoding="utf-8"
    )


def datos_demanda(semanas: int = SEMANAS, series: int = 12, semilla: int = 0) -> pd.DataFrame:
    """Ventas semanales con estacionalidad corta, promociones y ruido."""
    azar = np.random.default_rng(semilla)
    fechas = pd.date_range("2024-01-01", periods=semanas, freq="7D")
    filas = []
    for s in range(series):
        nivel = np.exp(azar.normal(3.6, 0.6))
        promo = (azar.random(semanas) < 0.15).astype(float)
        ola = 1 + 0.35 * np.sin(2 * np.pi * (np.arange(semanas) / 8 + s / series))
        ventas = azar.poisson(nivel * ola * (1 + 0.5 * promo))
        for t in range(semanas):
            filas.append(
                (fechas[t], f"P{s // 3:02d}", f"B{s % 3}", float(ventas[t]), promo[t], "NS"[s % 2])
            )
    columnas = ["SEMANA", "PRODUCTO", "BODEGA", "UNIDADES", "PROMO", "ZONA"]
    return pd.DataFrame(filas, columns=columnas)


def datos_clientes(meses: int = MESES, clientes: int = 160, semilla: int = 0) -> pd.DataFrame:
    """Un cliente por mes; cancela más quien usa menos y quien se queja."""
    azar = np.random.default_rng(semilla)
    fechas = pd.date_range("2024-01-01", periods=meses, freq="MS")
    filas = []
    for c in range(clientes):
        uso = azar.normal(20, 6)
        for fecha in fechas:
            uso_mes = max(0.0, uso + azar.normal(0, 3))
            quejas = float(azar.poisson(0.4))
            plan = "ABC"[c % 3]
            logit = -1.0 - 0.16 * (uso_mes - 20) + 0.9 * quejas + 0.5 * (plan == "C")
            cancela = float(azar.random() < 1 / (1 + np.exp(-logit)))
            gasto = 50 + 4 * uso_mes + 25 * (plan == "A") - 6 * quejas + azar.normal(0, 6)
            filas.append((fecha, c + 1, uso_mes, quejas, plan, cancela, gasto))
    columnas = ["MES", "CLIENTE", "USO", "QUEJAS", "PLAN", "CANCELA", "GASTO"]
    return pd.DataFrame(filas, columns=columnas)


def _yaml_demanda() -> dict:
    return {
        "caso": {"nombre": "demanda-prueba", "tipo": "pronostico", "decision": "cuánto comprar"},
        "datos": {
            "entidad": ["producto", "bodega"],
            "fecha": "semana",
            "frecuencia": "semanal",
            "objetivo": "unidades",
            "unidad": "unidades",
            "categoricas": ["zona"],
        },
        "sas": {
            "libreria_trabajo": "TRABAJO",
            "historia": 80,
            "conjuntos": {"historia": {"carpeta": "sas/historia"}},
        },
        "validacion": {"esquema": "origen_movil", "horizonte": 4, "cortes": 2, "prueba": 1},
        "metrica": {"principal": "wape", "aceptable": 0.35, "alerta": 0.45},
        "linea_base": {"metodo": "ultimo", "periodo": 8},
        "modelo": {"candidatos": ["lineal", "hgb"]},
    }


def _yaml_clientes(tipo: str) -> dict:
    clasifica = tipo == "clasificacion"
    return {
        "caso": {"nombre": f"clientes-{tipo}", "tipo": tipo, "decision": "a quién llamar"},
        "datos": {
            "entidad": ["cliente"],
            "fecha": "mes",
            "frecuencia": "mensual",
            "objetivo": "cancela" if clasifica else "gasto",
            "categoricas": ["plan"],
            "excluir": ["gasto"] if clasifica else ["cancela"],
            "maduracion": 1 if clasifica else 0,
        },
        "sas": {
            "libreria_trabajo": "TRABAJO",
            "historia": 14,
            "conjuntos": {"historia": {"carpeta": "sas/historia"}},
        },
        "validacion": {"esquema": "fuera_de_tiempo", "cortes": 2, "prueba": 1},
        "metrica": {"principal": "auc", "aceptable": 0.6, "alerta": 0.55}
        if clasifica
        else {"principal": "mae", "aceptable": 12, "alerta": 15},
        "linea_base": {"metodo": "tasa" if clasifica else "mediana"},
        "modelo": {"candidatos": ["lineal", "hgb"]},
    }


@pytest.fixture(scope="session")
def _modelos_de_proyecto(tmp_path_factory) -> dict[str, Path]:
    base = tmp_path_factory.mktemp("proyectos")
    df = datos_demanda()
    _escribir(base / "pronostico", _yaml_demanda(), {("historia", "2025-07-07"): df})
    clientes = datos_clientes()
    for tipo in ("clasificacion", "regresion"):
        _escribir(base / tipo, _yaml_clientes(tipo), {("historia", "2025-02"): clientes})
    return {x.name: x for x in base.iterdir()}


@pytest.fixture
def crear_proyecto(_modelos_de_proyecto, tmp_path):
    """``crear_proyecto("pronostico")`` devuelve un proyecto nuevo, listo para entrenar."""

    def crear(tipo: str, nombre: str = "", **cambios: dict) -> config.Proyecto:
        destino = tmp_path / (nombre or tipo)
        shutil.copytree(_modelos_de_proyecto[tipo], destino)
        ruta = destino / "proyecto.yaml"
        contenido = yaml.safe_load(ruta.read_text(encoding="utf-8"))
        for seccion, valores in cambios.items():
            contenido.setdefault(seccion, {}).update(valores)
        ruta.write_text(yaml.safe_dump(contenido, allow_unicode=True), encoding="utf-8")
        return config.cargar(destino)

    return crear
