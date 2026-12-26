"""``src/variables.py``: lo que mira el futuro o toca el objetivo se detiene antes de entrenar."""

from __future__ import annotations

import textwrap

import numpy as np
import pandas as pd
import pytest
from conftest import _yaml_clientes, _yaml_demanda, datos_clientes, datos_demanda

from mlsas import config, datos, variables
from mlsas.errores import ErrorDatos


def _codigo(cuerpo: str) -> str:
    cuerpo = textwrap.indent(textwrap.dedent(cuerpo).strip(), "    ")
    return (
        "import numpy as np\nimport pandas as pd\n\n\ndef construir(df, contexto):\n"
        f"    serie = df.groupby(list(contexto.entidad))\n{cuerpo}\n    return df\n"
    )


@pytest.fixture
def base(tmp_path):
    """``base("pronostico")`` devuelve (tipo, sección datos, tabla normalizada)."""

    def crear(tipo: str = "pronostico", series: int = 6, **cambios):
        c = _yaml_demanda() if tipo == "pronostico" else _yaml_clientes(tipo)
        c["datos"].update(cambios)
        d = config.desde_dict(c, tmp_path).datos
        crudo = datos_demanda(series=series) if tipo == "pronostico" else datos_clientes()
        azar = np.random.default_rng(1)
        crudo["PRECIO"] = azar.normal(100, 5, len(crudo))
        crudo.loc[azar.random(len(crudo)) < 0.02, "PRECIO"] = np.nan
        return tipo, d, datos.normalizar(d, crudo)

    return crear


def _fuga(base, cuerpo: str) -> dict[str, str]:
    tipo, d, df = base
    return {x.donde: x.mensaje for x in variables.buscar_fuga(_codigo(cuerpo), d, df, tipo)}


BUENAS = [
    "pass",
    "df['x'] = serie['precio'].shift(1)",
    "df['x'] = serie['precio'].transform(lambda s: s.rolling(4, min_periods=1).mean())",
    "df['x'] = df.groupby(contexto.fecha)['precio'].transform('median')",
    "df['Precio_Rel'] = df['precio'] / 2",
    "df = df.sample(frac=1, random_state=0)",
]
MALAS = [
    "df['x'] = serie['precio'].shift(-1)",
    "df['x'] = df['precio'] / df['precio'].mean()",
    "df['x'] = serie['precio'].bfill()",
    "df['x'] = serie['precio'].transform('max')",
    "df['x'] = serie['precio'].transform(lambda s: s.rolling(3, center=True).mean())",
]


@pytest.mark.parametrize("cuerpo", BUENAS)
@pytest.mark.parametrize("tipo", ["pronostico", "clasificacion"])
def test_variables_correctas(base, tipo, cuerpo):
    assert _fuga(base(tipo), cuerpo) == {}


@pytest.mark.parametrize("cuerpo", MALAS)
@pytest.mark.parametrize(("tipo", "series"), [("pronostico", 6), ("pronostico", 1),
                                              ("clasificacion", 0)])  # fmt: skip
def test_variables_que_miran_el_futuro(base, tipo, series, cuerpo):
    assert "información futura" in _fuga(base(tipo, series=series or 6), cuerpo)["x"]


def test_variables_que_salen_del_objetivo(base):
    b = base("clasificacion")
    assert "a partir del objetivo" in _fuga(b, "df['x'] = df.get('cancela', 0) * 2")["x"]
    tasa = _fuga(b, "df['x'] = serie['cancela'].shift(1)")
    assert "no funciona sin el objetivo" in tasa["src/variables.py"]


def test_conocidas_futuro(base):
    b = base(conocidas_futuro=["promo", "x"])
    assert _fuga(b, "df['x'] = serie['promo'].shift(-1)") == {}, "la promoción ya se conoce"
    assert "aún no existen" in _fuga(b, "df['x'] = serie['unidades'].shift(1)")["x"]
    # En clasificación esa lista no significa nada: no puede servir para saltarse la prueba.
    b = base("clasificacion", conocidas_futuro=["x"])
    assert "información futura" in _fuga(b, "df['x'] = serie['uso'].shift(-1)")["x"]


