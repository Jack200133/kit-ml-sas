"""El resumen de una columna: qué dice y, sobre todo, qué calla."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from mlsas.errores import ErrorSAS
from mlsas.sas.resumen import MAXIMO_DISTINTOS, resumir
from mlsas.sas.simulador import SesionSimulada


@pytest.fixture
def sesion(tmp_path):
    n = 1000
    zonas = ["NORTE"] * 600 + ["SUR"] * 380 + ["ESTE"] * 15 + ["OESTE"] * 5
    df = pd.DataFrame(
        {
            "FECHA": pd.date_range("2024-01-15", periods=n, freq="D"),
            "HORA": pd.date_range("2024-01-15 10:30", periods=n, freq="h"),
            "ZONA": zonas,
            "MONTO": np.arange(1, n + 1) * 1.234,
            "CLIENTE": [f"C{i % 60:03d}" for i in range(n)],  # 16 filas o más cada uno
            "TIPO": [1.0] * 700 + [2.0] * 300,
        }
    )
    df.loc[:199, "MONTO"] = np.nan
    with SesionSimulada(tmp_path / "s.sqlite", ["VENTAS"]) as s:
        s.subir(df, "VENTAS", "FACTURAS")
        yield s


def _subir(sesion, valores, nombre="T"):
    sesion.subir(pd.DataFrame({"V": valores, "X": 1.0}), "VENTAS", nombre)


def test_numero_sin_minimo_ni_maximo(sesion):
    r = resumir(sesion, "ventas", "facturas", "monto")
    assert r == {
        "tabla": "VENTAS.FACTURAS", "columna": "MONTO", "clase": "numero",
        "filas": "1,000", "vacios": "20%", "distintos": "800",
        "media": "740", "p10": "350", "p50": "740", "p90": "1,100",
    }  # fmt: skip


@pytest.mark.parametrize("columna, clase", [("FECHA", "fecha"), ("HORA", "fechahora")])
def test_fecha_dice_el_mes(sesion, columna, clase):
    r = resumir(sesion, "VENTAS", "FACTURAS", columna)
    assert (r["clase"], r["desde"]) == (clase, "2024-01")
    assert r["hasta"] == {"FECHA": "2026-10", "HORA": "2024-02"}[columna]


def test_oculta_el_grupo_chico_y_el_que_lo_delata(sesion):
    r = resumir(sesion, "VENTAS", "FACTURAS", "ZONA")
    # OESTE tiene 5: con ESTE a la vista se calcularía restando.
    assert [v["valor"] for v in r["valores"]] == ["NORTE", "SUR"]
    assert r["resto"] == "20"
    assert "ESTE" not in json.dumps(r)


def test_si_lo_oculto_suma_bastante_no_se_oculta_mas(sesion):
    _subir(sesion, ["A"] * 30 + ["B"] * 12 + ["C"] * 6 + ["D"] * 6)
    r = resumir(sesion, "VENTAS", "T", "V")
    assert [v["valor"] for v in r["valores"]] == ["A", "B"]
    assert r["resto"] == "12"


def test_los_vacios_no_se_pueden_deducir(sesion):
    _subir(sesion, ["A"] * 100 + ["B"] * 40 + [None] * 3)
    r = resumir(sesion, "VENTAS", "T", "V")
    assert r["vacios"] == "menos de 11 filas"
    assert [v["valor"] for v in r["valores"]] == ["A"]


def test_un_identificador_no_se_muestra_aunque_se_repita(sesion):
    r = resumir(sesion, "VENTAS", "FACTURAS", "CLIENTE")
    assert "valores" not in r and "identificador" in r["nota"]
    assert "C0" not in json.dumps(r)


@pytest.mark.parametrize("casos", [0, 1, 10])
def test_tabla_chica_no_dice_nada(sesion, casos):
    _subir(sesion, [5.5] * casos)
    r = resumir(sesion, "VENTAS", "T", "V")
    assert set(r) <= {"tabla", "columna", "clase", "filas", "vacios", "valores", "resto"}
    assert "5.5" not in json.dumps(r)


def test_pocos_datos_no_dan_percentiles_de_los_extremos(sesion):
    _subir(sesion, [float(i) for i in range(50)])
    r = resumir(sesion, "VENTAS", "T", "V")
    assert "p50" in r and "p10" not in r


def test_con_menos_de_22_no_hay_percentiles_y_con_pocas_filas_no_hay_conteo(sesion):
    _subir(sesion, [float(i) for i in range(21)])
    assert "p50" not in resumir(sesion, "VENTAS", "T", "V")
    _subir(sesion, [5.5] * 10)
    assert resumir(sesion, "VENTAS", "T", "V")["filas"] == "menos de 11"


def test_muestra_los_mas_frecuentes(sesion):
    _subir(sesion, [f"V{i:02d}" for i in range(20) for _ in range(11 + i)])
    r = resumir(sesion, "VENTAS", "T", "V")
    assert [v["valor"] for v in r["valores"]] == [f"V{i:02d}" for i in range(19, 7, -1)]


def test_por_grupo(sesion):
    r = resumir(sesion, "VENTAS", "FACTURAS", "MONTO", "zona")
    assert [g["valor"] for g in r["grupos"]] == ["NORTE", "SUR"]
    assert (r["grupos_ocultos"], r["resto"]) == (2, "20")
    assert r["grupos"][0]["vacios"] == "33%" and r["grupos"][0]["p50"] == "490"


def test_por_numero_y_por_fecha(sesion):
    r = resumir(sesion, "VENTAS", "FACTURAS", "MONTO", "TIPO")
    assert [g["valor"] for g in r["grupos"]] == ["1", "2"]
    meses = pd.to_datetime(["2024-01-31"] * 20 + ["2024-02-29"] * 20)
    df = pd.DataFrame({"CORTE": meses, "V": np.arange(40.0)})
    sesion.subir(df, "VENTAS", "MES")
    r = resumir(sesion, "VENTAS", "MES", "V", "CORTE")
    assert [g["valor"] for g in r["grupos"]] == ["2024-01-31", "2024-02-29"]


def test_por_con_vacios(sesion):
    df = pd.DataFrame({"Z": ["A"] * 20 + [None] * 20, "V": np.arange(40.0)})
    sesion.subir(df, "VENTAS", "T")
    r = resumir(sesion, "VENTAS", "T", "V", "Z")
    assert {g["valor"] for g in r["grupos"]} == {"A", "(vacío)"}


@pytest.mark.parametrize(
    "columna, por, texto",
    [
        ("MONTO", "CLIENTE", f"más de {MAXIMO_DISTINTOS}"),
        ("MONTO", "HORA", "horas"),
        ("ZONA", "zona", "distinta"),
        ("NO_EXISTE", None, "no tiene esa columna"),
        ("x; drop table t", None, "no tiene esa columna"),
        ("MONTO", "1 union select", "no tiene esa columna"),
    ],
)
def test_rechazos(sesion, columna, por, texto):
    with pytest.raises(ErrorSAS, match=texto):
        resumir(sesion, "VENTAS", "FACTURAS", columna, por)


@pytest.mark.parametrize("libreria, tabla", [("x;", "T"), ("VENTAS", "T(obs=5)"), ("", "")])
def test_nombres_que_no_son_nombres(sesion, libreria, tabla):
    with pytest.raises(ErrorSAS, match="no es un nombre"):
        resumir(sesion, libreria, tabla, "V")


class _ConMeans(SesionSimulada):
    """Como SAS de verdad: los percentiles salen de PROC MEANS, que pierde el formato."""

    metodo = "iom"

    def enviar(self, codigo):
        if "proc means" not in codigo:
            return super().enviar(codigo)
        self.programa = codigo
        return "NOTE: listo\n"

    def leer(self, libreria, tabla, columnas=None, donde=""):
        if hasattr(self, "programa"):
            return self.percentiles
        return super().leer(libreria, tabla, columnas, donde)


def test_percentiles_en_sas(tmp_path):
    with _ConMeans(tmp_path / "s.sqlite", ["VENTAS"]) as s:
        dias = pd.to_datetime(["2024-01-31"] * 200 + ["2024-02-29"] * 200)
        s.subir(pd.DataFrame({"CORTE": dias, "V": np.arange(400.0)}), "VENTAS", "T")
        # 23406 es el 31 de enero de 2024 contado desde 1960.
        s.percentiles = pd.DataFrame(
            {"CORTE": [23406.0, 23435.0], "_R1": [1.0, 4], "_R2": [2.0, 5], "_R3": [3.0, 6]}
        )
        r = resumir(s, "VENTAS", "T", "V", "CORTE")
        assert [(g["valor"], g["p10"], g["p90"]) for g in r["grupos"]] == [
            ("2024-01-31", "1", "3"), ("2024-02-29", "4", "6"),
        ]  # fmt: skip
        for parte in ("class CORTE;", "format _all_;", "var V;", "nway missing", "qmethod=p2"):
            assert parte in s.programa
