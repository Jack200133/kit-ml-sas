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
    return r[r.vigente].drop(columns="vigente").reset_index(drop=True)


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


def test_serie_que_aun_no_vende_no_se_pronostica():
    df = _series({"a": [10.0] * 40, "b": [7.0] * 3})
    r = _pronosticar(df, fin="2025-11-24")
    assert set(r[r.vigente].e) == {"a"} and set(r[~r.vigente].e) == {"b"}


def test_quien_ya_no_trae_fila_no_se_pronostica():
    """Con ``rellenar: nada`` la fila del corte dice quién sigue: vale aunque venga vacía."""
    lleno = [10.0] * 40
    df = _series({"sigue": lleno, "se fue": [*lleno[:-1], np.nan], "sin dato": lleno})
    df.loc[(df.e == "sin dato") & (df.f == "2025-12-29"), "y"] = np.nan

    def vigentes(tabla):
        return set(tabla[tabla.vigente].e)

    todas = {"sigue", "se fue", "sin dato"}
    assert vigentes(_pronosticar(df)) == todas
    assert vigentes(_pronosticar(df, rellenar="nada")) == todas - {"se fue"}
    corte = Periodo.desde_texto("2025-12-29", "semanal")
    panel = pronostico.Panel(df, _ajustes(rellenar="nada"), corte)
    assert vigentes(pronostico.linea_base(panel, "ultimo")) == todas - {"se fue"}

    def filas(tabla) -> int:
        panel = pronostico.Panel(tabla, _ajustes(rellenar="nada"), corte)
        return pronostico.Pronosticador(panel.a, "lineal").ajustar(panel).filas

    # Tampoco se aprende de quien no estaba en el origen: 38, 37 y 36 saltos por serie completa.
    completa, con_hueco = 38 + 37 + 36, [*lleno[:20], np.nan, *lleno[21:]]
    assert filas(df) == 3 * completa - 2 * 3
    assert filas(_series({"a": con_hueco, "b": lleno})) == 2 * completa - 2 * 3
    # Una semana en que nadie trajo filas no dice que alguien se fuera: sólo falta el resultado.
    assert filas(_series({"a": con_hueco})) == completa - 3


def _diaria(ultimo: str, vigente_hasta: str, **cambios) -> set[str]:
    """Quién se pronostica en una base diaria que no trae domingos."""
    dias = pd.date_range("2025-03-03", ultimo)
    dias = dias[dias.day_of_week < 6]
    df = pd.DataFrame([(d, e, 5.0) for e in ("sigue", "se fue") for d in dias], columns=list("fey"))
    df = df[(df.e == "sigue") | (df.f <= pd.Timestamp(vigente_hasta))]
    a = _ajustes(frecuencia="diaria", temporada=7, rellenar="nada", **cambios)
    panel = pronostico.Panel(df.reset_index(drop=True), a, Periodo.desde_texto(ultimo, "diaria"))
    r = pronostico.Pronosticador(a, "lineal").ajustar(panel).predecir(panel)
    return set(r[r.vigente].e)


def test_un_domingo_cerrado_no_saca_a_nadie():
    """Por día, faltar un día no es irse: hacen falta siete sin traer fila."""
    sabado, domingo = "2025-06-07", "2025-06-08"
    for ultimo in (sabado, domingo):
        assert _diaria(ultimo, sabado) == {"sigue", "se fue"}
        assert _diaria(ultimo, "2025-05-30") == {"sigue"}
    assert _diaria(domingo, "2025-06-02") == {"sigue", "se fue"}