@pytest.mark.parametrize(
    ("cuerpo", "dice"),
    [
        ("df['unidades'] = df['unidades'].clip(upper=10)", "cambió la columna objetivo"),
        ("df['unidades'] = serie['unidades'].shift(1)", "cambió la columna objetivo"),
        ("df = df.drop(columns='unidades')", "quitó las columnas unidades"),
        ("df = df.set_index('semana')", "quitó las columnas semana"),
        ("df = df[df['precio'] > 100]", "número de filas"),
        ("df = pd.concat([df, df.head(1)])", "número de filas"),
        ("df['semana'] = df['semana'] + pd.Timedelta(days=7)", "valores de la llave"),
        ("df = pd.concat([df, df[['precio']]], axis=1)", "repetidas: precio"),
        ("df['PRECIO'] = 1", "repetidas: precio"),
        ("df['x'] = df['costo']", "'costo', que no está en la base"),
        ("df['x'] = 1 / 0", "ZeroDivisionError"),
        ("return None", r"return df"),
    ],
)
def test_construir_no_rompe_la_tabla(base, cuerpo, dice):
    _, d, df = base()
    with pytest.raises(ErrorDatos, match=dice):
        variables.aplicar(_codigo(cuerpo), d, df)


@pytest.mark.parametrize(
    ("cuerpo", "linea"),
    [
        ("df['x'] = (df['plan'] + ' de Ana').astype(float)", "ValueError"),
        ("df['x'] = df['cliente'].map(lambda v: {'Ana': 1}[v])", "KeyError"),
    ],
)
def test_una_falla_dice_la_linea_y_no_repite_el_dato(base, cuerpo, linea):
    _, d, df = base("clasificacion")
    df["cliente"], df["plan"] = "4111-1111", "Zutano"
    with pytest.raises(ErrorDatos) as e:
        variables.aplicar(_codigo(cuerpo), d, df)
    assert linea in str(e.value) and f"en la línea 7: {cuerpo}" in str(e.value)
    assert "4111" not in str(e.value) and "Zutano" not in str(e.value)


def test_codigo_que_no_carga(base):
    _, d, df = base()
    with pytest.raises(ErrorDatos, match="no se pudo cargar"):
        variables.aplicar("def construir(df, contexto)\n", d, df)
    with pytest.raises(ErrorDatos, match="no define la función"):
        variables.aplicar("x = 1\n", d, df)


def test_aplicar_no_toca_la_base_y_limpia_lo_que_agrega(base):
    _, d, df = base()
    antes = df.copy()
    r = variables.aplicar(
        _codigo("df['Razon'] = df['precio'] / 0\ndf['alto'] = df['precio'] > 100"), d, df
    )
    pd.testing.assert_frame_equal(df, antes)
    pd.testing.assert_frame_equal(r[antes.columns], antes)
    assert r.razon.isna().all() and set(r.alto) == {0.0, 1.0}


def test_sospechosas(base):
    _, _, df = base("clasificacion")
    y, azar = df.cancela, np.random.default_rng(0)
    df["casi_igual"] = -y + azar.normal(0, 0.01, len(df))
    df["dias_de_baja"] = pd.Series(azar.random(len(df))).where(y == 1)
    df["constante"] = 1.0
    columnas = ["casi_igual", "dias_de_baja", "constante", "uso", "precio"]
    h = variables.sospechosas(df, y, columnas, "clasificacion")
    assert [x.donde for x in h] == ["casi_igual", "dias_de_baja"]
    # Una categoría también delata; un código distinto por fila no prueba nada.
    df["estado"] = pd.Series("BAJA", df.index).where(y == 1)
    df["folio"] = [f"F{i}" for i in range(len(df))]
    h = variables.sospechosas(df, y, ["estado", "folio", "plan"], "clasificacion")
    assert [x.donde for x in h] == ["estado"]
    h = variables.sospechosas(df.assign(x=df.gasto**3), df.gasto, ["x", "uso"], "regresion")
    assert [x.donde for x in h] == ["x"]
