"""Pruebas de este proyecto. No necesitan SAS: corren en tu computadora y en cada pull request.

    python -m pytest

Una prueba se salta, y dice por qué, cuando todavía no hay qué probar.
"""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mlsas import campeon, config, datos, extraccion, variables
from mlsas.errores import ErrorDatos
from mlsas.periodos import Periodo

RAIZ = Path(__file__).resolve().parent.parent

# Si src/variables.py usa columnas que no se nombran en proyecto.yaml, escríbelas aquí con un valor
# de ejemplo inventado. Así se puede probar donde no están los datos: {"precio": 12.5, "plan": "A"}
COLUMNAS: dict[str, float | str] = {}


@pytest.fixture(scope="module")
def proyecto() -> config.Proyecto:
    return config.cargar(RAIZ)


def _programas(p: config.Proyecto, conjunto: str) -> bool:
    carpeta = p.ruta(p.conjunto(conjunto).carpeta)
    return any(x.suffix.lower() == ".sas" for x in carpeta.glob("*"))


def _exigir_completo(p: config.Proyecto) -> None:
    """Falla si proyecto.yaml está mal; se salta si apenas se está llenando."""
    errores = [x for x in config.revisar(p) if x.gravedad == "error"]
    empezado = campeon.ruta(p).is_file() or any(_programas(p, c) for c in p.sas.conjuntos)
    if errores and not empezado:
        pytest.skip("proyecto.yaml todavía no está completo: mlsas caso dice qué falta")
    assert not errores, "\n" + "\n".join(str(x) for x in errores)


def test_proyecto_yaml(proyecto):
    _exigir_completo(proyecto)


def test_programas_sas(proyecto):
    """Encabezados en orden, sin escribir fuera de la librería de trabajo ni fechas del sistema."""
    _exigir_completo(proyecto)
    con_programas = [c for c in proyecto.sas.conjuntos if _programas(proyecto, c)]
    if not con_programas:
        pytest.skip("todavía no hay programas en sas/")
    d = proyecto.datos
    corte = Periodo.desde_fecha(date(2025, 1, 6), d.frecuencia, d.inicio_semana)
    for conjunto in con_programas:
        extraccion.extraer(proyecto, conjunto, corte, solo_revisar=True)


def test_variables_no_usan_el_futuro(proyecto):
    """Cambia lo que pasó después de una fecha: lo calculado antes de esa fecha no debe moverse."""
    _exigir_completo(proyecto)
    codigo = variables.leer_codigo(proyecto)
    reales = datos.cortes_disponibles(proyecto, proyecto.sas.entrenamiento)
    df = _muestra(proyecto) if reales else _inventados(proyecto)
    try:
        fuga = variables.buscar_fuga(codigo, proyecto.datos, df, proyecto.tipo)
    except ErrorDatos as error:
        if reales or "usa la columna" not in error.mensaje:
            raise
        pytest.skip(f"{error.mensaje} Agrégala a COLUMNAS, al comienzo de {Path(__file__).name}")
    assert not fuga, "\n" + "\n".join(str(x) for x in fuga)


def test_modelo_en_produccion(proyecto):
    """El modelo aprobado abre con los paquetes instalados y es el mismo que se aprobó."""
    if campeon.leer(proyecto) is None:
        pytest.skip("todavía no hay un modelo aprobado")
    campeon.cargar(proyecto)


def test_nada_privado_en_git():
    try:
        r = subprocess.run(["git", "ls-files", "-z"], cwd=RAIZ, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("esta carpeta no está en git")
    privados = [
        x
        for x in r.stdout.decode("utf-8", "replace").split("\0")
        if x.startswith(("datos/", "reportes/", ".mlsas/"))
        or x.rsplit("/", 1)[-1] in (".env", ".authinfo", "_authinfo", "sascfg_personal.py")
        or x.lower().endswith(".egp")
    ]
    assert not privados, (
        f"git está guardando archivos privados: {', '.join(privados[:5])}. Sácalos con "
        "git rm --cached ARCHIVO. Si alguno tenía una clave, cámbiala: sigue en el historial."
    )


def _muestra(p: config.Proyecto) -> pd.DataFrame:
    """La base real, con 200 casos como máximo para que la prueba sea rápida."""
    df = datos.cargar(p, p.sas.entrenamiento).df
    casos = df[p.datos.entidad].drop_duplicates()
    return df.merge(casos.sample(min(200, len(casos)), random_state=0), on=p.datos.entidad)


def _inventados(p: config.Proyecto) -> pd.DataFrame:
    """Una base pequeña con las columnas de proyecto.yaml y valores al azar."""
    d, azar = p.datos, np.random.default_rng(0)
    inicio = Periodo.desde_fecha(date(2023, 1, 2), d.frecuencia, d.inicio_semana)
    fechas = [pd.Timestamp(inicio.mas(i).inicio) for i in range(30)]
    df = pd.DataFrame([(caso, f) for caso in ("A", "B", "C") for f in fechas]).set_axis(
        [d.entidad[0], d.fecha], axis=1
    )
    for columna in d.entidad[1:]:
        df[columna] = "X"
    n = len(df)
    for columna in d.categoricas:
        df[columna] = azar.choice(["A", "B"], n)
    for columna in d.conocidas_futuro:
        df[columna] = azar.integers(0, 2, n)
    clasifica = p.tipo == "clasificacion"
    df[d.objetivo] = azar.integers(0, 2, n) if clasifica else azar.gamma(2.0, 50.0, n)
    for columna, valor in COLUMNAS.items():
        df[columna] = valor if isinstance(valor, str) else valor * azar.uniform(0.5, 1.5, n)
    return datos.normalizar(d, df)
