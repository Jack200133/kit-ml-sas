"""La salida que se entrega: completa, de un solo modelo y legible en todo momento."""

from __future__ import annotations

import json
import os
import threading

import numpy as np
import pandas as pd
import pytest

from mlsas import campeon, prediccion, salida
from mlsas.errores import ErrorConfiguracion, ErrorDatos
from mlsas.modelo import sha256

CORTE = "2025-06"


def _otra_version(monkeypatch, version: str) -> None:
    """El mismo modelo aprobado con otro nombre: basta para distinguir quién predijo."""
    real = campeon.cargar

    def cargar(p):
        modelo, ficha = real(p)
        return modelo, ficha | {"version": version}

    monkeypatch.setattr(campeon, "cargar", cargar)


def _carpeta(p):
    return p.ruta("datos", "salida", CORTE)


@pytest.mark.parametrize("tipo, filas", [("regresion", 160), ("clasificacion", 160)])
def test_predecir_deja_la_salida_y_su_manifiesto(con_modelo, tipo, filas):
    p = con_modelo(tipo, produccion={"publicar_csv": True})
    s = prediccion.predecir(p, p.periodo(CORTE))
    assert len(s.df) == filas and set(s.df["modelo"]) == {campeon.leer(p)["version"]}
    assert set(s.df["mes"]) == {pd.Timestamp("2025-06-01")}  # sólo el corte, no la historia
    m = json.loads((_carpeta(p) / "manifiesto.json").read_text(encoding="utf-8"))
    assert m["filas"] == m["casos"] == filas
    assert m["sha256"] == sha256(_carpeta(p) / "predicciones.parquet")
    csv = (_carpeta(p) / "predicciones.csv").read_bytes()
    assert csv.startswith(b"\xef\xbb\xbf") and b"2025-06-01," in csv
    assert not list(_carpeta(p).glob("*.tmp"))
    resumen = prediccion.resumen(p, s)
    assert resumen["filas"] == filas and 0 < resumen["promedio"]
    if tipo == "clasificacion":
        assert s.df["prediccion"].between(0, 1).all()
        assert s.df.groupby("decil").size().tolist() == [16] * 10
        assert s.df.loc[s.df["prediccion"].idxmax(), "decil"] == 1


def test_no_mezcla_datos_inventados_con_los_de_verdad(con_modelo):
    p = con_modelo("regresion")
    entrada = p.ruta("datos/crudo/historia", CORTE, "manifiesto.json")
    entrada.write_text(json.dumps({"metodo": "simulado"}), encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="estos datos son los de práctica"):
        prediccion.predecir(p, p.periodo(CORTE))
    ficha = campeon.leer(p)
    campeon.escribir(p, ficha | {"datos_simulados": True})
    assert prediccion.predecir(p, p.periodo(CORTE)).manifiesto["datos_simulados"]
    entrada.unlink()
    with pytest.raises(ErrorConfiguracion, match="sólo sirve para practicar"):
        prediccion.predecir(p, p.periodo(CORTE))


