"""Pronóstico: nada posterior al corte cambia una predicción, y las series raras no lo rompen."""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import pytest
from conftest import _yaml_demanda, datos_demanda

from mlsas import config, datos, pronostico
from mlsas.errores import ErrorDatos, ErrorModelo
from mlsas.modelo import Receta
from mlsas.periodos import Periodo
from mlsas.variables import SIN_VARIABLES

RAPIDO = {"hgb": {"max_iter": 25}, "lineal": {}, "lightgbm": {"n_estimators": 25}}
CORTE = "2025-05-05"


@pytest.fixture(autouse=True)
def _avisos_son_errores():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        yield


@pytest.fixture
def caso(tmp_path):
    """Proyecto, receta y base con precio, inventario y una promoción que se planifica."""

    def crear(algoritmo: str = "hgb", **cambios):
        c = _yaml_demanda()
        c["datos"].update({"conocidas_futuro": ["promo"], **cambios})
        p = config.desde_dict(c, tmp_path)
        receta = Receta.desde_proyecto(p, algoritmo, SIN_VARIABLES)
        receta.parametros = RAPIDO[algoritmo]
        crudo = datos_demanda()
        azar = np.random.default_rng(5)
        crudo["PRECIO"] = 100 - 40 * crudo.PROMO + azar.normal(0, 1, len(crudo))
        crudo["INVENTARIO"] = azar.poisson(20, len(crudo))
        return p, receta, crudo, datos.normalizar(p.datos, crudo)

    return crear


def _correr(p, receta, df, corte: str = CORTE) -> pd.DataFrame:
    corte = p.periodo(corte)
    r = receta.entrenar(df, corte).predecir(df, corte)
    return r[r.con_historia].drop(columns="con_historia").reset_index(drop=True)


def _series(valores: dict[str, list[float]], fin: str = "2025-12-29") -> pd.DataFrame:
    """Series semanales que terminan en ``fin``; ``nan`` es una semana sin fila."""
    partes = []
    for nombre, v in valores.items():
        fechas = pd.date_range(end=fin, periods=len(v), freq="7D")
        partes.append(pd.DataFrame({"f": fechas, "e": nombre, "y": np.asarray(v, float)}))
    return pd.concat(partes).dropna().sort_values(["e", "f"]).reset_index(drop=True)


def _ajustes(**cambios) -> pronostico.Ajustes:
    base = dict(entidad=["e"], fecha="f", objetivo="y", frecuencia="semanal", horizonte=3)
    return pronostico.Ajustes(**base | cambios)


def _pronosticar(df, algoritmo="lineal", fin: str = "2025-12-29", **cambios) -> pd.DataFrame:
    a = _ajustes(**cambios)
    panel = pronostico.Panel(df, a, Periodo.desde_texto(fin, "semanal"))
    return pronostico.Pronosticador(a, algoritmo, RAPIDO[algoritmo]).ajustar(panel).predecir(panel)


# --- fuga -----------------------------------------------------------------------------------


