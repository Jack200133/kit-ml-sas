"""¿El modelo sigue sirviendo? Que mida lo que se entregó y que no dé alarmas falsas."""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from mlsas import campeon, datos, monitoreo, prediccion
from mlsas.errores import ErrorConfiguracion

CORTE = "2025-06"


def _base(p, corte: str = CORTE):
    return p.ruta("datos/crudo/historia", corte, "base.parquet")


def _cambiar(p, cambio, corte: str = CORTE) -> None:
    """Aplica ``cambio`` a las filas del último período de la base de ``corte``."""
    df = pd.read_parquet(_base(p, corte))
    ultimas = df["MES"] == df["MES"].max()
    pd.concat([df[~ultimas], cambio(df[ultimas].copy())]).to_parquet(_base(p, corte))


def _revisar(p, corte: str = CORTE) -> dict:
    return monitoreo.monitorear(p, p.periodo(corte))


# --- 1. ¿acierta? ---------------------------------------------------------------------------


@pytest.mark.parametrize("tipo", ["pronostico", "regresion", "clasificacion"])
def test_un_modelo_sano_no_da_alarmas(con_modelo, tipo):
    p = con_modelo(tipo)
    for corte in sorted(x.name for x in p.ruta("datos/crudo/historia").iterdir())[1:]:
        r = _revisar(p, corte)
        assert (r["estado"], r["recomendacion"], r["alertas"]) == ("bien", "nada", [])
        d = r["desempeno"]
        assert d["valor"] is not None and d["base"] is not None and d["fuente"] == "recalculada"
        # Sólo cuenta lo posterior al entrenamiento.
        assert p.periodo(d["periodos"][0]["periodo"]) > p.periodo(r["campeon"]["entrenado_hasta"])
        assert {x.name for x in r["carpeta"].iterdir()} >= {
            "monitoreo.json",
            "reporte.html",
            "resumen.md",
        }


def test_un_modelo_recien_puesto_no_se_juzga(con_modelo):
    p = con_modelo("regresion")
    r = _revisar(p, "2025-02")  # el mismo corte con que se entrenó
    assert (r["estado"], r["recomendacion"], r["alertas"]) == ("sin_evaluar", "esperar", [])
    texto = (r["carpeta"] / "resumen.md").read_text(encoding="utf-8")
    assert texto.lower().count("todavía no") == 1


@pytest.mark.parametrize("tipo, cortes", [("regresion", 4), ("pronostico", 2)])
def test_mide_lo_que_de_verdad_se_entrego(con_modelo, tipo, cortes):
    """Si lo entregado fue otro número, el error es el de ese número y no el recalculado."""
    p = con_modelo(tipo, monitoreo={"periodos_evaluacion": 4})
    if tipo == "regresion":
        origenes, corte = ["2025-04", CORTE], CORTE
    else:
        origenes, corte = ["2025-08-04"], "2025-09-01"
    antes = _revisar(p, corte)["desempeno"]
    for origen in origenes:
        prediccion.predecir(p, p.periodo(origen))
        archivo = p.ruta("datos/salida", origen, "predicciones.parquet")
        df = pd.read_parquet(archivo)
        df.assign(prediccion=df["prediccion"] + 50).to_parquet(archivo, index=False)
    ahora = _revisar(p, corte)["desempeno"]
    assert ahora["filas"] == antes["filas"] and ahora["base"] == antes["base"]
    if tipo == "pronostico":  # las cuatro semanas salieron de una sola entrega
        assert ahora["fuente"] == "entregada" and ahora["valor"] > antes["valor"] * 2
        return
    assert ahora["fuente"] == "entregada y recalculada"
    por_mes = {x["periodo"]: x["modelo"] for x in ahora["periodos"]}
    recalculado = {x["periodo"]: x["modelo"] for x in antes["periodos"]}
    assert por_mes["2025-04"] > 40 and por_mes["2025-06"] > 40
    assert por_mes["2025-05"] == recalculado["2025-05"]


