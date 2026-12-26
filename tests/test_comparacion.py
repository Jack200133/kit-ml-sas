"""¿La recomendación de cambiar el modelo es justa y difícil de engañar?"""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import _escribir, _yaml_clientes, datos_clientes, datos_demanda, guardar_base

from mlsas import campeon, comparacion, config, entrenamiento, promocion, validacion
from mlsas.errores import ErrorAprobacion, ErrorModelo
from mlsas.periodos import Periodo


def _proyecto(**validacion_) -> config.Proyecto:
    p = config.Proyecto(raiz=Path("sin-carpeta"))
    p.caso.tipo, p.caso.nombre = "pronostico", "x"
    p.datos.entidad, p.datos.fecha, p.datos.frecuencia = ["producto"], "semana", "semanal"
    p.metrica.principal, p.metrica.aceptable = "wape", 0.5
    for clave, valor in validacion_.items():
        setattr(p.validacion, clave, valor)
    return p


def _lunes(n: int) -> Periodo:
    return Periodo(date(2023, 1, 2), "semanal").mas(n)


# --- la regla, con errores inventados -------------------------------------------------------

_CORTES, _HORIZONTE, _SERIES = 8, 4, 40


def _simular(azar: np.random.Generator, candidatos: int, mejora: float) -> pd.DataFrame:
    """Un campeón y el mejor de varios retadores, elegido con tres de los mismos cortes."""
    nivel = np.exp(azar.normal(3.5, 0.6, (_SERIES, 1, 1)))
    forma = (_SERIES, _CORTES, _HORIZONTE)
    comun = azar.normal(0, 0.20, forma)

    def predicho(escala: float) -> np.ndarray:
        propio = azar.normal(0, 0.08, forma) + azar.normal(0, 0.05, (1, _CORTES, 1))
        return nivel * (1 + escala * (comun + propio))

    actual = predicho(1.0)
    retadores = [predicho(1.0 - (mejora if k == 0 else 0)) for k in range(candidatos)]
    nuevo = min(retadores, key=lambda f: np.abs(f - nivel)[:, 4:7].sum())
    serie, corte, h = np.indices(forma)
    return pd.DataFrame(
        {
            "producto": serie.ravel(),
            "semana": (corte * _HORIZONTE + h).ravel(),
            "corte": [f"c{c}" for c in corte.ravel()],
            "real": np.broadcast_to(nivel, forma).ravel(),
            "campeon": actual.ravel(),
            "retador": nuevo.ravel(),
            "base": (nivel * (1 + 1.5 * comun)).ravel(),
        }
    )


def _cambios(candidatos: int, mejora: float, veces: int) -> float:
    azar = np.random.default_rng(7)
    p = _proyecto()
    cortes = [validacion.Corte(f"c{i}", "comparacion") for i in range(_CORTES)]
    si = 0
    for _ in range(veces):
        r = comparacion._resumir(p, _simular(azar, candidatos, mejora), cortes, True, candidatos)
        si += r["recomendacion"] == "cambiar"
    return si / veces


@pytest.mark.parametrize("candidatos", [1, 3])
def test_dos_modelos_iguales_casi_nunca_se_cambian(candidatos):
    assert _cambios(candidatos, 0.0, 120) <= 0.12


def test_una_mejora_grande_si_se_detecta():
    assert _cambios(2, 0.12, 40) >= 0.7


def test_se_pide_mas_certeza_mientras_mas_candidatos():
    assert comparacion.certeza_pedida(1) == pytest.approx(0.90)
    assert comparacion.certeza_pedida(2) == pytest.approx(0.95)
    assert comparacion.certeza_pedida(3) > 0.96
    assert comparacion.certeza_pedida(0) == pytest.approx(0.90)


def test_con_un_solo_corte_no_hay_certeza():
    assert comparacion.certeza_entre_cortes([5.0]) == 0.5
    assert _resumir(_tabla([20.0], [10.0]))["recomendacion"] == "mantener"


def test_una_ventaja_de_un_solo_producto_no_basta():
    tabla = _tabla([20.0] * 8, [20.5] * 8)
    tabla.loc[tabla["producto"] == "P0", ["campeon", "retador"]] = [200.0, 110.0]
    r = _resumir(tabla)
    assert r["cortes_ganados"] == 8 and r["mejora"] > 0.02
    assert r["recomendacion"] == "mantener" and "puede ser casualidad" in r["motivos"][0]


