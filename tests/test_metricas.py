"""Las métricas contra scikit-learn, scipy o la fórmula escrita aparte."""

from __future__ import annotations

import math

import numpy as np
import pytest
from sklearn import metrics as sk

from mlsas import metricas
from mlsas.config import _MENOR_ES_MEJOR, METRICAS_POR_TIPO

TODAS = sorted({m for lista in METRICAS_POR_TIPO.values() for m in lista})


def test_error_contra_sklearn():
    azar = np.random.default_rng(0)
    y = azar.gamma(2, 50, 400)
    f = y * azar.normal(1.05, 0.3, 400)
    m = metricas.calcular(y, f, METRICAS_POR_TIPO["regresion"] + ("mase",), escala=17.0)
    esperado = {
        "wape": sum(abs(a - b) for a, b in zip(y, f, strict=True)) / sum(y),
        "mae": sk.mean_absolute_error(y, f),
        "rmse": sk.root_mean_squared_error(y, f),
        "r2": sk.r2_score(y, f),
        "mape": sk.mean_absolute_percentage_error(y, f),
        "dentro_20": np.mean([abs(b / a - 1) <= 0.2 for a, b in zip(y, f, strict=True)]),
        "sesgo": (f.sum() - y.sum()) / y.sum(),
        "mase": sk.mean_absolute_error(y, f) / 17,
    }
    assert m == pytest.approx(esperado)


def test_clasificacion_contra_sklearn():
    from scipy.stats import ks_2samp

    azar = np.random.default_rng(1)
    y = (azar.random(600) < 0.2).astype(float)
    f = np.round(np.clip(0.15 + 0.3 * y + azar.normal(0, 0.2, 600), 0.01, 0.99), 2)  # con empates
    m = metricas.calcular(y, f, METRICAS_POR_TIPO["clasificacion"])
    esperado = {
        "auc": sk.roc_auc_score(y, f),
        "gini": 2 * sk.roc_auc_score(y, f) - 1,
        "ks": ks_2samp(f[y == 1], f[y == 0]).statistic,
        "ap": sk.average_precision_score(y, f),
        "brier": sk.brier_score_loss(y, f),
        "logloss": sk.log_loss(y, f),
        "lift_10": m["lift_10"],
    }
    assert m == pytest.approx(esperado)
    # lift_10 con empates: el promedio de tomar los primeros 60 en muchos órdenes al azar.
    muestras = []
    for _ in range(2000):
        orden = azar.permutation(600)
        primeros = orden[np.argsort(-f[orden], kind="stable")][:60]
        muestras.append(y[primeros].mean() / y.mean())
    assert m["lift_10"] == pytest.approx(np.mean(muestras), rel=0.01)


def test_signo_del_sesgo():
    assert metricas.calcular([10, 10], [12, 12], ["sesgo"])["sesgo"] == pytest.approx(0.2)
    assert metricas.calcular([10, 10], [8, 8], ["sesgo"])["sesgo"] == pytest.approx(-0.2)
    # Con devoluciones, pronosticar de más sigue siendo positivo.
    assert metricas.calcular([-10], [-8], ["sesgo"])["sesgo"] == pytest.approx(0.2)


def test_ceros_y_vacios():
    m = metricas.calcular([0, 10, np.nan, 5], [3, 11, 7, np.nan], ["mape", "dentro_20", "wape"])
    assert m == pytest.approx({"mape": 0.1, "dentro_20": 1.0, "wape": 0.4})
    ceros = metricas.calcular([0, 0], [1, 1], ["wape", "sesgo", "mape", "r2", "mae"])
    assert ceros["mae"] == 1 and all(math.isnan(v) for k, v in ceros.items() if k != "mae")
    for y, f in (([], []), ([np.nan], [1.0])):
        assert all(math.isnan(v) for v in metricas.calcular(y, f, TODAS, 1.0).values())


def test_una_sola_clase_no_se_puede_ordenar():
    m = metricas.calcular([1, 1], [0.2, 0.9], METRICAS_POR_TIPO["clasificacion"])
    assert all(math.isnan(m[k]) for k in ("auc", "gini", "ks", "ap", "lift_10"))
    assert m["brier"] == pytest.approx((0.8**2 + 0.1**2) / 2)
    constante = metricas.calcular([1, 0] * 20, [0.5] * 40, ["auc", "gini", "ks", "lift_10"])
    assert constante == pytest.approx({"auc": 0.5, "gini": 0, "ks": 0, "lift_10": 1})


def test_metrica_desconocida():
    with pytest.raises(ValueError, match="accuracy"):
        metricas.calcular([1], [1], ["accuracy"])


def test_direccion_de_cada_metrica():
    """Un pronóstico mejor tiene que ganar en todas, sea de las que suben o de las que bajan."""
    assert metricas.MENOR_ES_MEJOR == _MENOR_ES_MEJOR
    azar = np.random.default_rng(2)
    for tipo, nombres in METRICAS_POR_TIPO.items():
        if tipo == "clasificacion":
            y = (azar.random(300) < 0.3).astype(float)
            bueno, malo = 0.1 + 0.8 * y, np.clip(0.4 + 0.1 * y + azar.normal(0, 0.2, 300), 0, 1)
        else:
            y = azar.gamma(2, 50, 300)
            bueno, malo = y * 1.01, y * azar.normal(1, 0.6, 300)
        a, b = (metricas.calcular(y, f, nombres, 10.0) for f in (bueno, malo))
        for n in (x for x in nombres if x != "sesgo"):
            assert metricas.es_mejor(n, a[n], b[n]) and not metricas.es_mejor(n, b[n], a[n]), n
            assert metricas.mejora(n, a[n], b[n]) > 0 > metricas.mejora(n, b[n], a[n]), n
            medio = (a[n] + b[n]) / 2
            assert metricas.cumple(n, a[n], medio) and not metricas.cumple(n, b[n], medio), n
            assert metricas.cumple(n, medio, medio), n


def test_comparar_con_vacios():
    assert metricas.es_mejor("wape", 0.5, math.nan) and not metricas.es_mejor("wape", math.nan, 9)
    assert metricas.cumple("wape", math.nan, 0.3) is None
    assert metricas.cumple("wape", 0.1, None) is None
    assert math.isnan(metricas.mejora("wape", 0.1, 0))
    assert metricas.mejora("r2", 0.5, -0.2) > 0


def test_textos():
    assert metricas.texto("wape", 0.184) == "18.4%"
    assert metricas.texto("mae", 1234.5) == "1,234.50"
    assert metricas.texto("mae", 0.0042) == "0.0042", "un error chico no se muestra como 0.00"
    assert metricas.texto("rmse", 0.0) == "0.00"
    assert metricas.texto("auc", None) == metricas.texto("auc", math.nan) == "sin dato"
    assert metricas.texto_mejora("wape", 0.1, 0.2) == "50.0% menos error"
    assert metricas.texto_mejora("wape", 0.3, 0.2) == "50.0% más error"
    assert metricas.texto_mejora("auc", 0.7, 0.5) == "+0.200"
    assert set(metricas.EXPLICACION) == set(TODAS)