def test_lo_recalculado_respeta_el_rango_permitido(con_modelo):
    """Al entregar se recorta al rango; recalcular sin recortar mediría otro número."""
    p = con_modelo("regresion", datos={"objetivo_maximo": 130})
    calculado = _revisar(p)["desempeno"]["valor"]
    for corte in ("2025-04", CORTE):
        prediccion.predecir(p, p.periodo(corte))
    assert _revisar(p)["desempeno"]["valor"] == pytest.approx(calculado)


def test_no_juzga_con_resultados_que_aun_no_se_conocen(con_modelo):
    """Con maduración 1, los ceros del último mes son «todavía no se sabe», no «no canceló»."""
    p = con_modelo("clasificacion")
    antes = _revisar(p)["desempeno"]
    _cambiar(p, lambda x: x.assign(CANCELA=0.0))
    assert _revisar(p)["desempeno"] == antes
    assert antes["periodos"][-1]["periodo"] == "2025-05"


def test_la_linea_base_tampoco_ve_resultados_que_aun_no_se_conocian(con_modelo, monkeypatch):
    p = con_modelo("clasificacion")
    p.datos.maduracion = 2
    real, distancias = monitoreo.evaluar_base, set()

    def mirar(p, receta, df, corte, ultimo):
        distancias.add(corte.origen.distancia(corte.periodos[0]))
        return real(p, receta, df, corte, ultimo)

    monkeypatch.setattr(monitoreo, "evaluar_base", mirar)
    _revisar(p)
    assert distancias == {2}


def test_no_se_mide_donde_ya_conocia_parte_de_la_respuesta(con_modelo):
    p = con_modelo("clasificacion")
    modelo, _ = campeon.cargar(p)
    for madura in (1, 2):
        p.datos.maduracion = madura
        medidos = [x["periodo"] for x in _revisar(p)["desempeno"]["periodos"]]
        assert medidos[0] == str(modelo.entrenado_hasta.mas(madura))


def test_el_error_pasa_el_limite(con_modelo):
    p = con_modelo("regresion", metrica={"alerta": 0.5})
    r = _revisar(p)
    assert (r["estado"], r["recomendacion"]) == ("atencion", "reentrenar")
    assert "MAE" in r["alertas"][0] and "pasó el límite" in r["alertas"][0]
    assert "mlsas reentrenar" in r["recomendacion_texto"]


def _estropear(p, *meses: str) -> None:
    """Triplica el resultado real de esos meses, como si se hubieran cargado mal."""
    df = pd.read_parquet(_base(p))
    malo = df["MES"].isin([pd.Timestamp(f"{m}-01") for m in meses])
    df.loc[malo, "GASTO"] *= 3
    df.to_parquet(_base(p))


def test_un_solo_periodo_malo_se_investiga_y_dos_ya_son_tendencia(con_modelo):
    """Una carga a medias se ve igual que un modelo malo, y reentrenar con ella lo empeora."""
    p = con_modelo("regresion")
    _estropear(p, "2025-05")
    r = _revisar(p)
    assert (r["estado"], r["recomendacion"]) == ("atencion", "revisar_datos")
    assert "un solo período, 2025-05" in r["recomendacion_texto"]
    assert "un solo período, 2025-05" in (r["carpeta"] / "resumen.md").read_text("utf-8")
    _estropear(p, "2025-06")
    r = _revisar(p)
    assert r["recomendacion"] == "reentrenar" and "período" not in r["recomendacion_texto"]


def test_con_un_solo_periodo_de_evaluacion_se_decide_con_ese(con_modelo):
    p = con_modelo("regresion", monitoreo={"periodos_evaluacion": 1})
    _estropear(p, "2025-06")
    assert _revisar(p)["recomendacion"] == "reentrenar"


