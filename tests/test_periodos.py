"""Cortes y fechas: el mismo período siempre se llama igual y nada se lee por otro."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from mlsas.errores import ErrorConfiguracion, ErrorDatos
from mlsas.periodos import (
    Periodo,
    fecha_sas,
    normalizar_fechas,
    numero_sas,
    rango,
    siempre_cerrado,
)


def _fechas(valores, frecuencia="diaria", inicio="lunes") -> list[str | None]:
    serie = valores if isinstance(valores, pd.Series) else pd.Series(valores)
    salida = normalizar_fechas(serie, frecuencia, inicio)
    assert salida.dtype == "datetime64[ns]"
    return [None if pd.isna(x) else f"{x:%Y-%m-%d}" for x in salida]


@pytest.mark.parametrize(
    ("texto", "frecuencia", "inicio", "etiqueta"),
    [
        ("2026-01", "mensual", "lunes", "2026-01"),
        (202601, "mensual", "lunes", "2026-01"),
        ("2026/01/31", "mensual", "lunes", "2026-01"),
        (date(2026, 1, 7), "semanal", "lunes", "2026-01-05"),
        (20260107, "semanal", "lunes", "2026-01-05"),
        ("2026-01-07", "semanal", "domingo", "2026-01-04"),
        ("2026-W01", "semanal", "lunes", "2025-12-29"),
        ("2026W53", "semanal", "lunes", "2026-12-28"),
        ("2024-02-29", "diaria", "lunes", "2024-02-29"),
    ],
)
def test_desde_texto(texto, frecuencia, inicio, etiqueta):
    p = Periodo.desde_texto(texto, frecuencia, inicio)
    assert p.etiqueta == etiqueta
    assert Periodo.desde_texto(p.compacta, frecuencia, inicio) == p


@pytest.mark.parametrize(
    ("texto", "frecuencia"),
    [
        ("2026-1-1", "mensual"),  # sin separadores sería 202611: noviembre
        ("2026-1-2", "diaria"), ("2026-13", "mensual"), ("2026-02-30", "diaria"),
        ("31/01/2026", "diaria"), ("202601", "semanal"), ("2025-W53", "semanal"),
        ("", "mensual"), ("hoy", "diaria"), (None, "mensual"),
    ],
)  # fmt: skip
def test_un_corte_dudoso_se_rechaza(texto, frecuencia):
    with pytest.raises(ErrorConfiguracion, match="No entiendo el corte"):
        Periodo.desde_texto(texto, frecuencia)


@pytest.mark.parametrize(
    ("hoy", "frecuencia", "espera", "inicio", "esperado"),
    [
        (date(2026, 1, 5), "semanal", 0, "lunes", "2025-12-29"),  # lunes: ya cerró la anterior
        (date(2026, 1, 5), "semanal", 1, "lunes", "2025-12-22"),
        (date(2026, 1, 6), "semanal", 1, "lunes", "2025-12-29"),
        (date(2026, 1, 4), "semanal", 0, "lunes", "2025-12-22"),
        (date(2026, 1, 4), "semanal", 0, "domingo", "2025-12-28"),
        (date(2026, 1, 1), "mensual", 0, "lunes", "2025-12"),
        (date(2026, 1, 1), "mensual", 1, "lunes", "2025-11"),
        (date(2024, 3, 1), "diaria", 0, "lunes", "2024-02-29"),
        (date(2024, 3, 1), "diaria", 1, "lunes", "2024-02-28"),
    ],
)
def test_ultimo_cerrado(hoy, frecuencia, espera, inicio, esperado):
    assert Periodo.ultimo_cerrado(hoy, frecuencia, espera, inicio).etiqueta == esperado


def test_aritmetica():
    enero = Periodo.desde_texto("2024-01", "mensual")
    assert enero.mas(-1).etiqueta == "2023-12" and enero.mas(13).etiqueta == "2025-02"
    assert (enero.mas(1).fin, enero.mas(13).fin) == (date(2024, 2, 29), date(2025, 2, 28))
    semana = Periodo.desde_texto("2025-12-29", "semanal")
    assert (semana.fin, semana.aaaamm) == (date(2026, 1, 4), "202601")
    for p in (enero, semana, Periodo.desde_texto("2024-02-28", "diaria")):
        assert [p.distancia(p.mas(n)) for n in (-60, 0, 1, 60)] == [-60, 0, 1, 60]
        assert [x.etiqueta for x in rango(p, p.mas(2))] == [p.mas(i).etiqueta for i in range(3)]
    with pytest.raises(ErrorDatos):
        enero.distancia(semana)


def test_literales_de_sas():
    assert fecha_sas(date(2026, 1, 3)) == "'03JAN2026'd"
    assert (numero_sas(date(1960, 1, 1)), numero_sas(date(2024, 1, 1))) == (0, 23376)


def test_normalizar_acepta_las_formas_usuales():
    assert _fechas(["202601", " 2026-02 ", "2025/12"], "mensual") == [
        "2026-01-01", "2026-02-01", "2025-12-01",
    ]  # fmt: skip
    assert _fechas([202601.0, None], "mensual") == ["2026-01-01", None]
    mezcla = ["2026-01-31 23:59:00", "20260131T10", 20260131, Decimal("20260131.00"),
              date(2026, 1, 31), datetime(2026, 1, 31, 23, 59)]  # fmt: skip
    assert _fechas(pd.Series(mezcla, dtype=object)) == ["2026-01-31"] * 6
    con_zona = pd.Series(pd.to_datetime(["2026-01-31 23:30"])).dt.tz_localize("America/Bogota")
    assert _fechas(con_zona) == ["2026-01-31"]
    assert _fechas(pd.Series(pd.PeriodIndex(["2026-02"], freq="M")), "mensual") == ["2026-02-01"]
    assert _fechas(["2024-02-29", "2023-02-28"], "mensual") == ["2024-02-01", "2023-02-01"]


def test_normalizar_semanas_en_el_cambio_de_anio():
    dias = ["2025-12-28", "2025-12-29", "2026-01-01", "2026-01-04", "2026-01-05"]
    assert _fechas(dias, "semanal", "lunes") == [
        "2025-12-22", "2025-12-29", "2025-12-29", "2025-12-29", "2026-01-05",
    ]  # fmt: skip
    assert _fechas(dias, "semanal", "domingo") == [
        "2025-12-28", "2025-12-28", "2025-12-28", "2026-01-04", "2026-01-04",
    ]  # fmt: skip
    for dia in dias:
        for inicio in ("lunes", "domingo"):
            p = Periodo.desde_fecha(date.fromisoformat(dia), "semanal", inicio)
            assert _fechas([dia], "semanal", inicio) == [p.etiqueta]


def test_lo_que_no_se_entiende_queda_vacio_y_no_se_adivina():
    dudosas = ["2026-1-1", "2026-1-12", "31/01/2026", "01/12/2025", "31JAN2026", "24138", "x", ""]
    assert _fechas(dudosas) == [None] * len(dudosas)


@pytest.mark.parametrize("frecuencia", ["diaria", "semanal", "mensual"])
def test_la_fecha_sin_fin_de_sas_no_detiene_la_lectura(frecuencia):
    normal = _fechas(["2026-01-31"], frecuencia)[0]
    for valores in (
        ["2026-01-31", "9999-12-31"],
        pd.Series([date(2026, 1, 31), date(9999, 12, 31)], dtype=object),
        pd.Series(np.array(["2026-01-31", "9999-12-31"], dtype="datetime64[s]")),
    ):
        assert _fechas(valores, frecuencia) == [normal, None]


def test_un_domingo_en_que_siempre_se_cierra_no_es_un_atraso():
    dias = pd.Series(pd.date_range("2026-04-27", "2026-06-13"))  # de un lunes a un sábado
    sin_domingos = dias[dias.dt.day_of_week != 6]
    domingo = Periodo(date(2026, 6, 14), "diaria")
    assert siempre_cerrado(sin_domingos, domingo)
    assert not siempre_cerrado(dias, domingo)  # los otros domingos sí abrieron
    assert not siempre_cerrado(sin_domingos, domingo.mas(1))  # el lunes debía traer datos
    # Un feriado en viernes, o menos de cuatro semanas de historia: no se puede dar por cerrado.
    assert not siempre_cerrado(sin_domingos[sin_domingos < "2026-06-12"], domingo)
    assert not siempre_cerrado(sin_domingos[sin_domingos > "2026-05-18"], domingo)
    assert not siempre_cerrado(sin_domingos[:0], domingo)
    assert not siempre_cerrado(sin_domingos, Periodo(date(2026, 6, 15), "semanal"))