@pytest.mark.parametrize(
    ("ruido_actual", "ruido_nuevo", "recomendacion"),
    [(2.0, 0.5, "cambiar"), (0.5, 2.0, "mantener")],
)
def test_con_auc_gana_el_que_ordena_mejor(monkeypatch, ruido_actual, ruido_nuevo, recomendacion):
    """En AUC más es mejor, y se mide por otro camino que los errores que se suman."""
    monkeypatch.setattr(comparacion, "_REPETICIONES_LENTAS", 40)
    p = _proyecto()
    p.caso.tipo, p.metrica.principal, p.metrica.aceptable = "clasificacion", "auc", 0.6
    azar = np.random.default_rng(3)
    n = 150
    riesgo = azar.normal(0, 1, n * 5)
    tabla = pd.DataFrame(
        {
            "producto": np.tile(np.arange(n), 5),
            "semana": np.repeat(np.arange(5), n),
            "corte": np.repeat([f"c{i}" for i in range(5)], n),
            "real": (riesgo + azar.normal(0, 0.5, n * 5) > 0.8) * 1.0,
            "campeon": riesgo + azar.normal(0, ruido_actual, n * 5),
            "retador": riesgo + azar.normal(0, ruido_nuevo, n * 5),
            "base": 0.2,
        }
    )
    cortes = [validacion.Corte(f"c{i}", "comparacion") for i in range(5)]
    r = comparacion._resumir(p, tabla, cortes, True, 1)
    assert r["recomendacion"] == recomendacion
    assert (r["mejora"] > 0.1) == (recomendacion == "cambiar")


def _tabla(campeon_: list[float], retador: list[float], base: float = 30.0) -> pd.DataFrame:
    """Error exacto de cada uno por corte, sobre un real de 100 en 20 productos."""
    filas = [
        (f"P{s}", c, f"c{c}", 100.0, 100 + a, 100 + b, 100 + base)
        for c, (a, b) in enumerate(zip(campeon_, retador, strict=True))
        for s in range(20)
    ]
    columnas = ["producto", "semana", "corte", "real", "campeon", "retador", "base"]
    return pd.DataFrame(filas, columns=columnas)


def _resumir(tabla: pd.DataFrame, **otros) -> dict:
    cortes = [validacion.Corte(c, "comparacion") for c in tabla["corte"].unique()]
    return comparacion._resumir(_proyecto(), tabla, cortes, True, **otros)


def test_la_explicacion_dice_por_que_se_pide_mas_certeza():
    r = _resumir(_tabla([20, 21, 22, 20], [15, 16, 17, 14]), probados=2)
    assert r["recomendacion"] == "cambiar"
    assert (r["certeza_pedida"], r["candidatos_probados"]) == (pytest.approx(0.95), 2)
    assert "mejor de 2 candidatos" in r["explicacion"] and "95%" in r["explicacion"]
    solo = _resumir(_tabla([20, 21, 22, 20], [15, 16, 17, 14]), probados=1)
    assert "candidatos" not in solo["explicacion"]


def test_los_motivos_no_se_contradicen_al_redondear():
    # 1.96% de mejora contra 2% acordado
    r = _resumir(_tabla([20.0] * 4, [19.608] * 4))
    assert r["recomendacion"] == "mantener"
    assert "(+1.9%) no llega a la mejora mínima acordada (2%)" in r["motivos"][0]


def test_si_el_nuevo_es_peor_se_dice_sin_rodeos():
    r = _resumir(_tabla([20.0, 21.0, 22.0], [20.1, 21.3, 22.1]))
    assert r["motivos"][0].startswith("El nuevo no es mejor que el actual (-0.8%)")
    assert not any("casualidad" in m for m in r["motivos"])


def test_una_ventaja_que_cambia_de_corte_en_corte_no_basta():
    r = _resumir(_tabla([20, 20, 20, 20], [10, 22, 22, 17]))
    assert r["mejora"] > 0.02 and r["recomendacion"] == "mantener"
    assert any("puede ser casualidad" in m for m in r["motivos"])
    assert any("sólo 4 cortes" in m for m in r["motivos"])
    assert any("gana en 2 de 4" in m for m in r["motivos"])


def test_un_domingo_cerrado_no_decide():
    """Con venta cero no hay WAPE, y el error de ese día tapaba el de todos los demás."""
    tabla = _tabla([20.0, 21, 22, 20, 21, 22, 20], [15.0, 16, 17, 15, 16, 17, 15])
    domingo = {"real": 0.0, "campeon": 0.05, "retador": 0.10, "base": 0.0}
    tabla = pd.concat([tabla, tabla[tabla.corte == "c0"].assign(corte="cerrado", **domingo)])
    r = _resumir(tabla)
    assert r["recomendacion"] == "cambiar" and r["probabilidad"] > 0.99
    assert (r["cortes_ganados"], len(r["por_corte"]), r["filas"]) == (7, 7, 140)
    nada = _resumir(tabla[tabla.corte == "cerrado"])
    assert nada["motivos"][0] == "No se pudo medir la diferencia."