def test_una_semana_en_cero_es_problema_de_los_datos(con_modelo):
    """Una semana entera sin que nadie venda casi siempre es una carga que no llegó."""
    p = con_modelo("pronostico")
    corte = "2025-09-01"
    df = pd.read_parquet(_base(p, corte))
    df.loc[df["SEMANA"] == pd.Timestamp(corte), "UNIDADES"] = 0
    df.to_parquet(_base(p, corte))
    r = _revisar(p, corte)
    assert r["recomendacion"] == "revisar_datos"
    assert any("no trae movimiento" in x and corte in x for x in r["alertas"])
    assert not any("movimiento" in x for x in r["avisos"])


def test_un_domingo_cerrado_no_cuenta_como_dia_malo(con_modelo, monkeypatch):
    """Dos domingos sin venta y un jueves mal cargado parecían una tendencia: a reentrenar."""
    p = con_modelo("pronostico", metrica={"alerta": 0.05}, monitoreo={"periodos_evaluacion": 14})
    p.datos.frecuencia = "diaria"
    dias = pd.date_range("2026-06-01", periods=14)
    abre = dias.day_of_week != 6
    tabla = pd.DataFrame({p.datos.fecha: dias, "real": 100.0 * abre, "prediccion": 0.3})
    tabla = tabla.assign(base=tabla.real * 1.5, entregada=False)
    tabla["prediccion"] += 101 * abre
    monkeypatch.setattr(monitoreo, "_evaluadas", lambda *_: tabla)
    monkeypatch.setattr(datos, "ultimo_con_objetivo", lambda *_: None)
    modelo = SimpleNamespace(receta=SimpleNamespace(preparar=lambda df: df))
    base = SimpleNamespace(df=None, corte=None)

    def malos() -> list[str]:
        d, _ = monitoreo._desempeno(p, modelo, {}, base, lambda _: None)
        return monitoreo._periodos_malos(p, d)

    assert malos() == []
    tabla.loc[dias == "2026-06-11", "real"] = 10.0
    assert malos() == ["2026-06-11"]
    tabla.loc[dias == "2026-06-09", "real"] = 0.0  # un martes en cero sí es raro
    assert malos() == ["2026-06-09", "2026-06-11"]


def test_un_sabado_con_menos_casos_no_es_una_alerta(con_modelo):
    p = con_modelo("regresion")
    p.datos.frecuencia = "diaria"
    casos = {5: 45, 6: 0}  # el sábado, la mitad; el domingo se cierra
    dias = pd.date_range("2026-04-01", "2026-06-13")
    filas = [(d, f"C{n}", n) for d in dias for n in range(casos.get(d.day_of_week, 100))]
    df = pd.DataFrame(filas, columns=["mes", "cliente", "uso"])
    modelo = SimpleNamespace(referencia=datos.referencia(p.datos, df))

    def alertas(df) -> list[str]:
        base = SimpleNamespace(df=df, corte=p.periodo("2026-06-13"))
        return [x for x in monitoreo._entradas(p, modelo, base)[1] if "filas por período" in x]

    assert alertas(df) == []
    [menos] = alertas(df[(df.mes < "2026-06-08") | (df.uso % 2 == 0)])
    assert "Llegan 50% menos filas" in menos


def test_sin_limite_de_alerta_usa_el_aceptable(con_modelo):
    p = con_modelo("regresion")
    p.metrica.alerta = None
    assert _revisar(p)["desempeno"]["limite"] == 12


def test_la_linea_base_gana(con_modelo):
    p = con_modelo("regresion")
    for corte in ("2025-04", CORTE):
        prediccion.predecir(p, p.periodo(corte))
        archivo = p.ruta("datos/salida", corte, "predicciones.parquet")
        df = pd.read_parquet(archivo)
        df.assign(prediccion=0.0).to_parquet(archivo, index=False)
    r = _revisar(p)
    assert any("línea base" in a for a in r["alertas"]) and r["recomendacion"] == "reentrenar"


