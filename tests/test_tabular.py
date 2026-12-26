"""Regresión y clasificación: sin fuga, repetible, y con entradas que cambian de forma."""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest
from conftest import _yaml_clientes, datos_clientes

from mlsas import config, datos, tabular, validacion
from mlsas.errores import ErrorDatos, ErrorModelo
from mlsas.modelo import Receta
from mlsas.variables import SIN_VARIABLES

RAPIDO = {"hgb": {"max_iter": 25}, "lineal": {}, "lightgbm": {"n_estimators": 25}}


@pytest.fixture(autouse=True)
def _avisos_son_errores():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        yield


@pytest.fixture
def caso(tmp_path):
    def crear(tipo: str = "clasificacion", algoritmo: str = "hgb", esquema="fuera_de_tiempo", **d):
        c = _yaml_clientes(tipo)
        c["validacion"]["esquema"] = esquema
        c["datos"].update(d)
        p = config.desde_dict(c, tmp_path)
        receta = Receta.desde_proyecto(p, algoritmo, SIN_VARIABLES)
        receta.parametros = RAPIDO[algoritmo]
        return p, receta, datos.normalizar(p.datos, datos_clientes())

    return crear


# --- fuga -----------------------------------------------------------------------------------


@pytest.mark.parametrize("esquema", ["fuera_de_tiempo", "por_entidad"])
@pytest.mark.parametrize("tipo", ["clasificacion", "regresion"])
@pytest.mark.parametrize("algoritmo", ["lineal", "hgb"])
def test_lo_que_aun_no_se_sabia_no_cambia_ni_un_digito(caso, tipo, algoritmo, esquema):
    p, receta, df = caso(tipo, algoritmo, esquema, maduracion=3)
    corte = p.periodo("2025-02")
    ultimo = datos.ultimo_con_objetivo(p.datos, df, corte)
    basura = df.copy()
    inmaduro = basura.mes > pd.Timestamp(ultimo.inicio)
    objetivo = p.datos.objetivo
    basura.loc[inmaduro, objetivo] = 1 - basura[objetivo] if tipo == "clasificacion" else 1e6
    for c in validacion.cortes(p, ultimo):
        salidas = []
        for tabla in (df, basura):
            entrena, evalua = validacion.separar(p, tabla, c)
            salidas.append(receta.entrenar_filas(tabla[entrena]).predecir(tabla[evalua]))
        pd.testing.assert_frame_equal(*salidas, check_exact=True)
    una, otra = (receta.entrenar(t, ultimo).predecir(df, corte) for t in (df, basura))
    pd.testing.assert_frame_equal(una, otra, check_exact=True)


@pytest.mark.parametrize("metodo", ["mediana", "media"])
def test_la_linea_base_sale_solo_del_entrenamiento(caso, metodo):
    p, _, df = caso("regresion")
    antes, ahora = df[df.mes < "2025-02-01"], df[df.mes == "2025-02-01"]
    r = tabular.linea_base(p.datos, antes, ahora.assign(gasto=1e9), metodo)
    esperado = antes.gasto.median() if metodo == "mediana" else antes.gasto.mean()
    assert set(r.prediccion) == {esperado} and len(r) == len(ahora)


def test_linea_base_columna_no_entra_al_modelo(tmp_path):
    c = _yaml_clientes("regresion")
    c["linea_base"] = {"metodo": "columna", "columna": "USO"}
    p = config.desde_dict(c, tmp_path)
    df = datos.normalizar(p.datos, datos_clientes())
    r = tabular.linea_base(p.datos, df, df, "columna", p.linea_base.columna)
    np.testing.assert_array_equal(r.prediccion, df.uso)
    a_medias = tabular.linea_base(p.datos, df, df.assign(uso=np.nan), "columna", "uso")
    assert set(a_medias.prediccion) == {df.gasto.mean()} and a_medias.sin_dato.all()
    m = Receta.desde_proyecto(p, "lineal", SIN_VARIABLES).entrenar_filas(df)
    assert m.columnas == ["quejas", "plan"]
    with pytest.raises(ErrorDatos, match="'uso' trae .* no son números"):
        tabular.linea_base(p.datos, df, df.assign(uso="12,5"), "columna", "uso")
    with pytest.raises(ErrorDatos, match="'uso', que no viene"):
        tabular.linea_base(p.datos, df, df.drop(columns="uso"), "columna", "uso")


def test_una_base_que_solo_ordena_se_rellena_en_su_escala(caso):
    """Con «meses sin uso», el promedio del objetivo (0.2) mandaba a los vacíos al final."""
    p, _, df = caso("clasificacion")
    a_medias = df.assign(uso=df.uso.where(df.index % 4 > 0))
    r = tabular.linea_base(p.datos, df, a_medias, "columna", "uso", ordena=True)
    np.testing.assert_allclose(r.prediccion[r.sin_dato], df.uso.mean())
    # Si la columna nunca trae nada no hay escala propia: queda una constante, que no ordena.
    sin_nada = df.assign(uso=np.nan)
    r = tabular.linea_base(p.datos, sin_nada, sin_nada, "columna", "uso", ordena=True)
    assert set(r.prediccion) == {df.cancela.mean()} and r.sin_dato.all()


def test_excluir_saca_del_modelo_y_sensibles_no(caso):
    for campo, usa in (("excluir", False), ("sensibles", True)):
        _, receta, df = caso(**{campo: ["PLAN", "GASTO"]})
        assert ("plan" in receta.entrenar_filas(df).columnas) is usa


# --- repetible ------------------------------------------------------------------------------