@pytest.mark.parametrize("rellenar", ["cero", "nada"])
def test_vigencia_dice_cuanto_dura_quien_dejo_de_comprar(rellenar):
    """Con 3, cuenta quien compró en los últimos tres períodos; los ceros no son compras."""
    lleno = [10.0] * 40
    df = _series({f"hace {n}": [*lleno[: 40 - n], *[0.0] * n] for n in range(5)})
    a = _ajustes(rellenar=rellenar, vigencia=3)
    r = _pronosticar(df, rellenar=rellenar, vigencia=3)
    assert set(r[r.vigente].e) == {"hace 0", "hace 1", "hace 2"}
    # Al medir, quien se fue cuenta con su cero: callarlo haría ver mejor al modelo.
    panel = pronostico.Panel(df, a, Periodo.desde_texto("2025-12-29", "semanal"))
    real = panel.observado()
    assert real[(real.e == "hace 2") & (real.f == "2025-12-29")].real.tolist() == [0.0]
    # Un origen vale mientras no pasen tres períodos sin comprar.
    assert panel.vigentes(np.arange(35, 40)).sum(axis=1).tolist() == [5, 5, 5, 4, 3]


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


def test_la_fila_que_falta_no_delata_la_venta_cero():
    """Con una base que sólo trae lo vendido, lo que se mide es lo que pasará en producción."""
    azar = np.random.default_rng(1)
    semanas = pd.date_range("2024-01-01", periods=70, freq="7D")
    promo = azar.random((4, 70)) < 0.2
    filas = [
        (f, f"P{q}", f"B{b}", 0.0 if (t + q + b) % 3 == 0 else azar.poisson(30 + 20 * b), v)
        for q in range(4)
        for b in range(3)
        for t, (f, v) in enumerate(zip(semanas, promo[q].astype(float), strict=True))
    ]
    df = pd.DataFrame(filas, columns=["f", "q", "b", "y", "promo"])
    corte, vendido = Periodo.desde_fecha(semanas[65].date(), "semanal"), df[df.y > 0]
    a = _ajustes(entidad=["q", "b"], conocidas_futuro=["promo"])
    # En producción, lo que viene trae todas sus filas.
    despues = df[df.f > semanas[65]].assign(y=np.nan)
    en_marcha = pd.concat([vendido[vendido.f <= semanas[65]], despues])
    medido, real = (
        pronostico.Pronosticador(a, "hgb", RAPIDO["hgb"]).ajustar(panel).predecir(panel).prediccion
        for panel in (pronostico.Panel(x, a, corte) for x in (vendido, en_marcha))
    )
    np.testing.assert_allclose(medido, real)
    assert real.min() > 5


def test_completar_lo_que_se_sabe_de_antemano():
    x = np.nan
    fila = np.array([[1, 1, 0, 1], [1, 0, 1, 1], [1, 1, 0, 1]], bool)

    def completar(m, *grupos):
        m = np.array(m, float)
        sin_saber = pronostico._completar(m, fila, [np.array(g) for g in grupos])
        return m.tolist(), sin_saber.sum()

    # Igual para todas las series: se copia de otra. Igual en su grupo: de la de al lado.
    assert completar([[0, 1, x, 0], [0, x, 5, 0], [0, 1, x, 0]], [0, 0, 0]) == (
        [[0, 1, 5, 0]] * 3,
        0,
    )
    por_grupo, faltan = completar([[0, 1, x, 0], [0, x, 5, 0], [9, 8, x, 9]], [0] * 3, [0, 0, 1])
    assert por_grupo == [[0, 1, 5, 0], [0, 1, 5, 0], [9, 8, 8, 9]] and faltan == 1
    # Una fila que viene vacía también dice algo: no se le inventa valor.
    solo, faltan = completar([[7, x, x, 7], [7, x, 7, 7], [6, 6, x, 6]], [0] * 3)
    np.testing.assert_array_equal(solo, [[7, x, x, 7], [7, 7, 7, 7], [6, 6, 6, 6]])
    assert faltan == 3


FERIADOS = ["2025-02-04", "2025-03-13", "2025-04-04", "2025-05-01", "2025-06-04", "2025-06-11"]