def test_un_solo_periodo_no_basta_para_decir_que_gana_la_linea_base(con_modelo):
    p = con_modelo("regresion", metrica={"alerta": 1000})
    df = pd.read_parquet(_base(p))
    corte = p.ruta("datos/crudo/historia/2025-03")
    corte.mkdir()
    df[df["MES"] <= pd.Timestamp("2025-03-01")].to_parquet(corte / "base.parquet")
    prediccion.predecir(p, p.periodo("2025-03"))
    archivo = p.ruta("datos/salida/2025-03/predicciones.parquet")
    pd.read_parquet(archivo).assign(prediccion=0.0).to_parquet(archivo, index=False)
    r = _revisar(p, "2025-03")
    d = r["desempeno"]
    assert len(d["periodos"]) == 1 and d["base"] < d["valor"] and r["alertas"] == []


def test_si_ademas_cambiaron_los_datos_primero_se_revisan(con_modelo):
    p = con_modelo("regresion", metrica={"alerta": 0.5})
    _cambiar(p, lambda x: x.assign(USO=np.nan))
    r = _revisar(p)
    assert len(r["alertas"]) > 1 and r["recomendacion"] == "revisar_datos"
    assert "revisa primero la extracción" in r["recomendacion_texto"]


def test_un_dano_que_ya_paso_tambien_se_revisa_antes_de_reentrenar(con_modelo):
    """Hoy la columna viene bien, pero la base conserva los meses malos que se midieron."""
    p = con_modelo("regresion")
    df = pd.read_parquet(_base(p))
    malos = df["MES"].isin([pd.Timestamp("2025-04-01"), pd.Timestamp("2025-05-01")])
    df.loc[malos, "USO"] *= 100
    df.to_parquet(_base(p))
    r = _revisar(p)
    [alerta] = [a for a in r["alertas"] if a.startswith("uso")]
    assert alerta.startswith("uso, en 2025-04, 2025-05: cambió su distribución")
    assert alerta.endswith("100 veces mayores: ¿cambió la unidad?")
    assert r["recomendacion"] == "revisar_datos"
    estados = {x["columna"]: x["estado"] for x in r["entradas"]}
    assert estados["uso"] == "revisar" and estados["quejas"] == "normal"


def test_un_modelo_real_no_se_mide_con_datos_inventados(con_modelo):
    p = con_modelo("regresion")
    _base(p).with_name("manifiesto.json").write_text(json.dumps({"metodo": "simulado"}), "utf-8")
    with pytest.raises(ErrorConfiguracion, match="estos datos son los de práctica"):
        _revisar(p)


def test_lo_que_aviso_la_extraccion_llega_al_reporte(con_modelo):
    """Quien lee el reporte no abre los manifiestos: ahí se perdía una carga a medias."""
    p = con_modelo("regresion")
    ruta = _base(p).with_name("manifiesto.json")
    ruta.write_text(json.dumps({"avisos": ["En mayo entraron 40% menos filas."]}), "utf-8")
    r = _revisar(p)
    assert "En mayo entraron 40% menos filas." in r["avisos"]
    assert "40% menos filas" in (r["carpeta"] / "resumen.md").read_text("utf-8")


# --- 2. ¿los datos se parecen? --------------------------------------------------------------


@pytest.mark.parametrize(
    "cambio, esperado",
    [
        (lambda x: x.assign(PLAN="A"), "plan: cambió su distribución"),
        (lambda x: x.assign(USO=x["USO"].mask(x["CLIENTE"] < 60)), "uso: vacíos: 0% antes"),
        (lambda x: x.assign(PLAN="NUEVO"), "plan: 100% más de filas con valores nuevos"),
        (lambda x: x[x["CLIENTE"] < 60], "menos filas por período"),
        (lambda x: x.assign(QUEJAS=x["QUEJAS"] + 7), "quejas:"),
        (lambda x: x.assign(USO=x["USO"] / 100), "100 veces menores: ¿cambió la unidad?"),
        (lambda x: x.assign(USO=x["USO"] * 1000), "1,000 veces mayores: ¿cambió la unidad?"),
    ],
)
def test_detecta_cambios_en_la_entrada(con_modelo, cambio, esperado):
    p = con_modelo("regresion")
    _cambiar(p, cambio)
    r = _revisar(p)
    assert (r["estado"], r["recomendacion"]) == ("atencion", "revisar_datos")
    assert any(esperado in a for a in r["alertas"]), r["alertas"]