@pytest.mark.parametrize("algoritmo", ["lineal", "hgb", "lightgbm"])
def test_mismo_resultado_con_otro_orden(caso, algoritmo):
    if algoritmo == "lightgbm":
        pytest.importorskip("lightgbm")
    p, receta, df = caso("regresion", algoritmo)
    crudo = datos_clientes().sample(frac=1, random_state=2)
    otra = datos.normalizar(p.datos, crudo)
    m = receta.entrenar_filas(df)
    pd.testing.assert_frame_equal(
        m.predecir(df), receta.entrenar_filas(otra).predecir(otra), check_exact=True
    )
    pd.testing.assert_frame_equal(m.predecir(df), m.predecir(df[df.columns[::-1]]))


# --- columnas y categorías ------------------------------------------------------------------


def test_eleccion_de_columnas(caso):
    p, receta, df = caso()
    df = df.assign(
        vacia=np.nan, constante=3.0, texto=np.where(df.uso > 20, "x", "y"),
        alta=pd.Timestamp("2020-01-01"),
    )  # fmt: skip
    m = receta.entrenar_filas(df)
    assert (m.numericas, m.categoricas) == (["uso", "quejas"], ["plan", "texto"])
    with pytest.raises(ErrorModelo, match="ninguna columna"):
        receta.entrenar_filas(df[["cliente", "mes", "cancela"]])


@pytest.mark.parametrize("algoritmo", ["lineal", "hgb"])
def test_categorias_al_predecir(caso, algoritmo):
    p, receta, df = caso(algoritmo=algoritmo)
    df["plan"] = df.plan.map({"A": "1", "B": "2", "C": "03"})
    m = receta.entrenar_filas(df)

    def con(valor) -> np.ndarray:
        return m.predecir(datos.normalizar(p.datos, df.assign(plan=valor))).prediccion.to_numpy()

    for igual in (1, 1.0, " 1 ", "1.0"):
        np.testing.assert_array_equal(con(igual), con("1"))
    assert not np.array_equal(con("1"), con("2"))
    np.testing.assert_array_equal(con("3"), con("nunca vista"))  # «03» y «3» son otros códigos
    assert np.isfinite(con(None)).all()
    assert m.desconocidas(df.assign(plan="nunca vista")) == {"plan": 1.0}
    assert m.desconocidas(df.assign(plan=None)) == {}


def test_una_categoria_rara_va_con_las_otras(caso):
    _, receta, df = caso(algoritmo="lineal")
    df.loc[df.index[:19], "plan"] = "RARO"
    assert set(receta.entrenar_filas(df).codigos["plan"]) == {"A", "B", "C", tabular.OTROS}


def test_columnas_que_cambiaron_desde_que_se_entreno(caso):
    p, receta, df = caso()
    m = receta.entrenar_filas(df)
    with pytest.raises(ErrorDatos, match="modelo necesita: uso"):
        m.predecir(df.drop(columns="uso"))
    como_texto = df.assign(uso=df.uso.map(repr))
    pd.testing.assert_frame_equal(m.predecir(como_texto), m.predecir(df))
    with pytest.raises(ErrorDatos, match="'uso' trae .* no son números"):
        m.predecir(df.assign(uso="12,5"))
    with pytest.raises(ErrorDatos, match="ninguna fila"):
        m.predecir(df.head(0))
    vacia = datos.normalizar(p.datos, df.assign(uso=None))
    assert np.isfinite(m.predecir(vacia).prediccion).all()


# --- objetivo -------------------------------------------------------------------------------


def test_objetivos_que_no_se_pueden_aprender(caso):
    _, receta, df = caso()
    with pytest.raises(ErrorModelo, match="mismo objetivo"):
        receta.entrenar_filas(df.assign(cancela=0.0))
    with pytest.raises(ErrorModelo, match="Sólo hay 30 filas"):
        receta.entrenar_filas(df.head(30))


@pytest.mark.parametrize("algoritmo", ["lineal", "hgb"])
def test_regresion_y_log1p(caso, algoritmo):
    _, receta, df = caso("regresion", algoritmo)
    for transformacion in ("ninguna", "log1p"):
        receta.transformacion = transformacion
        r = receta.entrenar_filas(df).predecir(df)
        assert np.abs(r.prediccion - df.gasto).mean() < 0.4 * df.gasto.std()
    negativo = df.assign(gasto=df.gasto - 200)
    with pytest.raises(ErrorModelo, match="log1p"):
        receta.entrenar_filas(negativo)
    receta.transformacion = "ninguna"
    # Si el objetivo nunca fue negativo, la predicción tampoco.
    lejos = df.assign(uso=-1e4, quejas=1e4)
    assert (receta.entrenar_filas(df).predecir(lejos).prediccion >= 0).all()
    r = receta.entrenar_filas(negativo).predecir(negativo)
    assert r.prediccion.mean() == pytest.approx(negativo.gasto.mean(), rel=0.02)


def test_bandas_contienen_lo_que_prometen(caso):
    _, receta, df = caso("regresion", "lineal")
    mitad = df.cliente.astype(int) % 2 == 0
    m = receta.entrenar_filas(df[mitad])
    otra = df[~mitad].reset_index(drop=True)
    m.aprender_bandas(m.predecir(otra).assign(real=otra.gasto))
    r = m.predecir(otra)
    dentro = ((r.bajo <= otra.gasto) & (otra.gasto <= r.alto)).mean()
    assert dentro == pytest.approx(0.80, abs=0.03)


def test_importancia_encuentra_lo_que_importa(caso):
    for tipo, metrica in (("clasificacion", "auc"), ("regresion", "mae")):
        _, receta, df = caso(tipo, "lineal")
        df["ruido"] = np.random.default_rng(0).normal(size=len(df))
        orden = receta.entrenar_filas(df).importancia(df, metrica)
        assert next(iter(orden)) == "uso" and orden["uso"] > 10 * abs(orden["ruido"])