def test_pronostico_deja_fuera_a_quien_ya_no_esta(con_modelo, monkeypatch):
    p = con_modelo("pronostico")
    modelo, ficha = campeon.cargar(p)
    corte, archivo = p.periodo("2025-09-01"), "datos/crudo/historia/2025-09-01/base.parquet"
    base = pd.read_parquet(p.ruta(archivo))
    ido = (base["PRODUCTO"] == "P01") & (base["SEMANA"] >= "2025-08-25")
    base[~ido].to_parquet(p.ruta(archivo))
    avisos: list[str] = []
    assert "P01" in set(prediccion.predecir(p, corte, avisos.append).df["producto"])
    assert len(avisos) == 1  # con «cero», una semana sin fila es una semana sin ventas

    modelo.receta.datos.rellenar = modelo.estimador.a.rellenar = "nada"
    monkeypatch.setattr(campeon, "cargar", lambda _: (modelo, ficha))
    s = prediccion.predecir(p, corte, avisos.append)
    assert "P01" not in set(s.df["producto"]) and "vigente" not in s.df
    fuera = 12 - s.manifiesto["casos"]
    assert "a quien trae fila en 2025-09-01" in avisos[1] and f": {fuera} de la" in avisos[1]

    # Un caso nuevo sin ninguna venta no es alguien que se fue.
    nuevo = base[~ido].tail(1).assign(BODEGA="B9", UNIDADES=np.nan)
    pd.concat([base[~ido], nuevo]).to_parquet(p.ruta(archivo))
    prediccion.predecir(p, corte, avisos.append)
    assert f": {fuera} de la" in avisos[-3]
    assert avisos[-2].startswith("1 nuevos todavía no tienen ningún valor de unidades")

    modelo.receta.datos.vigencia = modelo.estimador.a.vigencia = 3
    quietas = base["SEMANA"] >= "2025-08-18"
    base.assign(UNIDADES=base["UNIDADES"].mask(quietas, 0.0)).to_parquet(p.ruta(archivo))
    with pytest.raises(ErrorDatos, match="Nadie tiene unidades en los últimos 3 períodos"):
        prediccion.predecir(p, corte)


def test_pronostico_predice_el_horizonte_de_cada_serie(con_modelo):
    p = con_modelo("pronostico", datos={"objetivo_minimo": 30, "objetivo_maximo": 40})
    s = prediccion.predecir(p, p.periodo("2025-09-01"))
    assert s.df.groupby(["producto", "bodega"]).size().tolist() == [4] * 12
    assert s.df["semana"].min() == pd.Timestamp("2025-09-08")
    assert s.df["prediccion"].between(30, 40).all()
    total = prediccion.resumen(p, s)["total_por_periodo"]
    assert len(total) == 4 and abs(sum(total.values()) - s.df["prediccion"].sum()) < 0.1


@pytest.mark.parametrize("con_objetivo", [False, True])
def test_predice_con_una_base_sin_el_objetivo(con_dos_conjuntos, con_objetivo):
    """El resultado del mes que se predice todavía no existe, lo diga o no proyecto.yaml."""
    con_dos_conjuntos.sas.conjuntos["actual"].con_objetivo = con_objetivo
    s = prediccion.predecir(con_dos_conjuntos, con_dos_conjuntos.periodo(CORTE))
    assert len(s.df) == 160 and s.manifiesto["conjunto"] == "actual"


def test_una_serie_sin_ninguna_venta_no_se_pronostica(con_modelo):
    p = con_modelo("pronostico")
    archivo = p.ruta("datos/crudo/historia/2025-09-01/base.parquet")
    df = pd.read_parquet(archivo)
    nueva = df[(df["PRODUCTO"] == "P00") & (df["BODEGA"] == "B0")]
    pd.concat([df, nueva.assign(PRODUCTO="P99", UNIDADES=None)]).to_parquet(archivo)
    s = prediccion.predecir(p, p.periodo("2025-09-01"))
    assert "P99" not in set(s.df["producto"]) and s.manifiesto["casos"] == 12


def test_repetir_reemplaza_todo(con_modelo, monkeypatch):
    """Ni el CSV puede quedar del modelo anterior si ya no se pide."""
    p = con_modelo("regresion", produccion={"publicar_csv": True})
    prediccion.predecir(p, p.periodo(CORTE))
    p.produccion.publicar_csv = False
    _otra_version(monkeypatch, "otra")
    prediccion.predecir(p, p.periodo(CORTE))
    assert not (_carpeta(p) / "predicciones.csv").exists()
    assert set(pd.read_parquet(_carpeta(p) / "predicciones.parquet")["modelo"]) == {"otra"}


def test_disco_lleno_no_toca_lo_anterior(con_modelo, monkeypatch):
    p = con_modelo("regresion", produccion={"publicar_csv": True})
    prediccion.predecir(p, p.periodo(CORTE))
    antes = {x.name: x.read_bytes() for x in _carpeta(p).iterdir()}
    _otra_version(monkeypatch, "otra")

    def lleno(*_, **__):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pd.DataFrame, "to_csv", lleno)
    with pytest.raises(OSError):
        prediccion.predecir(p, p.periodo(CORTE))
    assert {x.name: x.read_bytes() for x in _carpeta(p).iterdir()} == antes