def test_avisa_si_la_linea_base_le_gana_al_nuevo():
    r = _resumir(_tabla([20.0, 21.0, 22.0], [15.0, 16.0, 17.0], base=5.0))
    assert any("línea base acierta más" in m for m in r["motivos"])


# --- con qué cortes -------------------------------------------------------------------------


def _sin_repetir(cortes) -> bool:
    evaluados = [x for c in cortes for x in c.periodos]
    return len(evaluados) == len(set(evaluados))


def test_los_cortes_no_comparten_periodos_aunque_el_paso_sea_corto():
    p = _proyecto(horizonte=4, paso=1, cortes=3, prueba=1)
    cortes = comparacion.cortes_separados(p, _lunes(0), _lunes(119))
    assert len(cortes) == 8 and _sin_repetir(cortes)
    assert cortes[-1].periodos[-1] == _lunes(119)


def test_con_maduracion_los_cortes_se_separan_lo_que_tarda_el_resultado():
    p = _proyecto(paso=None)
    p.caso.tipo, p.datos.maduracion = "clasificacion", 3
    cortes = comparacion.cortes_separados(p, _lunes(0), _lunes(59))
    evaluados = [c.periodos[0] for c in cortes]
    assert len(evaluados) == 8
    assert {a.distancia(b) for a, b in zip(evaluados, evaluados[1:], strict=False)} == {3}


def test_con_poca_historia_no_se_inventan_cortes():
    p = _proyecto(horizonte=12, paso=1, cortes=1, prueba=1)
    cortes = comparacion.cortes_separados(p, _lunes(0), _lunes(30))
    assert len(cortes) == 1  # el segundo dejaría 7 semanas para entrenar


def test_por_entidad_conserva_sus_grupos():
    p = _proyecto(esquema="por_entidad", cortes=4)
    p.caso.tipo = "regresion"
    assert len(comparacion.cortes_separados(p, _lunes(0), _lunes(30))) == 5


# --- el comando completo --------------------------------------------------------------------


@pytest.fixture(scope="module")
def con_campeon(tmp_path_factory, _modelos_de_proyecto):
    """Pronóstico: campeón entrenado hace 12 semanas y candidato con los datos nuevos."""
    raiz = tmp_path_factory.mktemp("comparar") / "p"
    shutil.copytree(_modelos_de_proyecto["pronostico"], raiz)
    p = config.cargar(raiz)
    p.modelo.candidatos = ["lineal"]
    viejo = entrenamiento.entrenar(p)
    promocion.promover(p, viejo.version, "Ana Prueba", "primero")
    guardar_base(raiz, "historia", "2025-09-29", datos_demanda(semanas=92))
    candidato = viejo.version + "b"
    nuevo = entrenamiento.entrenar(p)
    shutil.copytree(nuevo.carpeta_modelo, nuevo.carpeta_modelo.with_name(candidato))
    return p, viejo.version, nuevo.version


def test_el_actual_compite_tal_como_esta(con_campeon, monkeypatch):
    p, viejo, nuevo = con_campeon
    entrenadas = []
    original = comparacion.evaluar_receta

    def espia(p_, receta, *resto):
        entrenadas.append(receta)
        return original(p_, receta, *resto)

    monkeypatch.setattr(comparacion, "evaluar_receta", espia)
    antes = campeon.ruta(p).read_bytes()
    r = comparacion.comparar(p, nuevo)
    assert r["modo"] == "congelado"
    assert len(entrenadas) == len(r["por_corte"]) == 3  # sólo el nuevo se entrena en cada corte
    assert r["por_corte"][0]["periodos"].startswith("2025-07-14")  # la semana siguiente
    assert (r["campeon"]["version"], r["retador"]["version"]) == (viejo, nuevo)
    assert campeon.ruta(p).read_bytes() == antes
    texto = (r["carpeta"] / "resumen.md").read_text(encoding="utf-8")
    assert "La decisión es de una persona" in texto


def test_avisa_en_que_grupo_empeora(con_campeon, monkeypatch):
    p, _, nuevo = con_campeon
    original = comparacion.evaluar_receta

    def peor_en_una_zona(*argumentos):
        tabla, estimador = original(*argumentos)
        en_zona = tabla["bodega"] == zona_mala
        return tabla.assign(prediccion=tabla["prediccion"] * (1 + en_zona)), estimador

    zona_mala = datos_demanda(semanas=1)["BODEGA"].iloc[0]
    monkeypatch.setattr(comparacion, "evaluar_receta", peor_en_una_zona)
    r = comparacion.comparar(p, nuevo)
    assert any(m.startswith(f"Ojo: en bodega = {zona_mala}") for m in r["motivos"])


