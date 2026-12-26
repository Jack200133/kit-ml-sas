"""Proyectos pequeños, con datos inventados, para probar el recorrido completo sin SAS."""

from __future__ import annotations

import json
import os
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


# --- proyectos con un modelo en producción --------------------------------------------------

CORTES = {
    "pronostico": ["2025-07-07", "2025-08-04", "2025-09-01"],
    "regresion": ["2025-02", "2025-04", "2025-06"],
    "clasificacion": ["2025-02", "2025-04", "2025-06"],
}


@pytest.fixture(scope="session")
def _aprobados(tmp_path_factory) -> dict[str, Path]:
    from mlsas import entrenamiento, promocion

    base = tmp_path_factory.mktemp("aprobados")
    for tipo, cortes in CORTES.items():
        if tipo == "pronostico":
            contenido, todo, fecha = _yaml_demanda(), datos_demanda(semanas=90), "SEMANA"
        else:
            contenido, todo, fecha = _yaml_clientes(tipo), datos_clientes(meses=18), "MES"
        contenido["modelo"]["candidatos"] = ["lineal"]
        dias = [pd.Timestamp(c if tipo == "pronostico" else f"{c}-01") for c in cortes]
        _escribir(
            base / tipo,
            contenido,
            {("historia", c): todo[todo[fecha] <= d] for c, d in zip(cortes, dias, strict=True)},
        )
        p = config.cargar(base / tipo)
        r = entrenamiento.entrenar(p, p.periodo(cortes[0]))
        promocion.promover(p, r.version, "Ana Prueba", "prueba")
    return {x.name: x for x in base.iterdir()}


@pytest.fixture
def con_modelo(_aprobados, tmp_path, monkeypatch):
    """``con_modelo("regresion")``: proyecto con un modelo aprobado y datos de :data:`CORTES`."""
    for variable in list(os.environ):
        if variable.startswith(("AVISO_", "SMTP_", "SAS_", "MLSAS_TRABAJO", "GITHUB_STEP")):
            monkeypatch.delenv(variable)

    def crear(tipo: str = "regresion", nombre: str = "", **cambios: dict) -> config.Proyecto:
        destino = tmp_path / (nombre or f"{tipo} aprobado")
        shutil.copytree(_aprobados[tipo], destino)
        ruta = destino / "proyecto.yaml"
        contenido = yaml.safe_load(ruta.read_text(encoding="utf-8"))
        for seccion, valores in cambios.items():
            contenido.setdefault(seccion, {}).update(valores)
        ruta.write_text(yaml.safe_dump(contenido, allow_unicode=True), encoding="utf-8")
        return config.cargar(destino)

    return crear


@pytest.fixture
def con_dos_conjuntos(con_modelo):
    """Regresión que predice con otra base: sólo el último mes, y sin el objetivo."""
    p = con_modelo(
        "regresion",
        sas={
            "prediccion": "actual",
            "conjuntos": {
                "historia": {"carpeta": "sas/historia"},
                "actual": {"carpeta": "sas/actual", "con_objetivo": False},
            },
        },
    )
    for origen in p.ruta("datos/crudo/historia").iterdir():
        df = pd.read_parquet(origen / "base.parquet")
        destino = p.ruta("datos/crudo/actual", origen.name)
        destino.mkdir(parents=True)
        df[df["MES"] == df["MES"].max()].drop(columns="GASTO").to_parquet(destino / "base.parquet")
    return p


@pytest.fixture
def sas_falso(monkeypatch):
    """Cambia la extracción, la publicación y la sesión de SAS por unas que sólo anotan.

    Devuelve un objeto con ``llamadas``, ``abiertas`` y ``fallas``: poner una excepción en
    ``fallas["extraer"]`` (o ``abrir``, ``publicar``, ``cerrar``) hace que ese paso la lance.
    """
    from types import SimpleNamespace

    from mlsas import extraccion
    from mlsas.sas import sesion

    s = SimpleNamespace(llamadas=[], abiertas=0, fallas={})

    def anotar(paso: str) -> None:
        s.llamadas.append(paso)
        if paso in s.fallas:
            raise s.fallas[paso]

    class Falsa:
        metodo = "falso"

        def cerrar(self) -> None:
            s.abiertas -= 1
            anotar("cerrar")

    def abrir(p=None):
        anotar("abrir")
        s.abiertas += 1
        return Falsa()

    def publicar(p, df, corte, sesion):
        anotar("publicar")
        return {"tabla": p.produccion.tabla_sas, "corte": str(corte), "filas": len(df)}

    monkeypatch.setattr(sesion, "abrir", abrir)
    monkeypatch.setattr(extraccion, "extraer", lambda *a, **k: anotar("extraer"))
    monkeypatch.setattr(extraccion, "publicar", publicar)
    return s


@pytest.fixture(scope="session")
def _modelo_chico(_modelos_de_proyecto):
    from mlsas import datos
    from mlsas.modelo import Receta

    p = config.cargar(_modelos_de_proyecto["regresion"])
    base = datos.cargar(p, "historia")
    receta = Receta.desde_proyecto(p, "lineal")
    return receta.entrenar(receta.preparar(base.df), base.corte)


@pytest.fixture
def guardar_candidato(_modelo_chico):
    """``guardar_candidato(p, "v1")`` deja un candidato de regresión de verdad, sin entrenar."""
    from dataclasses import replace

    def guardar(p: config.Proyecto, version: str, veredicto: str = "apto", mejor_que: str = ""):
        carpeta = p.ruta("modelos", "candidatos", version)
        metrica = {"nombre": "mae", "valor": 4.8, "linea_base": 23.4}
        replace(_modelo_chico, version=version).guardar(
            carpeta, {"veredicto": veredicto, "metrica": metrica}
        )
        if mejor_que:
            comparar_con(p, version, mejor_que)
        return carpeta

    return guardar


def comparar_con(p: config.Proyecto, version: str, actual: str, veredicto="cambiar") -> None:
    """Deja escrita una comparación, como la dejaría ``mlsas comparar``."""
    carpeta = p.carpeta_reporte("comparacion", version)
    carpeta.mkdir(parents=True, exist_ok=True)
    contenido = {
        "campeon": {"version": actual},
        "retador": {"version": version},
        "recomendacion": veredicto,
    }
    (carpeta / "comparacion.json").write_text(json.dumps(contenido), encoding="utf-8")