def _basura(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    futuro = df.semana > CORTE
    azar = np.random.default_rng(9)
    for c in ("unidades", "precio", "inventario"):
        df.loc[futuro, c] = azar.normal(0, 1e6, futuro.sum())
    df.loc[futuro, "zona"] = "basura"
    return df


def _series_nuevas(df: pd.DataFrame) -> pd.DataFrame:
    nuevas = df[(df.semana > CORTE) & (df.producto == "P01")]
    antes = nuevas.assign(producto="A00", zona="AA", unidades=1e6)
    return pd.concat([df, antes, antes.assign(producto="ZZZ")], ignore_index=True).sort_values(
        ["producto", "bodega", "semana"], ignore_index=True
    )


def _sin_objetivo(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(unidades=df.unidades.mask(df.semana > CORTE))


@pytest.mark.parametrize("cambiar", [_basura, _series_nuevas, _sin_objetivo])
@pytest.mark.parametrize("algoritmo", ["lineal", "hgb"])
def test_lo_posterior_al_corte_no_cambia_ni_un_digito(caso, algoritmo, cambiar):
    p, receta, _, df = caso(algoritmo)
    pd.testing.assert_frame_equal(
        _correr(p, receta, df), _correr(p, receta, cambiar(df)), check_exact=True
    )


@pytest.mark.parametrize(
    ("frecuencia", "paso", "ciclo"), [("diaria", "D", 7), ("mensual", "MS", 12)]
)
def test_cada_variable_sale_igual_sin_nada_posterior_a_su_origen(frecuencia, paso, ciclo):
    """Al entrenar se usan orígenes viejos: ninguno puede ver lo que vino después de él, tampoco
    cuando el horizonte llega al ciclo o lo pasa."""
    azar = np.random.default_rng(0)
    f = pd.date_range("2024-01-01", periods=5 * ciclo, freq=paso)
    df = pd.DataFrame({"f": np.tile(f, 3), "e": np.repeat(["a", "b", "c"], len(f))})
    df["y"], df["precio"] = azar.uniform(50, 90, len(df)), azar.uniform(1, 2, len(df))
    df["promo"] = azar.random(len(df))
    a = _ajustes(
        frecuencia=frecuencia, temporada=ciclo, horizonte=2 * ciclo + 1, conocidas_futuro=["promo"]
    )
    entero, cortado = (
        pronostico._Variables(pronostico.Panel(df, a, Periodo.desde_fecha(f[o], frecuencia)))
        for o in (len(f) - 1, 3 * ciclo)
    )
    origen = np.array([3 * ciclo])
    for h in range(1, a.horizonte + 1):
        viejo, solo = entero.tabla(origen, h), cortado.tabla(origen, h)
        for nombre in viejo:
            np.testing.assert_allclose(viejo[nombre], solo[nombre], err_msg=f"{nombre}, h={h}")
    assert np.isfinite(viejo["estacional"]).all() and np.isfinite(viejo["estacional_suave"]).all()


def test_las_series_futuras_no_quitan_una_categoria(caso, monkeypatch):
    p, receta, _, df = caso("lineal")
    monkeypatch.setattr(pronostico, "MAX_CATEGORIAS", df.producto.nunique())
    modelo = receta.entrenar(_series_nuevas(df), p.periodo(CORTE)).estimador
    assert "producto__categoria" in modelo.nombres and "A00" not in modelo.codigos["producto"]


@pytest.mark.parametrize("transformacion", ["ninguna", "log1p"])
def test_los_errores_pesan_en_unidades(monkeypatch, transformacion):
    """Se entrena en la escala de cada serie, pero el WAPE cuenta unidades: la grande pesa más."""
    vistos = []

    class Espia:
        def fit(self, X, y, w):
            vistos.append(w)

    monkeypatch.setattr(pronostico.estimadores, "crear", lambda *a, **k: Espia())
    a = _ajustes(transformacion=transformacion, horizonte=1)
    df = _series({"chica": [10.0] * 40, "grande": [1000.0] * 40})
    panel = pronostico.Panel(df, a, Periodo.desde_texto("2025-12-29", "semanal"))
    pronostico.Pronosticador(a, "hgb").ajustar(panel)
    razon = vistos[0].max() / vistos[0].min()
    # El peso tiene un piso de 5% del nivel general, para que una serie de casi cero no estorbe.
    assert razon == pytest.approx(1000 / (0.05 * 505) if transformacion == "ninguna" else 1)


def test_al_sortear_filas_tampoco_influyen_las_series_futuras(caso, monkeypatch):
    p, receta, _, df = caso("lineal")
    monkeypatch.setattr(pronostico, "MAX_FILAS", 900)
    modelo = receta.entrenar(df, p.periodo(CORTE))
    assert modelo.estimador.filas == pytest.approx(900, rel=0.1)
    pd.testing.assert_frame_equal(
        _correr(p, receta, df), _correr(p, receta, _series_nuevas(df)), check_exact=True
    )


@pytest.mark.parametrize("metodo", ["ultimo", "media_movil", "estacional"])
def test_la_linea_base_tampoco_mira_adelante(caso, metodo):
    p, receta, _, df = caso()
    a, corte = receta.ajustes(), p.periodo(CORTE)
    una, otra = (pronostico.Panel(x, a, corte) for x in (df, _basura(df)))
    pd.testing.assert_frame_equal(
        pronostico.linea_base(una, metodo), pronostico.linea_base(otra, metodo), check_exact=True
    )
    assert pronostico.error_ingenuo(una) == pronostico.error_ingenuo(otra)


def test_lo_conocido_a_futuro_si_se_usa(caso):
    p, receta, _, df = caso()
    corte = p.periodo(CORTE)
    modelo = receta.entrenar(df, corte)
    con, sin = (
        modelo.predecir(df.assign(promo=df.promo.mask(df.semana > CORTE, v)), corte).prediccion
        for v in (1.0, 0.0)
    )
    assert con.sum() > 1.1 * sin.sum()


def test_lo_conocido_a_futuro_debe_llegar_hasta_el_horizonte(caso):
    p, receta, _, df = caso("lineal")
    corte = p.periodo(CORTE)
    modelo = receta.entrenar(df, corte)
    justa = df[df.semana <= pd.Timestamp(corte.mas(4).inicio)]
    assert modelo.predecir(justa, corte).prediccion.notna().all()
    with pytest.raises(ErrorDatos, match="hasta 2025-06-02 con promo, .* sólo llega a 2025-05-26"):
        modelo.predecir(df[df.semana <= pd.Timestamp(corte.mas(3).inicio)], corte)


def test_excluir_saca_del_modelo_y_sensibles_no(caso):
    for campo, usa in (("excluir", False), ("sensibles", True)):
        p, receta, _, df = caso("lineal", **{campo: ["PRECIO", "ZONA"]})
        nombres = receta.entrenar(df, p.periodo(CORTE)).estimador.nombres
        assert ("precio__origen" in nombres, "zona__categoria" in nombres) == (usa, usa)


# --- mismas columnas ------------------------------------------------------------------------


def test_no_importa_el_orden_de_filas_ni_de_columnas(caso):
    p, receta, crudo, df = caso()
    corte = p.periodo(CORTE)
    modelo = receta.entrenar(df, corte)
    esperado = modelo.predecir(df, corte)
    movida = crudo.sample(frac=1, random_state=1)[crudo.columns[::-1]]
    pd.testing.assert_frame_equal(
        modelo.predecir(datos.normalizar(p.datos, movida), corte), esperado, check_exact=True
    )
    pd.testing.assert_frame_equal(
        modelo.predecir(df.assign(costo=5.0), corte), esperado, check_exact=True
    )
    otra = receta.entrenar(datos.normalizar(p.datos, movida[crudo.columns]), corte)
    pd.testing.assert_frame_equal(otra.predecir(df, corte), esperado, check_exact=True)


@pytest.mark.parametrize(
    ("cambiar", "columna"),
    [
        (lambda d: d.drop(columns="inventario"), "inventario"),
        (lambda d: d.drop(columns="inventario").assign(costo=5.0), "inventario"),
        (lambda d: d.assign(precio="12,5"), "precio"),
        (lambda d: d.drop(columns="zona"), "zona"),
        (lambda d: d.drop(columns="promo"), "promo"),
    ],
)
def test_una_columna_que_falta_se_nombra(caso, cambiar, columna):
    p, receta, _, df = caso("lineal")
    corte = p.periodo(CORTE)
    modelo = receta.entrenar(df, corte)
    with pytest.raises(ErrorDatos, match=f"modelo necesita: {columna}"):
        modelo.predecir(cambiar(df), corte)


# --- series raras ---------------------------------------------------------------------------


@pytest.mark.parametrize("algoritmo", ["lineal", "hgb"])
def test_series_raras(algoritmo):
    azar = np.random.default_rng(0)
    normal = list(azar.poisson(50, 80))
    df = _series(
        {
            "normal": normal,
            "nueva": [5, 6],
            "ceros": [0] * 80,
            "huecos": [v if i % 3 else np.nan for i, v in enumerate(normal)],
            "termino": normal[:40] + [np.nan] * 40,
        }
    )
    r = _pronosticar(df, algoritmo)
    assert len(r) == 15 and np.isfinite(r.prediccion).all() and (r.prediccion >= 0).all()
    por_serie = r.groupby("e").prediccion.mean()
    assert 35 < por_serie["normal"] < 65
    assert por_serie["ceros"] < 2 and por_serie["termino"] < 5 and por_serie["nueva"] < 20


def test_una_sola_serie_y_un_nivel_enorme():
    r = _pronosticar(_series({"unica": 1e12 + 1e9 * np.arange(60)}))
    assert ((r.prediccion > 1e12) & (r.prediccion < 1.1e12)).all()


def test_devoluciones():
    df = _series({"a": [-5.0 + t % 3 for t in range(60)], "b": [4.0] * 60})
    r = _pronosticar(df)
    assert (r[r.e == "a"].prediccion < 0).all()
    with pytest.raises(ErrorModelo, match="log1p"):
        _pronosticar(df, transformacion="log1p")


def test_log1p_ida_y_vuelta():
    r = _pronosticar(_series({"a": [20.0] * 60, "b": [500.0] * 60}), transformacion="log1p")
    np.testing.assert_allclose(r.sort_values("e").prediccion, [20] * 3 + [500] * 3, rtol=0.02)


def test_serie_que_aun_no_vende_no_cuenta_con_historia():
    df = _series({"a": [10.0] * 40, "b": [7.0] * 3})
    r = _pronosticar(df, fin="2025-11-24")
    assert set(r[r.con_historia].e) == {"a"} and set(r[~r.con_historia].e) == {"b"}


def test_sin_historia_suficiente():
    with pytest.raises(ErrorModelo, match="No hay suficientes períodos"):
        _pronosticar(_series({"a": [1.0, 2.0]}))
    with pytest.raises(ErrorModelo, match="No hay datos hasta el corte"):
        _pronosticar(_series({"a": [1.0] * 9}), fin="2025-06-02")


def test_rellenar():
    df = _series({"a": [1, np.nan, 3, np.nan], "b": [np.nan, 5, 5, 5]})
    corte = Periodo.desde_texto("2025-12-29", "semanal")
    cero = pronostico.Panel(df, _ajustes(), corte)
    np.testing.assert_array_equal(cero.y[:, :4], [[1, 0, 3, 0], [np.nan, 5, 5, 5]])
    nada = pronostico.Panel(df, _ajustes(rellenar="nada"), corte)
    np.testing.assert_array_equal(nada.y[:, :4], [[1, np.nan, 3, np.nan], [np.nan, 5, 5, 5]])


# --- línea base -----------------------------------------------------------------------------


def test_linea_base_a_mano():
    y = [10, 20, 30, 40, 50, 60]
    a = _ajustes(temporada=4, horizonte=5)
    df = _series({"a": y})
    panel = pronostico.Panel(df, a, Periodo.desde_texto("2025-12-29", "semanal"))

    def valores(metodo, **k):
        return list(pronostico.linea_base(panel, metodo, **k).prediccion)

    assert valores("ultimo") == [60] * 5
    assert valores("media_movil", ventana=2) == [55] * 5
    # El quinto período está a más de un ciclo: se repite el mismo dato, no uno que no existe.
    assert valores("estacional") == [30, 40, 50, 60, 30]
    assert pronostico.error_ingenuo(panel) == 10
    larga = pronostico.Panel(_series({"a": list(range(20))}), a, panel.ultimo)
    assert pronostico.error_ingenuo(larga) == 4, "con historia compara contra el ciclo anterior"
    plan = df.assign(f=df.f + pd.Timedelta(weeks=5), plan=[1, 2, 3, 4, 5, 6])
    assert valores("columna", planificada=plan, columna="plan") == [2, 3, 4, 5, 6]
    with pytest.raises(ErrorDatos, match="'plan' trae 6 valores que no son números"):
        valores("columna", planificada=plan.assign(plan="1,5"), columna="plan")


def test_estacional_de_una_serie_mas_nueva_que_el_ciclo_usa_su_promedio():
    df = _series({"vieja": list(range(60)), "nueva": [8, 10]})
    panel = pronostico.Panel(df, _ajustes(), Periodo.desde_texto("2025-12-29", "semanal"))
    r = pronostico.linea_base(panel, "estacional").set_index("e").prediccion
    assert list(r["vieja"]) == [8, 9, 10] and list(r["nueva"]) == [9, 9, 9]


# --- otras frecuencias y rangos -------------------------------------------------------------


@pytest.mark.parametrize(
    ("frecuencia", "paso", "temporada", "fechas"),
    [
        ("diaria", "D", 7, ["2024-02-29", "2024-03-01"]),
        ("mensual", "MS", 12, ["2024-03-01", "2024-04-01"]),
    ],
)
def test_diaria_y_mensual_siguen_el_ciclo(frecuencia, paso, temporada, fechas):
    fin = pd.Timestamp("2024-02-28" if frecuencia == "diaria" else "2024-02-01")
    f = pd.date_range(end=fin, periods=temporada * 8, freq=paso)
    ciclo = f.day_of_week if frecuencia == "diaria" else f.month
    df = pd.DataFrame({"f": f, "e": "a", "y": 100.0 + 50 * (ciclo == 3)})
    a = _ajustes(frecuencia=frecuencia, temporada=temporada, horizonte=2)
    panel = pronostico.Panel(df, a, Periodo.desde_fecha(fin, frecuencia))
    r = pronostico.Pronosticador(a, "lineal").ajustar(panel).predecir(panel)
    assert [f"{x:%Y-%m-%d}" for x in r.f] == fechas
    np.testing.assert_allclose(r.prediccion, [150, 100], rtol=0.1)


def test_bandas(caso):
    p, receta, _, df = caso("lineal")
    corte = p.periodo(CORTE)
    m = receta.entrenar(df, corte).estimador
    azar = np.random.default_rng(0)
    evaluado = pd.DataFrame({"horizonte": np.repeat([1, 2], 500), "escala": 10.0})
    evaluado["prediccion"] = 100.0
    evaluado["real"] = 100 + azar.normal(0, 10, 1000) * evaluado.horizonte
    m.aprender_bandas(evaluado)
    r = m.predecir(pronostico.Panel(df, m.a, corte))
    arriba = ((r.alto - r.prediccion) / r.escala).groupby(r.horizonte).median()
    assert list(arriba[[1, 2]]) == pytest.approx([1.28, 2.56], rel=0.1)
    assert (r.bajo >= 0).all()
    assert ((r.bajo <= r.prediccion) & (r.prediccion <= r.alto)).all()


def test_lightgbm(caso):
    pytest.importorskip("lightgbm")
    p, receta, _, df = caso("lightgbm")
    pd.testing.assert_frame_equal(
        _correr(p, receta, df), _correr(p, receta, _series_nuevas(_basura(df))), check_exact=True
    )
