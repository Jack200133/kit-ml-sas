"""Los cortes: nada de lo que se evalúa, ni lo que aún no se sabía, entra al entrenamiento."""

from __future__ import annotations

import pandas as pd
import pytest
from conftest import _yaml_clientes, _yaml_demanda, datos_clientes

from mlsas import config, datos, validacion
from mlsas.errores import ErrorDatos


def _proyecto(contenido: dict, tmp_path, **cambios: dict) -> config.Proyecto:
    for seccion, valores in cambios.items():
        contenido.setdefault(seccion, {}).update(valores)
    return config.desde_dict(contenido, tmp_path)


def test_origen_movil(tmp_path):
    p = _proyecto(_yaml_demanda(), tmp_path)
    ultimo = p.periodo("2025-07-07")
    cortes = validacion.cortes(p, ultimo)
    assert [c.nombre for c in cortes] == ["validacion_1", "validacion_2", "prueba_1"]
    assert cortes[-1].periodos[-1] == ultimo
    assert [c.origen.etiqueta for c in cortes] == ["2025-04-14", "2025-05-12", "2025-06-09"]
    for antes, despues in zip(cortes, cortes[1:], strict=False):
        assert antes.periodos[-1] < despues.periodos[0], "un período no se evalúa dos veces"
    for c in cortes:
        assert [c.origen.distancia(x) for x in c.periodos] == [1, 2, 3, 4]


def test_paso(tmp_path):
    p = _proyecto(_yaml_demanda(), tmp_path, validacion={"paso": 1})
    ultimo = p.periodo("2025-07-07")
    origenes = [c.origen.distancia(ultimo) for c in validacion.cortes(p, ultimo)]
    assert origenes == [6, 5, 4]
    p = _proyecto(_yaml_clientes("regresion"), tmp_path, validacion={"paso": 3})
    ultimo = p.periodo("2025-02")
    evaluados = [c.periodos[0].distancia(ultimo) for c in validacion.cortes(p, ultimo)]
    assert evaluados == [6, 3, 0]


def test_un_corte_sin_nada_que_medir_se_salta(tmp_path):
    """Si cierran los domingos, entrenar una regresión por día fallaba de lunes a miércoles."""
    diaria = {"frecuencia": "diaria"}
    p = _proyecto(_yaml_clientes("regresion"), tmp_path, datos=diaria)
    lunes = p.periodo("2026-06-15")
    abiertos = {lunes.mas(-n) for n in range(60) if n % 7 != 1}
    cortes = validacion.cortes(p, lunes, abiertos)
    assert [str(c.periodos[0]) for c in cortes] == ["2026-06-12", "2026-06-13", "2026-06-15"]
    assert [str(c.origen) for c in cortes] == ["2026-06-11", "2026-06-12", "2026-06-14"]
    # Cuando no alcanza la historia, se dice igual que siempre.
    with pytest.raises(ErrorDatos, match="hacen falta"):
        validacion.exigir_historia(p, [lunes], validacion.cortes(p, lunes, {lunes}))
    # En pronóstico basta con que se venda algún día de los que se evalúan.
    for horizonte, evaluados in (
        (1, ["06-12", "06-13", "06-15"]),
        (7, ["06-01", "06-08", "06-15"]),
    ):
        otra = {"horizonte": horizonte, "paso": None}
        p = _proyecto(_yaml_demanda(), tmp_path, datos=diaria, validacion=otra)
        cortes = validacion.cortes(p, lunes, abiertos)
        assert [str(c.periodos[-1])[5:] for c in cortes] == evaluados