def _con_feriados(corte: str, en_cero: bool = False, casos: int = 12) -> pd.DataFrame:
    """Ventas por día con cinco feriados en que todo cerró y uno por venir, el 2025-06-11."""
    feriados = pd.to_datetime(FERIADOS)
    dias = pd.date_range("2025-01-06", pd.Timestamp(corte) + pd.Timedelta(days=7))
    df = pd.MultiIndex.from_product([range(casos), dias], names=["e", "f"]).to_frame(index=False)
    df["y"] = 20.0 + 5 * df.e + df.f.dt.day_of_week
    df["feriado"] = df.f.isin(feriados).astype(float)
    df["y"] = df.y.mask(df.feriado == 1, 0.0 if en_cero else np.nan).mask(df.f > corte)
    return df


@pytest.mark.parametrize("en_cero", [False, True])
def test_un_feriado_en_que_todo_cerro_no_es_venta_cero(en_cero):
    """Si contara como cero, el mismo día de la semana siguiente saldría en cero."""
    corte = "2025-06-08"
    df = _con_feriados(corte, en_cero)
    por_dia = dict(frecuencia="diaria", temporada=7, horizonte=7)

    def total(tabla, dia: str) -> float:
        return tabla[tabla.f == dia].prediccion.sum()

    normal = 20 * 12 + 5 * 66 + 2 * 12  # un miércoles
    solo = _ajustes(**por_dia)
    panel = pronostico.Panel(df.drop(columns="feriado"), solo, Periodo.desde_texto(corte, "diaria"))
    assert panel.cerrado.sum() == 5
    real = panel.observado()
    assert real[real.f == "2025-06-04"].empty and len(real[real.f == "2025-06-05"]) == 12
    assert total(pronostico.linea_base(panel, "estacional"), "2025-06-11") > 0.8 * normal
    m = pronostico.Pronosticador(solo, "hgb", {"max_iter": 60}).ajustar(panel)
    assert total(m.predecir(panel), "2025-06-11") > 0.9 * normal

    # Avisado, el modelo sabe que ese día tampoco se abre; los demás no cambian.
    avisado = _ajustes(**por_dia, conocidas_futuro=["feriado"])
    panel = pronostico.Panel(df, avisado, Periodo.desde_texto(corte, "diaria"))
    r = pronostico.Pronosticador(avisado, "hgb", {"max_iter": 60}).ajustar(panel).predecir(panel)
    assert total(r, "2025-06-11") == 0
    assert total(r, "2025-06-10") > 0.9 * normal
    # Y como se le avisó, se le mide.
    real = panel.observado()
    assert (real[real.f == "2025-06-04"].real == 0).sum() == 12
    # Una carga que falta también puede traer filas, pero nadie la anunció.
    falta = pd.Timestamp("2025-05-20")
    con_falta = df.assign(y=df.y.mask(df.f == falta, 0.0 if en_cero else np.nan))
    panel = pronostico.Panel(con_falta, avisado, Periodo.desde_texto(corte, "diaria"))
    assert list(panel.fechas[panel.cerrado & ~panel.anunciado]) == [falta]
    assert np.isnan(panel.ocurrido()[:, panel.fechas == falta]).all()
    # Sin filas en los feriados pasados no hay qué aprender, y los ceros no ensucian lo demás.
    sin_filas = df[~(df.f.isin(pd.to_datetime(FERIADOS)) & (df.f <= corte))]
    panel = pronostico.Panel(sin_filas, avisado, Periodo.desde_texto(corte, "diaria"))
    assert np.isnan(panel.ocurrido()[:, panel.cerrado]).all()