def test_sin_periodos_nuevos_se_comparan_las_recetas_y_se_dice(con_campeon):
    p, _, nuevo = con_campeon
    r = comparacion.comparar(p, nuevo, p.periodo("2025-07-07"))
    assert r["modo"] == "receta" and r["recomendacion"] == "mantener"
    assert any("misma receta" in m for m in r["motivos"])


def test_no_se_compara_consigo_mismo(con_campeon):
    p, viejo, _ = con_campeon
    with pytest.raises(ErrorModelo, match="ya es el modelo en producción"):
        comparacion.comparar(p, viejo)


def test_un_candidato_copiado_con_otro_nombre_no_se_acepta(con_campeon):
    p, viejo, _ = con_campeon
    with pytest.raises(ErrorModelo, match="Alguien la copió"):
        comparacion.comparar(p, viejo + "b")


def _sin_columna(p) -> None:
    """SAS dejó de traer una columna que usa el modelo en producción."""
    p.datos.conocidas_futuro = []
    guardar_base(p.raiz, "historia", "2025-09-29", datos_demanda(semanas=92).drop(columns="PROMO"))


def _otra_llave(p) -> None:
    p.datos.entidad = ["producto"]
    df = datos_demanda(semanas=92)
    guardar_base(p.raiz, "historia", "2025-09-29", df[df["BODEGA"] == df["BODEGA"].iloc[0]])


def _otro_scikit_learn(p) -> None:
    ficha = campeon.carpeta(p) / "ficha.json"
    contenido = json.loads(ficha.read_text(encoding="utf-8"))
    contenido["versiones"]["scikit-learn"] = "1.2.0"
    ficha.write_text(json.dumps(contenido), encoding="utf-8")


@pytest.mark.parametrize(
    ("cambio", "dice"),
    [
        (_sin_columna, "Faltan columnas que el modelo necesita: promo"),
        (_otra_llave, "el actual predice por producto, bodega, semana y el nuevo por producto,"),
        (_otro_scikit_learn, "scikit-learn 1.2.0"),
    ],
)
def test_si_el_actual_ya_no_se_puede_medir_decide_una_persona(con_campeon, tmp_path, cambio, dice):
    """Producción está detenida: exigir una comparación imposible la dejaría así para siempre."""
    shutil.copytree(con_campeon[0].raiz, tmp_path / "p")
    p = config.cargar(tmp_path / "p")
    p.modelo.candidatos = ["lineal"]
    cambio(p)
    nuevo = entrenamiento.entrenar(p).version
    with pytest.raises(ErrorAprobacion, match="Falta comparar"):
        promocion.promover(p, nuevo, "Ana Prueba", "sin haberlo intentado no")
    with pytest.raises(ErrorModelo, match=dice) as error:
        comparacion.comparar(p, nuevo)
    assert f"mlsas proponer {nuevo} --motivo" in error.value.que_hacer
    with pytest.raises(ErrorAprobacion, match=dice):
        promocion.promover(p, nuevo, "Ana Prueba")
    promocion.promover(p, nuevo, "Ana Prueba", "cambió la fuente")
    assert campeon.cargar(p)[1]["version"] == nuevo
    evidencia = campeon.carpeta(p) / "comparacion-resumen.md"
    assert dice in evidencia.read_text(encoding="utf-8")


def test_con_maduracion_el_actual_no_compite_en_lo_que_ya_habia_visto(tmp_path):
    """Con 3 meses de maduración, el resultado del mes siguiente al último entrenado comparte dos
    meses con lo que el modelo ya aprendió."""
    contenido = _yaml_clientes("clasificacion")
    contenido["datos"]["maduracion"] = 3
    contenido["modelo"] = {"candidatos": ["lineal"]}
    todo = datos_clientes(meses=26, clientes=60)
    corte0, corte1 = "2025-05", "2026-01"
    tablas = {
        ("historia", corte0): todo[todo["MES"] <= f"{corte0}-01"],
        ("historia", corte1): todo[todo["MES"] <= f"{corte1}-01"],
    }
    _escribir(tmp_path / "p", contenido, tablas)
    p = config.cargar(tmp_path / "p")
    viejo = entrenamiento.entrenar(p, p.periodo(corte0))
    promocion.promover(p, viejo.version, "Ana Prueba", "primero")
    nuevo = entrenamiento.entrenar(p, p.periodo(corte1), ["lineal", "hgb"])
    r = comparacion.comparar(p, nuevo.version)
    hasta = campeon.cargar(p)[0].entrenado_hasta
    evaluados = [p.periodo(x["periodos"]) for x in r["por_corte"]]
    assert (r["modo"], r["candidatos_probados"]) == ("congelado", 2)
    assert all(hasta.distancia(x) >= 3 for x in evaluados)
    # Un grupo de 20 clientes se muestra; se cuentan clientes, no filas.
    assert {x["valor"] for x in r["por_segmento"]} == {"A", "B", "C"}