@pytest.mark.parametrize(("maduracion", "hueco"), [(0, 1), (1, 1), (3, 3)])
def test_fuera_de_tiempo_respeta_la_maduracion(tmp_path, maduracion, hueco):
    p = _proyecto(_yaml_clientes("clasificacion"), tmp_path, datos={"maduracion": maduracion})
    df = datos.normalizar(p.datos, datos_clientes())
    corte = p.periodo("2025-02")
    ultimo = datos.ultimo_con_objetivo(p.datos, df, corte)
    assert ultimo == corte.mas(-maduracion)
    cortes = validacion.cortes(p, ultimo)
    assert [c.periodos[0].distancia(ultimo) for c in cortes] == [2, 1, 0]
    for c in cortes:
        entrena, evalua = validacion.separar(p, df, c)
        assert not (entrena & evalua).any()
        assert set(df.mes[evalua]) == {pd.Timestamp(c.periodos[0].inicio)}
        # Parado en el período evaluado, sólo se sabía lo que ya había madurado.
        assert df.mes[entrena].max() == pd.Timestamp(c.periodos[0].mas(-hueco).inicio)


def test_por_entidad_no_repite_casos_ni_usa_objetivos_inmaduros(tmp_path):
    p = _proyecto(
        _yaml_clientes("clasificacion"), tmp_path,
        datos={"maduracion": 2}, validacion={"esquema": "por_entidad", "cortes": 4},
    )  # fmt: skip
    df = datos.normalizar(p.datos, datos_clientes(clientes=400))
    ultimo = datos.ultimo_con_objetivo(p.datos, df, p.periodo("2025-02"))
    cortes = validacion.cortes(p, ultimo)
    assert [c.uso for c in cortes] == ["validacion"] * 4 + ["prueba"]
    evaluados = []
    for c in cortes:
        entrena, evalua = validacion.separar(p, df, c)
        assert entrena.sum() and evalua.sum()
        assert not set(df.cliente[entrena]) & set(df.cliente[evalua])
        assert df.mes[entrena | evalua].max() == pd.Timestamp(ultimo.inicio)
        evaluados.append(set(df.cliente[evalua]))
        if c.uso == "validacion":
            _, prueba = validacion.separar(p, df, cortes[-1])
            assert not set(df.cliente[entrena]) & set(df.cliente[prueba])
    assert sum(map(len, evaluados)) == len(set().union(*evaluados)) == 400


def test_la_cubeta_no_depende_del_orden(tmp_path):
    p = _proyecto(_yaml_clientes("regresion"), tmp_path)
    df = datos.normalizar(p.datos, datos_clientes(meses=2))
    movida = df.sample(frac=1, random_state=3)
    pd.testing.assert_series_equal(
        validacion.cubeta(df, ["cliente"]), validacion.cubeta(movida, ["cliente"]).sort_index()
    )


@pytest.mark.parametrize("tipo", ["pronostico", "clasificacion"])
@pytest.mark.parametrize("maduracion", [0, 3])
def test_mlsas_caso_y_entrenar_piden_la_misma_historia(tmp_path, tipo, maduracion):
    """Que no se descubra después de una extracción larga que faltaba un período."""
    c = _yaml_demanda() if tipo == "pronostico" else _yaml_clientes(tipo)
    if tipo != "pronostico":
        c["datos"]["maduracion"] = maduracion
    alcanza = []
    for historia in range(3, 30):
        p = _proyecto(c, tmp_path, sas={"historia": historia})
        corte = p.periodo("2025-07-07")
        en_caso = "sas.historia" not in {x.donde for x in config.revisar(p)}
        try:
            ultimo = corte.mas(-p.datos.maduracion)
            cortes = validacion.cortes(p, ultimo)
            validacion.exigir_historia(p, [corte.mas(1 - historia)], cortes)
            al_entrenar = True
        except ErrorDatos as e:
            assert "hacen falta" in str(e)
            al_entrenar = False
        assert en_caso == al_entrenar, historia
        alcanza.append(en_caso)
    assert alcanza[0] is False and alcanza[-1] is True


def test_cortes_de_comparacion(tmp_path):
    p = _proyecto(_yaml_demanda(), tmp_path)
    ultimo = p.periodo("2025-07-07")
    largos = validacion.cortes_de_comparacion(p, ultimo.mas(-103), ultimo)
    assert len(largos) == 8 and {c.uso for c in largos} == {"comparacion"}
    assert largos[-1].periodos[-1] == ultimo
    cortos = validacion.cortes_de_comparacion(p, ultimo.mas(-20), ultimo)
    assert cortos == validacion.cortes(p, ultimo)
