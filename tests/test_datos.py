"""La base: el mismo código siempre es la misma categoría, y lo raro se dice antes de entrenar."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from conftest import _yaml_clientes, _yaml_demanda, datos_clientes, datos_demanda

from mlsas import config, datos
from mlsas.errores import DatosNoListos, ErrorDatos

SD = datos.SIN_DATO


def _p(tmp_path, tipo: str = "clasificacion", **cambios) -> config.Proyecto:
    c = _yaml_demanda() if tipo == "pronostico" else _yaml_clientes(tipo)
    c["datos"].update(cambios)
    return config.desde_dict(c, tmp_path)


def _validar(p, df, corte=None, **opciones) -> dict[str, str]:
    corte = p.periodo(corte or ("2025-07-07" if p.es_pronostico else "2025-02"))
    base = datos.normalizar(p.datos, df)
    return {x.donde: str(x) for x in datos.validar(p.datos, base, p.tipo, corte, **opciones)}


# --- textos ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("valores", "esperado"),
    [
        ([1, 2], ["1", "2"]),
        ([1.0, None], ["1", SD]),
        (["1", "1.0", " 1 ", "01", "", None], ["1", "1", "1", "01", SD, SD]),
        ([True, False], ["1", "0"]),
        (pd.Series([True, False, None], dtype=object), ["1", "0", SD]),
        (pd.Series([Decimal("1.00"), Decimal("1.50"), None], dtype=object), ["1", "1.5", SD]),
        (pd.Series([1, None], dtype="Int64"), ["1", SD]),
        ([12345678901234567, 1], ["12345678901234567", "1"]),
        ([1e20, 1.0], ["1e+20", "1"]),
        ([None, None], [SD, SD]),
        (pd.Series([date(2026, 1, 1)], dtype=object), ["2026-01-01"]),
        (pd.Series(["a", None], dtype="category"), ["a", SD]),
        ([" NORTE ", "Norte"], ["NORTE", "Norte"]),
        (["A\0", "A", "A\0b"], ["A\0", "A", "A\0b"]),
    ],
)
def test_texto_clave(valores, esperado):
    serie = valores if isinstance(valores, pd.Series) else pd.Series(valores)
    serie = serie.rename("x").set_axis(range(5, 5 + len(serie)))  # como al filtrar una tabla
    texto = datos.texto_clave(serie)
    assert list(texto) == esperado and texto.dtype == object
    assert texto.name == "x" and texto.index.equals(serie.index)


# --- normalizar -----------------------------------------------------------------------------


def test_normalizar_da_lo_mismo_con_mayusculas_y_otro_orden(tmp_path):
    p = _p(tmp_path)
    crudo = datos_clientes(meses=4, clientes=20)
    base = datos.normalizar(p.datos, crudo)
    assert list(base.columns) == [c.lower() for c in crudo.columns]
    assert list(base.index) == list(range(len(crudo)))
    otra = crudo.sample(frac=1, random_state=1).rename(columns=str.title)
    otra["Cliente"] = otra["Cliente"].astype(float)
    pd.testing.assert_frame_equal(datos.normalizar(p.datos, otra), base)
    pd.testing.assert_frame_equal(datos.normalizar(p.datos, base), base)


def test_los_objetos_sueltos_recuperan_su_tipo(tmp_path):
    df = datos_clientes(meses=1, clientes=4)
    valores = {
        "DECIMAL": [Decimal("1.5"), None, Decimal("2"), Decimal("3")],
        "LOGICO": [True, None, False, True],
        "VACIA": [None] * 4,
        "INFINITO": [np.inf, 1.0, -np.inf, 2.0],
        "BAJA": [date(2026, 1, 1), None, date(9999, 12, 31), date(2026, 1, 2)],
        "TEXTO": ["a", "b", None, "c"],
    }
    for nombre, v in valores.items():
        df[nombre] = pd.Series(v, dtype=object)
    base = datos.normalizar(_p(tmp_path).datos, df)
    esperado = {
        "decimal": [1.5, None, 2, 3], "logico": [1, None, 0, 1], "vacia": [None] * 4,
        "infinito": [None, 1, None, 2],
    }  # fmt: skip
    for nombre, v in esperado.items():
        np.testing.assert_array_equal(base[nombre], np.array(v, dtype=float), nombre)
    assert pd.api.types.is_datetime64_any_dtype(base.baja)
    assert not pd.api.types.is_numeric_dtype(base.texto)


def test_columnas_que_faltan_o_se_repiten(tmp_path):
    p, df = _p(tmp_path), datos_clientes(meses=2, clientes=5)
    with pytest.raises(ErrorDatos, match="no trae las columnas cliente"):
        datos.normalizar(p.datos, df.drop(columns="CLIENTE"))
    with pytest.raises(ErrorDatos, match="repetidas: uso"):
        datos.normalizar(p.datos, df.assign(uso=1))


def test_objetivo_con_coma_decimal_no_se_vuelve_vacio(tmp_path):
    p, df = _p(tmp_path, "regresion"), datos_clientes(meses=2, clientes=5)
    df["GASTO"] = [f"{v:.2f}" for v in df.GASTO]
    assert datos.normalizar(p.datos, df).gasto.notna().all()
    df.loc[0, "GASTO"] = " . "
    assert datos.normalizar(p.datos, df).gasto.isna().sum() == 1
    df["GASTO"] = "12,5"
    with pytest.raises(ErrorDatos, match="'gasto' trae 10 valores que no son números"):
        datos.normalizar(p.datos, df)


# --- validar --------------------------------------------------------------------------------


@pytest.mark.parametrize("tipo", ["pronostico", "clasificacion", "regresion"])
def test_una_base_buena_no_tiene_hallazgos(tmp_path, tipo):
    p = _p(tmp_path, tipo)
    assert _validar(p, datos_demanda() if tipo == "pronostico" else datos_clientes()) == {}


@pytest.mark.parametrize(
    ("romper", "donde", "dice"),
    [
        (lambda d: d.assign(MES=d.MES.dt.strftime("%d/%m/%Y")), "mes", "no se entiende"),
        (lambda d: d.assign(CLIENTE=d.CLIENTE.where(d.CLIENTE > 2)), "cliente", "identificador"),
        (lambda d: pd.concat([d, d.head(3)]), "llave", "3 filas repiten"),
        (lambda d: d.drop(columns="PLAN"), "plan", "no viene"),
        (lambda d: d[d.MES < "2025-02-01"], "mes", "llegan hasta 2025-01"),
        (lambda d: d.assign(CANCELA=1), "cancela", "mismo valor"),
        (lambda d: d.assign(CANCELA=d.USO), "cancela", "0 o 1"),
        (lambda d: d.assign(CANCELA=np.nan), "cancela", "ningún valor"),
        (lambda d: d.head(0), "filas", "vacía"),
    ],
)
def test_errores_de_la_base(tmp_path, romper, donde, dice):
    h = _validar(_p(tmp_path), romper(datos_clientes()))
    assert "[ERROR]" in h[donde] and dice in h[donde]


@pytest.mark.parametrize(
    ("romper", "donde", "dice"),
    [
        (lambda d: d.assign(X=np.nan), "x", "completamente vacía"),
        (lambda d: d.assign(X=5), "x", "un solo valor"),
        (lambda d: d.assign(X=d.USO), "x", "idéntica a 'uso'"),
        (lambda d: d.assign(USO=d.USO.mask(d.CLIENTE < 9, -9999)), "uso", "-9,999"),
        (lambda d: d.assign(PLAN=d.PLAN + " CrÃ©dito"), "plan", "acentos"),
        (lambda d: d[(d.MES < "2025-02-01") | (d.CLIENTE < 50)], "filas", "incompleta"),
        (lambda d: d[d.MES != "2024-06-01"], "períodos", "1 de los 14 no trae ninguna fila"),
        (lambda d: d.assign(MES=d.MES + pd.DateOffset(months=1)), "mes", "posteriores"),
        (lambda d: d.drop(columns="GASTO"), "gasto", "¿Está bien escrita?"),
    ],
)
def test_avisos_de_la_base(tmp_path, romper, donde, dice):
    h = _validar(_p(tmp_path), romper(datos_clientes()))
    assert "[AVISO]" in h[donde] and dice in h[donde]


def test_dos_columnas_con_los_mismos_valores_en_otro_orden_no_son_iguales(tmp_path):
    df = datos_clientes()
    df["A"], df["B"] = np.arange(len(df)) % 4 == 0, np.arange(len(df)) % 4 == 1
    assert _validar(_p(tmp_path), df) == {}


def test_conocidas_futuro_necesita_filas_futuras(tmp_path):
    p, df = _p(tmp_path, "pronostico", conocidas_futuro=["promo"]), datos_demanda()
    assert "después del corte" in _validar(p, df)["promo"]
    assert _validar(p, df, "2025-06-30") == {}
    assert "no es un número" in _validar(p, df.assign(PROMO=df.ZONA), "2025-06-30")["promo"]


def _panaderias(hasta: str = "2026-06-13", tiendas: int = 12) -> pd.DataFrame:
    """Ventas por día que cierran los domingos y el sábado venden en la mitad de las tiendas."""
    azar = np.random.default_rng(3)
    dias = pd.date_range("2026-03-02", hasta)
    filas = [
        (dia, tienda, float(azar.poisson(30)))
        for dia in dias[dias.day_of_week != 6]
        for tienda in range(tiendas)
        if dia.day_of_week != 5 or tienda % 2
    ]
    return pd.DataFrame(filas, columns=["DIA", "TIENDA", "UNIDADES"])


def _diario(tmp_path, **cambios) -> config.Proyecto:
    c = _yaml_demanda()
    c["datos"] = {"entidad": ["tienda"], "fecha": "dia", "objetivo": "unidades"}
    c["datos"] |= {"frecuencia": "diaria", **cambios}
    return config.desde_dict(c, tmp_path)


def test_un_dia_en_que_siempre_se_cierra_no_es_un_atraso(tmp_path):
    p, df = _diario(tmp_path), _panaderias()
    for corte in ("2026-06-13", "2026-06-14"):  # sábado y domingo
        assert _validar(p, df, corte) == {}
    assert "llegan hasta 2026-06-13" in _validar(p, df, "2026-06-15")["dia"]
    # Cada día se compara con su mismo día: el sábado normal son 6 tiendas, y el lunes 12.
    assert _validar(p, _panaderias("2026-06-15"), "2026-06-15") == {}
    lunes = _panaderias("2026-06-15").iloc[:-6]
    assert "trae 6 filas y lo normal son 12" in _validar(p, lunes, "2026-06-15")["filas"]
    # Tampoco cuando la base trae los días que vienen, con sus feriados y sin ventas.
    p = _diario(tmp_path, conocidas_futuro=["feriado"])
    dias = pd.date_range("2026-03-02", "2026-06-21")
    todas = pd.MultiIndex.from_product([dias, range(12)], names=["DIA", "TIENDA"])
    avisado = df.set_index(["DIA", "TIENDA"]).reindex(todas).reset_index()
    avisado["FERIADO"] = (avisado.DIA.dt.day == 15).astype(float)
    assert _validar(p, avisado, "2026-06-14") == {}
    assert "hasta 2026-06-13" in _validar(p, avisado, "2026-06-15")["unidades"]


def test_si_se_vende_poco_una_semana_vacia_no_alarma_en_cada_corrida(tmp_path):
    p, azar = _p(tmp_path, "pronostico"), np.random.default_rng(2)
    semanas = pd.date_range("2024-01-01", "2025-06-30", freq="7D")
    df = pd.MultiIndex.from_product([semanas, ["P1", "P2"]], names=["SEMANA", "PRODUCTO"])
    df = df.to_frame(index=False).assign(BODEGA="B1", PROMO=0.0, ZONA="N")
    df["UNIDADES"] = (azar.random(len(df)) < 0.5).astype(float)
    df.loc[df.SEMANA >= "2025-06-23", "UNIDADES"] = 0.0
    assert "períodos" in _validar(p, df, "2025-06-30")
    assert "períodos" not in _validar(p, df, "2025-06-30", en_marcha=True)
    # Si nunca había pasado, sí: puede ser una carga que falta.
    df.loc[df.SEMANA < "2025-06-23", "UNIDADES"] = 5.0
    aviso = _validar(p, df, "2025-06-30", en_marcha=True)["períodos"]
    assert "2 de los últimos 2" in aviso and "salvo que pase cada año" in aviso


def test_una_columna_conocida_a_futuro_necesita_las_filas_sin_venta(tmp_path):
    p, df = _diario(tmp_path, conocidas_futuro=["feriado"]), _panaderias("2026-06-20")
    fechas = pd.to_datetime(["2026-04-02", "2026-04-03", "2026-05-01", "2026-06-19"])
    feriado = df.DIA.isin(fechas)
    df = df.assign(FERIADO=feriado.astype(float))
    df["UNIDADES"] = df.UNIDADES.mask((df.DIA > "2026-06-13") | feriado)
    assert _validar(p, df, "2026-06-13") == {}  # tampoco pregunta por lo que ya se le dijo
    assert _validar(p, df, "2026-05-02", en_marcha=True) == {}
    falta = df.assign(UNIDADES=df.UNIDADES.mask(df.DIA == "2026-06-03"))
    aviso = _validar(p, falta, "2026-06-13")["períodos"]
    assert "1 de los 104 no trae movimiento (2026-06-03)" in aviso
    # Nadie vendió en los feriados: sin su fila, la columna nunca vale 1 en la historia.
    sin_filas = df[~(feriado & (df.DIA < "2026-06-13"))]
    aviso = _validar(p, sin_filas, "2026-06-13")["feriado"]
    assert "vale lo mismo en todas las filas" in aviso and "necesitan su fila" in aviso
    assert "feriado" not in _validar(p, sin_filas, "2026-06-13", en_marcha=True)
    # La promoción de cada producto se deduce de otra bodega; la de cada serie, no.
    p, df = _p(tmp_path, "pronostico", conocidas_futuro=["promo"]), datos_demanda()
    ultima = df.SEMANA > "2025-06-30"
    recortada = df[(np.arange(len(df)) % 7 != 1) | ultima]
    aviso = _validar(p, recortada, "2025-06-30")["promo"]
    assert "en el 14% de los períodos" in aviso and "una fila por cada período" in aviso
    pareja = recortada.assign(PROMO=recortada.SEMANA.dt.month.eq(5).astype(float))
    assert "promo" not in _validar(p, pareja, "2025-06-30")


def test_un_cierre_general_se_dice_y_no_cuenta_como_cero(tmp_path):
    df = _panaderias()
    feriado = df.DIA == "2026-06-03"
    en_cero = df.assign(UNIDADES=df.UNIDADES.mask(feriado, 0))
    for tabla in (df[~feriado], en_cero):
        aviso = _validar(_diario(tmp_path), tabla, "2026-06-13")["períodos"]
        assert "1 de los 104 no trae movimiento (2026-06-03)" in aviso
        assert "no cuenta como venta cero" in aviso
        # En cada corrida sólo se dice el que acaba de pasar.
        aviso = _validar(_diario(tmp_path), tabla, "2026-06-05", en_marcha=True)["períodos"]
        assert "1 de los últimos 4 no trae movimiento (2026-06-03)" in aviso
        assert _validar(_diario(tmp_path), tabla, "2026-06-13", en_marcha=True) == {}
    aviso = _validar(_diario(tmp_path, rellenar="nada"), df[~feriado], "2026-06-13")["períodos"]
    assert "no trae ninguna fila (2026-06-03)" in aviso and "venta cero" not in aviso
    # Con pocas tiendas no se sabe si cerraron o si nadie compró.
    pocas = _panaderias(tiendas=8)
    assert _validar(_diario(tmp_path), pocas[pocas.DIA != "2026-06-03"], "2026-06-13") == {}
    # Por semana o por mes se dicen todos, y los más recientes.
    p, df = _p(tmp_path, "pronostico"), datos_demanda()
    faltan = df[~df.SEMANA.isin(pd.to_datetime(["2025-01-06", "2025-06-30"]))]
    assert (
        "2 de los 80 no traen movimiento (2025-01-06, 2025-06-30)"
        in _validar(p, faltan)["períodos"]
    )


def test_por_dia_las_filas_normales_son_las_de_semanas_completas(tmp_path):
    p, df = _diario(tmp_path), _panaderias()
    normal = datos.referencia(p.datos, datos.normalizar(p.datos, df), True)["filas_por_periodo"]
    assert 10.5 < normal < 11.5  # cinco días con 12 tiendas y uno con 6


def _con_futuro(corte: str = "2025-06-09") -> pd.DataFrame:
    """La base de la plantilla: después del corte hay filas con la promoción y sin ventas."""
    df = datos_demanda()
    return df.assign(UNIDADES=df.UNIDADES.mask(df.SEMANA > corte))


def test_un_corte_sin_cargar_no_pasa_por_ventas_en_cero(tmp_path):
    p = _p(tmp_path, "pronostico", conocidas_futuro=["promo"])
    assert _validar(p, _con_futuro(), "2025-06-09") == {}
    h = _validar(p, _con_futuro(), "2025-06-16")
    assert "[ERROR]" in h["unidades"] and "hasta 2025-06-09" in h["unidades"]
    # A medias: faltan series completas, o están todas pero con parte de la semana.
    df = _con_futuro()
    ultima = df.SEMANA == "2025-06-09"
    faltan = df.assign(UNIDADES=df.UNIDADES.mask(ultima & (df.BODEGA != "B0")))
    assert "el último período trae 4 filas" in _validar(p, faltan, "2025-06-09")["filas"]
    parte = df.assign(UNIDADES=df.UNIDADES.mask(ultima, df.UNIDADES * 0.3))
    aviso = _validar(p, parte, "2025-06-09")["unidades"]
    assert "[AVISO]" in aviso and "de lo normal" in aviso and "inicio_semana" in aviso


def test_objetivo_fuera_de_rango_y_negativo(tmp_path):
    h = _validar(_p(tmp_path, "regresion", objetivo_maximo=100), datos_clientes())
    assert "fuera del rango" in h["gasto"]
    devoluciones = datos_demanda().assign(UNIDADES=lambda d: d.UNIDADES - 9)
    h = _validar(_p(tmp_path, "pronostico"), devoluciones)
    assert "negativos" in h["unidades"]


def test_ultimo_con_objetivo(tmp_path):
    p, corte = _p(tmp_path, maduracion=2), config.Periodo.desde_texto("2025-02", "mensual")
    df = datos.normalizar(p.datos, datos_clientes())
    assert datos.ultimo_con_objetivo(p.datos, df, corte).etiqueta == "2024-12"
    # Aunque la fuente todavía no lo haya llenado del todo, manda lo más antiguo de los dos.
    df.loc[df.mes > "2024-10-01", "cancela"] = np.nan
    assert datos.ultimo_con_objetivo(p.datos, df, corte).etiqueta == "2024-10"
    un_mes = datos.normalizar(p.datos, datos_clientes().groupby("CLIENTE").tail(1))
    with pytest.raises(ErrorDatos, match="maduracion: 2"):
        datos.ultimo_con_objetivo(p.datos, un_mes, corte)


# --- resúmenes ------------------------------------------------------------------------------


def test_perfil_no_muestra_grupos_chicos_ni_sensibles(tmp_path):
    p = _p(tmp_path, sensibles=["PLAN"])
    df = datos_clientes(meses=2, clientes=30).assign(SEDE="Centro", RARO=np.nan)
    df.loc[0, "SEDE"] = "Persona única"
    df.loc[:4, "RARO"] = [7001.5, 7002.5, 7003.5, 7004.5, 7005.5]
    perfil = datos.perfil(p.datos, datos.normalizar(p.datos, df))
    ficha = {x["columna"]: x for x in perfil["columnas"]}
    assert ficha["plan"]["rol"] == "sensible" and "frecuentes" not in ficha["plan"]
    assert ficha["sede"]["frecuentes"] == {"Centro": 59}
    assert ficha["raro"]["media"] is None and "p50" not in ficha["raro"]
    texto = json.dumps(perfil, ensure_ascii=False)
    assert not any(x in texto for x in ("única", "700"))
    assert (ficha["mes"]["desde"], ficha["mes"]["hasta"]) == ("2024-01", "2024-02")


def test_el_vacio_de_una_categoria_cuenta_como_vacio(tmp_path):
    """Al normalizar queda como «(sin dato)»: se guardaba 0% y después alarmaba sin motivo."""
    p = _p(tmp_path)
    df = datos_clientes(meses=2, clientes=60)
    df["PLAN"] = df["PLAN"].where(df["CLIENTE"] % 3 > 0)
    base = datos.normalizar(p.datos, df)
    ficha = {x["columna"]: x for x in datos.perfil(p.datos, base)["columnas"]}["plan"]
    assert ficha["vacios"] == pytest.approx(1 / 3, abs=1e-3) and ficha["distintos"] == 2
    assert set(ficha["frecuentes"]) == {"A", "B"}
    guardado = datos.referencia(p.datos, base)["columnas"]["plan"]
    assert guardado["vacios"] == pytest.approx(1 / 3)
    [enero, _] = datos.columna_por_periodo(p.datos, base, "plan")
    assert (enero["vacios"], enero["distintos"]) == (pytest.approx(1 / 3, abs=1e-3), 2)
    dichos = _validar(p, df.assign(PLAN=None))
    assert "viene completamente vacía" in dichos["plan"]


@pytest.mark.parametrize("pocos", [3, 10])
def test_pocas_personas_con_muchos_meses_siguen_siendo_pocas(tmp_path, pocos):
    """Diez clientes en 24 meses son 240 filas, pero cada valor señala a uno de ellos."""
    p = _p(tmp_path)
    df = datos.normalizar(p.datos, datos_clientes(meses=24, clientes=40))
    chico = df["cliente"].isin(df["cliente"].unique()[:pocos])
    df["sector"] = np.where(chico, "Minería", "Comercio")
    df["bono"] = np.where(chico, 7001.0 + np.arange(len(df)) % 7, np.nan)
    assert chico.sum() == 24 * pocos

    perfil = {x["columna"]: x for x in datos.perfil(p.datos, df)["columnas"]}
    assert set(perfil["sector"]["frecuentes"]) == {"Comercio"}
    assert perfil["bono"]["media"] is None and "p50" not in perfil["bono"]

    guardado = datos.referencia(p.datos, df)["columnas"]
    assert set(guardado["sector"]["partes"]) == {"Comercio"}
    assert guardado["bono"] == {"vacios": pytest.approx(1 - pocos / 40), "tipo": "pocos",
                                "partes": {}}  # fmt: skip


def test_en_pronostico_cada_fila_cuenta(tmp_path):
    """Un pronóstico de cuatro bodegas es normal, y ninguna es una persona."""
    p = _p(tmp_path, "pronostico")
    df = datos.normalizar(p.datos, datos_demanda())
    df = df[df.groupby(p.datos.entidad).ngroup() < 4]
    ficha = {x["columna"]: x for x in datos.perfil(p.datos, df, pronostico=True)["columnas"]}
    assert ficha["unidades"]["media"] is not None and ficha["zona"]["frecuentes"]
    guardado = datos.referencia(p.datos, df, pronostico=True)["columnas"]
    assert guardado["zona"]["partes"]


def test_perfil_y_referencia_aguantan_una_base_rota(tmp_path):
    p = _p(tmp_path)
    for df in (datos_clientes().assign(MES="ayer"), datos_clientes().head(0)):
        base = datos.normalizar(p.datos, df)
        ficha = {x["columna"]: x for x in datos.perfil(p.datos, base)["columnas"]}
        assert ficha["mes"]["desde"] is None
        assert datos.referencia(p.datos, base)["filas"] == len(base)


def test_referencia_no_guarda_sensibles_ni_excluidas(tmp_path):
    p = _p(tmp_path, sensibles=["plan"], excluir=["gasto"])
    r = datos.referencia(p.datos, datos.normalizar(p.datos, datos_clientes()))
    assert set(r["columnas"]) == {"uso", "quejas", "cancela"}
    for ficha in r["columnas"].values():
        partes = ficha["partes"]
        assert sum(partes.values() if isinstance(partes, dict) else partes) == pytest.approx(1)


# --- disco ----------------------------------------------------------------------------------


def test_cargar(crear_proyecto):
    p = crear_proyecto("clasificacion")
    base = datos.cargar(p, "historia")
    assert (base.corte.etiqueta, base.manifiesto["filas"]) == ("2025-02", len(base.df))
    (p.ruta("datos", "crudo", "historia") / "copia vieja").mkdir()
    assert [str(c) for c in datos.cortes_disponibles(p, "historia")] == ["2025-02"]
    with pytest.raises(DatosNoListos, match="corte 2025-03"):
        datos.cargar(p, "historia", p.periodo("2025-03"))
    with pytest.raises(DatosNoListos, match="mlsas extraer --conjunto otro"):
        datos.cargar(p, "otro")


@pytest.mark.parametrize("nombre", ["base.parquet", "manifiesto.json"])
def test_un_archivo_a_medio_copiar_se_explica(crear_proyecto, nombre):
    p = crear_proyecto("regresion")
    archivo = p.ruta("datos/crudo/historia/2025-02", nombre)
    archivo.write_bytes(archivo.read_bytes()[:20])
    with pytest.raises(ErrorDatos, match="dañados o incompletos.*\n.*--corte 2025-02"):
        datos.cargar(p, "historia")