def test_una_categoria_que_siempre_trajo_vacios_no_alarma(con_modelo):
    p = con_modelo("regresion")
    modelo, base = _modelo_y_base(p)
    base.df["plan"] = base.df["plan"].where(base.df["cliente"].astype(int) % 3 > 0, datos.SIN_DATO)
    modelo.referencia = datos.referencia(p.datos, base.df)
    fichas, alertas, _ = monitoreo._entradas(p, modelo, base)
    assert alertas == []
    assert next(x for x in fichas if x["columna"] == "plan")["vacios"] == pytest.approx(
        1 / 3, abs=0.01
    )


def test_la_pista_de_la_unidad_aguanta_un_monto_enorme():
    """Un solo valor descomunal mueve el máximo, y la columna entera el promedio."""
    monto = pd.Series(np.linspace(10, 500, 400))
    antes = {"media": monto.mean(), "maximo": 1e9}
    assert "100 veces menores" in monitoreo._como_cambio(antes, monto / 100)
    en_cero = {"media": 0.0, "maximo": 500.0}  # se compensan: devoluciones y ventas
    assert "1,000 veces mayores" in monitoreo._como_cambio(en_cero, monto * 1000)
    dicho = monitoreo._como_cambio({"media": 255.0, "maximo": 500.0}, monto * 3)
    assert "de 255 a 765" in dicho and "unidad" not in dicho


def test_un_numero_que_llega_como_texto_cuenta_como_vacio(con_modelo):
    p = con_modelo("regresion")
    df = pd.read_parquet(_base(p))
    df["USO"] = df["USO"].map(lambda v: f"{v:.1f} hrs")
    df.to_parquet(_base(p))
    r = monitoreo._entradas(p, *_modelo_y_base(p))
    assert any("uso: vacíos" in a and "100% ahora" in a for a in r[1])


def test_mira_la_base_con_que_se_predice(con_dos_conjuntos):
    p = con_dos_conjuntos
    archivo = p.ruta("datos/crudo/actual", CORTE, "base.parquet")
    df = pd.read_parquet(archivo)
    assert _revisar(p)["alertas"] == []
    df.assign(PLAN="A").to_parquet(archivo)
    r = _revisar(p)
    assert any("plan: cambió" in a for a in r["alertas"]) and r["desempeno"]["valor"] is not None


def test_las_filas_futuras_no_cuentan_como_cambio(con_modelo):
    """Lo ya planeado (promociones) llega hasta después del corte."""
    p = con_modelo("pronostico")
    modelo, base = campeon.cargar(p)[0], datos.cargar(p, "historia", p.periodo("2025-09-01"))
    ultima = base.df[base.df["semana"] == base.df["semana"].max()]
    futuras = [ultima.assign(semana=ultima["semana"] + pd.Timedelta(weeks=n)) for n in (1, 2, 3)]
    base.df = pd.concat([base.df, *(x.assign(promo=1.0) for x in futuras)], ignore_index=True)
    assert monitoreo._entradas(p, modelo, base)[1] == []


def test_con_muy_pocas_filas_los_vacios_no_alarman(con_modelo):
    p = con_modelo("regresion")
    modelo, base = _modelo_y_base(p)
    base.df = base.df[base.df["cliente"].isin([str(n) for n in range(1, 21)])].copy()
    base.df.loc[base.df["cliente"].isin(["1", "2", "3"]), "uso"] = np.nan
    alertas = monitoreo._entradas(p, modelo, base)[1]
    assert not any("vacíos" in a for a in alertas)