@pytest.mark.parametrize(
    ("frecuencia", "paso", "cierran", "sigue"),
    [
        ("semanal", "7D", ["2023-12-25", "2024-12-23", "2024-12-30"], "2025-12-22"),
        ("mensual", "MS", ["2023-12-01", "2024-12-01"], "2025-12-01"),
    ],
)
def test_lo_que_cierra_cada_anio_si_se_aprende(frecuencia, paso, cierran, sigue):
    """Sin esos ceros se pronosticaba una venta normal para cuando no hay nadie."""
    fechas = pd.date_range("2023-01-02" if paso == "7D" else "2023-01-01", sigue, freq=paso)[:-1]
    df = pd.MultiIndex.from_product([range(12), fechas], names=["e", "f"]).to_frame(index=False)
    df["y"] = 20.0 + df.e
    # A mitad de 2024 faltó una carga: eso no se repite y no cuenta.
    una_vez = fechas[len(fechas) // 2]
    df = df[~df.f.isin([*pd.to_datetime(cierran), una_vez])]
    a = _ajustes(frecuencia=frecuencia, temporada=52 if frecuencia == "semanal" else 12)
    panel = pronostico.Panel(df, a, Periodo.desde_fecha(fechas[-1], frecuencia))
    assert list(panel.fechas[panel.cerrado]) == [una_vez]
    assert (panel.observado().real == 0).sum() == 12 * len(cierran)
    base = pronostico.linea_base(panel, "estacional")
    assert base[base.f == sigue].prediccion.sum() == 0


def test_con_pocas_series_un_dia_vacio_si_es_cero():
    corte = "2025-06-08"
    df = _con_feriados(corte, casos=9).drop(columns="feriado")
    a = _ajustes(frecuencia="diaria", temporada=7)
    panel = pronostico.Panel(df, a, Periodo.desde_texto(corte, "diaria"))
    assert not panel.cerrado.any()
    assert (panel.observado().real == 0).sum() == 9 * 5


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
    # Sin plan para la última semana, el promedio reciente: (30 + 40 + 50 + 60) / 4.
    assert valores("columna", planificada=plan[:-1], columna="plan") == [2, 3, 4, 5, 45]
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
    # Un día de cierre lleva escala cero. Si al final hubo venta, no dice nada de los demás.
    antes = dict(m.bandas)
    cerrado = evaluado.assign(escala=0.0, prediccion=0.0, real=5.0)
    m.aprender_bandas(pd.concat([evaluado, cerrado], ignore_index=True))
    assert m.bandas == antes


def _cierra(df, corte="2025-06-08", **cambios) -> list[str]:
    """Los días por venir que se dan por cerrados."""
    a = _ajustes(
        frecuencia="diaria", temporada=7, horizonte=7, conocidas_futuro=["feriado"], **cambios
    )
    panel = pronostico.Panel(df, a, Periodo.desde_texto(corte, "diaria"))
    return [f"{x:%m-%d}" for x in panel.fechas[panel.cierra]]


def test_los_dias_en_que_nunca_abre_nadie_salen_en_cero():
    """El modelo reparte un poco de venta hasta en un domingo cerrado, y alguien la prepara."""
    corte = "2025-06-08"
    df = _con_feriados(corte)
    domingo, pasado = df.f.dt.day_of_week == 6, df.f <= corte
    df["y"] = df.y.mask(domingo)
    assert (
        _cierra(df) == _cierra(df[df.y.notna() | (df.feriado == 1) | ~pasado]) == ["06-11", "06-15"]
    )
    a = _ajustes(frecuencia="diaria", temporada=7, horizonte=7, conocidas_futuro=["feriado"])
    panel = pronostico.Panel(df, a, Periodo.desde_texto(corte, "diaria"))
    m = pronostico.Pronosticador(a, "hgb", {"max_iter": 20}).ajustar(panel)
    m.bandas = {-1: (-0.5, 0.5)}
    por_dia = m.predecir(panel).groupby("f")[["bajo", "prediccion", "alto"]].sum()
    cerrados = por_dia.index.isin(pd.to_datetime(["2025-06-11", "2025-06-15"]))
    assert (por_dia[cerrados] == 0).all(axis=None) and (por_dia[~cerrados] > 100).all(axis=None)

    # Basta una excepción, o que haya pasado una sola vez, para dejárselo al modelo.
    abrio = df.assign(y=df.y.mask((df.f == "2025-05-01") & (df.e == 3), 4.0))
    assert _cierra(abrio) == ["06-15"]
    una = df.assign(feriado=df.feriado.where((df.f == "2025-06-04") | ~pasado, 0.0))
    assert _cierra(una) == ["06-15"]
    assert _cierra(df.assign(y=df.y.mask((df.f == "2025-05-04") & (df.e == 3), 4.0))) == ["06-11"]
    # Una promoción que sólo hubo en domingo no dice nada de un miércoles.
    promo = df.assign(feriado=(df.f.isin(pd.to_datetime(["2025-05-18", "2025-06-01"]))) * 1.0)
    promo.loc[promo.f == "2025-06-11", "feriado"] = 1.0
    assert _cierra(promo) == ["06-15"]
    # Si un hueco no es un cero, tampoco se sabe que ese día sea cero.
    assert _cierra(df, rellenar="nada") == []


def test_vender_poco_no_es_cerrar():
    """Dos productos que casi no se mueven: que ninguno se venda en dos martes es suerte."""
    azar = np.random.default_rng(3)
    dias = pd.date_range("2025-01-06", "2025-06-15")
    df = pd.MultiIndex.from_product([range(2), dias], names=["e", "f"]).to_frame(index=False)
    df["y"] = np.where(df.f <= "2025-06-08", (azar.random(len(df)) < 0.15) * 3.0, np.nan)
    df["feriado"] = 0.0
    sin_venta = df[df.f <= "2025-06-08"].groupby("f").y.sum().loc[lambda s: s == 0].index
    df.loc[df.f.isin([sin_venta[5], sin_venta[40], pd.Timestamp("2025-06-11")]), "feriado"] = 1.0
    assert _cierra(df) == []


def test_por_dia_el_rango_depende_del_dia_de_la_semana():
    """Al validar, «mañana» era siempre domingo, que se cierra: su rango salía de ancho cero."""
    a = _ajustes(frecuencia="diaria", horizonte=7)
    m, azar = pronostico.Pronosticador(a, "hgb"), np.random.default_rng(0)

    def tabla(corte: str, casos: int) -> pd.DataFrame:
        h = np.repeat(np.arange(1, 8), casos)
        t = pd.DataFrame({"horizonte": h, "f": pd.Timestamp(corte) + pd.to_timedelta(h, "D")})
        t["abre"] = t.f.dt.day_of_week != 6
        return t.assign(escala=10.0, prediccion=100.0 * t.abre)

    vistos = pd.concat([tabla(f"2026-05-{sabado:02d}", 40) for sabado in (2, 9, 16, 23)])
    vistos["real"] = vistos.prediccion + azar.normal(0, 10, len(vistos)) * vistos.abre
    m.aprender_bandas(vistos.reset_index(drop=True))
    r = m._con_bandas(tabla("2026-06-02", 1))  # un martes
    ancho = r.alto - r.bajo
    assert ancho[~r.abre].max() < 1 and ancho[r.abre].min() > 15

    # Con pocos casos por día se usa el rango de todos, y con muy pocos no se promete ninguno.
    m.aprender_bandas(vistos.head(7 * 40).iloc[::4].reset_index(drop=True))
    assert (m._con_bandas(tabla("2026-06-02", 1)).alto[r.abre] > 100).all()
    m.aprender_bandas(vistos.head(10))
    assert "alto" not in m._con_bandas(tabla("2026-06-02", 1))


def test_lightgbm(caso):
    pytest.importorskip("lightgbm")
    p, receta, _, df = caso("lightgbm")
    pd.testing.assert_frame_equal(
        _correr(p, receta, df), _correr(p, receta, _series_nuevas(_basura(df))), check_exact=True
    )
