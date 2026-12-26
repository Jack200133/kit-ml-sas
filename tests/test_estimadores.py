"""Los tres candidatos: misma forma, mismo resultado al repetir, y errores que se entienden."""

from __future__ import annotations

import numpy as np
import pytest

from mlsas import estimadores
from mlsas.errores import ErrorConfiguracion, ErrorModelo

ALGORITMOS = {"hgb": {"max_iter": 30}, "lightgbm": {"n_estimators": 30}, "lineal": {}}
CATEGORICA = [False, False, False, True]


def _datos(n: int = 900):
    azar = np.random.default_rng(0)
    X = np.column_stack([azar.normal(size=(n, 3)), azar.integers(0, 6, n)]).astype(float)
    X[azar.random(n) < 0.1, 1] = np.nan
    y = 50 + 3 * X[:, 0] + 4 * (X[:, 3] == 2) + azar.normal(0, 0.5, n)
    return X, y, azar.gamma(1, 1, n)


@pytest.mark.parametrize("clasificacion", [False, True])
@pytest.mark.parametrize("algoritmo", ALGORITMOS)
def test_aprende_y_se_repite_igual(algoritmo, clasificacion):
    if algoritmo == "lightgbm":
        pytest.importorskip("lightgbm")
    X, y, w = _datos()
    if clasificacion:
        y = (y > 51).astype(float)
    una, otra = (
        estimadores.crear(algoritmo, CATEGORICA, 7, clasificacion, ALGORITMOS[algoritmo])
        .fit(X.copy(), y, w)
        .predict(X)
        for _ in range(2)
    )
    np.testing.assert_array_equal(una, otra)
    assert np.corrcoef(una, y)[0, 1] > 0.8
    if clasificacion:
        assert 0 <= una.min() and una.max() <= 1


@pytest.mark.parametrize("clasificacion", [False, True])
@pytest.mark.parametrize("algoritmo", ALGORITMOS)
def test_una_columna_toda_vacia_no_estorba(algoritmo, clasificacion):
    """Pasa al entrenar con el pasado una variable que la fuente empezó a llenar hace poco."""
    if algoritmo == "lightgbm":
        pytest.importorskip("lightgbm")
    X, y, w = _datos()
    if clasificacion:
        y = (y > 51).astype(float)
    X[:, 2] = np.nan
    m = estimadores.crear(algoritmo, CATEGORICA, 7, clasificacion, ALGORITMOS[algoritmo])
    antes = m.fit(X, y, w).predict(X)
    assert np.isnan(X[:, 2]).all(), "no debe cambiar los datos de quien lo llama"
    llena = X.copy()
    llena[:, 2] = 3.0
    np.testing.assert_array_equal(m.predict(llena), antes)


@pytest.mark.parametrize("algoritmo", ALGORITMOS)
def test_los_pesos_cuentan(algoritmo):
    if algoritmo == "lightgbm":
        pytest.importorskip("lightgbm")
    X, y, _ = _datos()
    y = np.where(np.arange(len(y)) % 2, 0.0, 100.0)  # mitad y mitad, sin relación con X
    w = np.where(y > 0, 9.0, 1.0)
    m = estimadores.crear(algoritmo, CATEGORICA, 7, parametros=ALGORITMOS[algoritmo])
    assert m.fit(X, y, w).predict(X).mean() == pytest.approx(90, abs=3)


def test_hgb_no_aparta_filas_al_azar():
    X, _, w = _datos()
    ruido = np.random.default_rng(1).normal(size=len(X))  # con parada temprana se detendría pronto
    m = estimadores.crear("hgb", CATEGORICA, 7, parametros={"max_iter": 60}).fit(X, ruido, w)
    assert m.modelo.n_iter_ == 60


@pytest.mark.parametrize("con_pesos", [True, False])
def test_lineal_por_bloques_es_el_ridge_de_siempre(monkeypatch, con_pesos):
    from sklearn.linear_model import Ridge

    monkeypatch.setattr(estimadores, "_BLOQUE", 170)
    X, y, w = _datos()
    w = w if con_pesos else None
    m = estimadores.Lineal(CATEGORICA).fit(X, y, w)
    P = m._preparar(X)
    recortado = np.clip(y, *np.quantile(y, [0.001, 0.999]))
    np.testing.assert_allclose(
        m.predict(X), Ridge(alpha=10.0).fit(P, recortado, sample_weight=w).predict(P)
    )


def test_lineal_por_bloques_es_la_logistica_de_siempre(monkeypatch):
    monkeypatch.setattr(estimadores, "_BLOQUE", 170)
    X, y, _ = _datos()
    y = (y > 51).astype(float)
    m = estimadores.Lineal(CATEGORICA, clasificacion=True).fit(X, y)
    P = m._preparar(X)
    directa = estimadores._logistica(10.0).fit(P, y)
    np.testing.assert_allclose(m.predict(X), directa.predict_proba(P)[:, 1], atol=1e-4)


def test_lineal_con_columna_vacia_y_categoria_nueva():
    X, y, _ = _datos()
    X[:, 2] = np.nan
    m = estimadores.Lineal(CATEGORICA).fit(X, y)
    nueva = X.copy()
    nueva[:, 3] = 99
    assert np.isfinite(m.predict(nueva)).all()


@pytest.mark.parametrize(
    ("algoritmo", "parametros"),
    [
        ("hgb", {"no_existe": 3}),
        ("hgb", {"learning_rate": "alto"}),
        ("lineal", {"alpha": 1}),
        ("lineal", {"alfa": "x"}),
        ("lineal", {"alfa": 0}),
        ("lightgbm", {"learning_rate": -1}),
    ],
)
def test_un_parametro_malo_dice_donde_esta(algoritmo, parametros):
    if algoritmo == "lightgbm":
        pytest.importorskip("lightgbm")
    X, y, w = _datos(200)
    with pytest.raises(ErrorConfiguracion, match=f"modelo.parametros.{algoritmo}"):
        estimadores.crear(algoritmo, CATEGORICA, 1, parametros=parametros).fit(X, y, w)


def test_algoritmo_desconocido():
    with pytest.raises(ErrorModelo, match="xgboost"):
        estimadores.crear("xgboost", [], 1)