def _modelo_y_base(p):
    return campeon.cargar(p)[0], datos.cargar(p, "historia", p.periodo(CORTE))


def test_columna_que_desaparece_y_columna_nueva(con_modelo):
    p = con_modelo("regresion")
    modelo, base = _modelo_y_base(p)
    base.df = base.df.drop(columns="quejas").assign(nueva=1.0)
    fichas, alertas, _ = monitoreo._entradas(p, modelo, base)
    assert alertas == ["quejas: ya no viene en los datos."]
    assert "nueva" not in {x["columna"] for x in fichas}


def test_una_columna_constante_no_alarma(con_modelo):
    p = con_modelo("regresion")
    modelo, base = _modelo_y_base(p)
    base.df["fija"] = 1.0
    modelo.referencia = datos.referencia(p.datos, base.df)
    assert monitoreo._entradas(p, modelo, base)[1] == []


@pytest.mark.parametrize("filas", [40, 100, 500])
def test_con_pocas_filas_no_hay_alarmas_por_azar(filas):
    """La misma población, vista muchas veces: el PSI no debe pasar del límite casi nunca."""
    from mlsas.config import Datos

    azar = np.random.default_rng(0)

    def poblacion(n: int) -> pd.DataFrame:
        columnas = {
            "numero": azar.normal(size=n),
            "promo": (azar.random(n) < 0.15).astype(float),
            "raro": (azar.random(n) < 0.01).astype(float),
            "zona": azar.choice(list("ABCDEFG"), n, p=[0.4, 0.3, 0.1, 0.1, 0.07, 0.02, 0.01]),
        }
        return pd.DataFrame({"id": np.arange(n), "mes": pd.Timestamp("2025-01-01")} | columnas)

    referencia = datos.referencia(
        Datos(entidad=["id"], fecha="mes", frecuencia="mensual"), poblacion(2000)
    )["columnas"]
    altos = 0
    for _ in range(150):
        df = poblacion(filas)
        for columna, antes in referencia.items():
            psi, nuevas = monitoreo.comparar_columna(antes, df[columna], 2000)
            altos += psi > 0.25 or nuevas > 0.05
    assert altos / (150 * 4) <= 0.005


def test_con_muy_pocas_filas_no_se_compara():
    antes = {"tipo": "valores", "vacios": 0.0, "partes": {"0.0": 1.0}}
    assert monitoreo.comparar_columna(antes, pd.Series([9.0] * 20)) == (None, 0.0)
    psi, nuevas = monitoreo.comparar_columna(antes, pd.Series([9.0] * 40))
    assert psi > 1 and nuevas == 1


def test_la_base_mala_no_se_monitorea(con_modelo):
    p = con_modelo("regresion")
    df = pd.read_parquet(_base(p))
    pd.concat([df, df.head(5)]).to_parquet(_base(p))
    with pytest.raises(Exception, match="La base de monitoreo no se puede usar"):
        _revisar(p)


# --- reporte --------------------------------------------------------------------------------


def test_el_reporte_dice_lo_mismo_que_el_json(con_modelo):
    p = con_modelo("regresion", metrica={"alerta": 0.5})
    r = _revisar(p)
    guardado = json.loads((r["carpeta"] / "monitoreo.json").read_text(encoding="utf-8"))
    assert guardado["alertas"] == r["alertas"]
    resumen = (r["carpeta"] / "resumen.md").read_text(encoding="utf-8")
    html = (r["carpeta"] / "reporte.html").read_text(encoding="utf-8")
    assert r["alertas"][0] in resumen and "Necesita atención" in resumen
    assert "Necesita atención" in html and r["recomendacion_texto"] in html
    assert "\n\n\n" not in resumen