@pytest.mark.parametrize("en_cual", ["predicciones.parquet", "manifiesto.json"])
def test_un_corte_de_luz_no_mezcla_dos_modelos(con_modelo, monkeypatch, en_cual):
    p = con_modelo("regresion")
    version = campeon.leer(p)["version"]
    prediccion.predecir(p, p.periodo(CORTE))
    assert len(prediccion.leer_emitidas(p, version)) == 160
    _otra_version(monkeypatch, "otra")
    real = os.replace

    def se_va_la_luz(origen, destino):
        if str(destino).endswith(en_cual):
            raise KeyboardInterrupt
        real(origen, destino)

    monkeypatch.setattr(os, "replace", se_va_la_luz)
    with pytest.raises(KeyboardInterrupt):
        prediccion.predecir(p, p.periodo(CORTE))
    monkeypatch.undo()
    # Sin manifiesto no se sabe de quién es: no cuenta como entregada por ninguno de los dos.
    assert not (_carpeta(p) / "manifiesto.json").exists()
    assert prediccion.leer_emitidas(p, version).empty
    assert prediccion.leer_emitidas(p, "otra").empty


@pytest.mark.skipif(os.name == "nt", reason="en Windows el lector puede hacer esperar al cambio")
def test_quien_lee_mientras_se_escribe_no_ve_archivos_rotos(con_modelo):
    p = con_modelo("regresion")
    prediccion.predecir(p, p.periodo(CORTE))
    seguir, fallas, lecturas = threading.Event(), [], []

    def tablero():
        while not seguir.is_set():
            try:
                lecturas.append(len(pd.read_parquet(_carpeta(p) / "predicciones.parquet")))
            except Exception as error:
                fallas.append(repr(error))

    hilo = threading.Thread(target=tablero)
    hilo.start()
    for _ in range(8):
        prediccion.predecir(p, p.periodo(CORTE))
    seguir.set()
    hilo.join()
    assert fallas == [] and set(lecturas) == {160}


def test_un_archivo_abierto_en_otro_programa_se_reintenta(con_modelo, monkeypatch):
    """Windows niega reemplazar un archivo mientras alguien lo lee."""
    p = con_modelo("regresion")
    real, intentos = os.replace, []

    def ocupado(origen, destino):
        if str(destino).endswith(".parquet") and len(intentos) < 2:
            intentos.append(1)
            raise PermissionError(13, "en uso")
        real(origen, destino)

    monkeypatch.setattr(os, "replace", ocupado)
    monkeypatch.setattr(salida.time, "sleep", lambda _: None)
    assert len(prediccion.predecir(p, p.periodo(CORTE)).df) == 160 and len(intentos) == 2


def test_no_guarda_predicciones_vacias(con_modelo, monkeypatch):
    p = con_modelo("regresion")
    real = prediccion.Modelo.predecir

    def con_huecos(self, *a):
        tabla = real(self, *a)
        tabla.loc[tabla.index[:3], "prediccion"] = float("nan")
        return tabla

    monkeypatch.setattr(prediccion.Modelo, "predecir", con_huecos)
    with pytest.raises(ErrorDatos, match="3 predicciones quedaron vacías"):
        prediccion.predecir(p, p.periodo(CORTE))
    assert not _carpeta(p).exists()


def test_leer_emitidas_salta_lo_danado(con_modelo):
    p = con_modelo("regresion")
    version = campeon.leer(p)["version"]
    for corte in ("2025-02", "2025-04", CORTE):
        prediccion.predecir(p, p.periodo(corte))
    p.ruta("datos/salida/2025-02/manifiesto.json").write_text("{", encoding="utf-8")
    p.ruta("datos/salida/2025-04/predicciones.parquet").write_bytes(b"PAR1")
    emitidas = prediccion.leer_emitidas(p, version)
    assert set(emitidas["corte"]) == {pd.Timestamp("2025-06-01")}
    assert prediccion.leer_emitidas(p, "otra").empty
