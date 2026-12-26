"""El entrenamiento elige sin mirar la prueba y le cuenta la verdad a quien aprueba."""

from __future__ import annotations

import json
import math

import pandas as pd
import pytest
from conftest import MESES, datos_clientes, guardar_base

from mlsas import config, entrenamiento, metricas
from mlsas.errores import ErrorDatos, ErrorModelo


def _variables(p: config.Proyecto, cuerpo: str) -> None:
    ruta = p.ruta(p.modelo.variables)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    texto = f"def construir(df, contexto):\n    {cuerpo}\n    return df\n"
    ruta.write_text(texto, encoding="utf-8")


def _candidatos(r: entrenamiento.Resultado) -> dict:
    return {c["nombre"]: c["validacion"] for c in r.datos["candidatos"]}


# --- selección honesta ----------------------------------------------------------------------


def test_la_prueba_no_influye_en_quien_gana(crear_proyecto):
    p = crear_proyecto("regresion")
    normal = entrenamiento.entrenar(p)
    base = p.ruta("datos/crudo/historia/2025-02/base.parquet")
    df = pd.read_parquet(base)
    # El último mes es el de prueba: se cambia por completo lo que pasó.
    ultimo = df["MES"] == df["MES"].max()
    df.loc[ultimo, "GASTO"] = 3000 - 5 * df.loc[ultimo, "GASTO"]
    df.to_parquet(base, index=False)
    otra = entrenamiento.entrenar(p)
    assert _candidatos(otra) == _candidatos(normal)
    assert otra.datos["ganador"] == normal.datos["ganador"]
    assert otra.datos["prueba"]["mae"] > 10 * normal.datos["prueba"]["mae"]
    assert (normal.apto, otra.apto) == (True, False)
    assert "no alcanza el valor aceptable" in otra.datos["motivos"][0]


def test_solo_el_ganador_se_mide_en_la_prueba(crear_proyecto, monkeypatch):
    p = crear_proyecto("regresion")
    medidos = []
    original = entrenamiento.evaluar_receta

    def espia(p_, receta, df, corte, ultimo):
        medidos.append((receta.candidato, corte.uso))
        return original(p_, receta, df, corte, ultimo)

    monkeypatch.setattr(entrenamiento, "evaluar_receta", espia)
    r = entrenamiento.entrenar(p)
    assert [x for x in medidos if x[1] == "prueba"] == [(r.datos["ganador"], "prueba")]
    ficha = json.loads((r.carpeta_modelo / "ficha.json").read_text(encoding="utf-8"))
    assert ficha["candidatos_probados"] == 2


@pytest.mark.parametrize(
    ("valor", "base", "veredicto", "dice"),
    [
        (5.0, 20.0, "apto", ""),
        (13.0, 20.0, "no_apto", "no alcanza el valor aceptable (12.00)"),
        (10.0, 10.1, "no_apto", "No supera a la línea base"),
        (10.0, 9.0, "no_apto", "(-11.1%, se pidió 2%)"),
        (math.nan, 9.0, "no_apto", "No se pudo calcular"),
        (5.0, math.nan, "no_apto", "no se sabe si el modelo la supera"),
        (5.0, 0.0, "no_apto", "No supera a la línea base: 5.00 contra 0.00"),
    ],
)
def test_el_veredicto_sale_de_lo_acordado(crear_proyecto, valor, base, veredicto, dice):
    p = crear_proyecto("regresion")
    resultado, motivos = entrenamiento.juzgar(p, valor, base)
    assert resultado == veredicto and dice in " ".join(motivos)


def test_con_la_linea_base_en_cero_tambien_hay_que_ganarle(crear_proyecto):
    # Con gini o ks, la línea base «tasa» vale siempre cero: no ordena nada.
    p = crear_proyecto("clasificacion", metrica={"principal": "gini", "aceptable": 0.0})
    assert entrenamiento.juzgar(p, 0.0, 0.0)[0] == "no_apto"
    assert entrenamiento.juzgar(p, 0.2, 0.0)[0] == "apto"


def test_un_texto_que_delata_la_respuesta_se_avisa(crear_proyecto):
    p = crear_proyecto("clasificacion", modelo={"candidatos": ["lineal"]})
    df = datos_clientes()
    df["ESTADO"] = df["CANCELA"].map({1.0: "BAJA", 0.0: "ACTIVO"})
    guardar_base(p.raiz, "historia", "2025-02", df)
    avisos = entrenamiento.preparar(p).avisos
    assert [x.donde for x in avisos if "puede ser fuga" in x.mensaje] == ["estado"]


def test_avisa_si_la_linea_base_no_cubre_todos_los_casos(crear_proyecto):
    p = crear_proyecto(
        "regresion",
        modelo={"candidatos": ["lineal"]},
        linea_base={"metodo": "columna", "columna": "estimado"},
    )
    df = datos_clientes(MESES)
    df["ESTIMADO"] = df["GASTO"].where(df["CLIENTE"] % 4 > 0) + 30.0
    guardar_base(p.raiz, "historia", "2025-02", df)
    avisos = [x.mensaje for x in entrenamiento.entrenar(p).datos["avisos"]]
    assert any("no tiene valor en 25% de los casos de prueba" in x for x in avisos)


def test_una_variable_que_mira_el_futuro_detiene_el_entrenamiento(crear_proyecto):
    p = crear_proyecto("regresion")
    _variables(p, 'df["manana"] = df.groupby("cliente")["uso"].shift(-1)')
    with pytest.raises(ErrorDatos, match="usa información futura"):
        entrenamiento.entrenar(p)
    assert entrenamiento.listar(p) == []


def test_sin_metrica_en_ningun_candidato_no_hay_ganador():
    fichas = [{"nombre": "hgb", "validacion": {"auc": math.nan}}]
    with pytest.raises(ErrorModelo, match="No se pudo calcular auc"):
        entrenamiento._elegir(fichas, "auc")


def test_dos_entrenamientos_seguidos_no_se_pisan(crear_proyecto):
    p = crear_proyecto("regresion", modelo={"candidatos": ["lineal"]})
    versiones = {entrenamiento.entrenar(p).version for _ in range(3)}
    assert len(versiones) == 3
    assert {x["version"] for x in entrenamiento.listar(p)} == versiones


def test_pronostico_deja_todo_lo_que_promete(crear_proyecto):
    p = crear_proyecto("pronostico", modelo={"candidatos": ["lineal"]})
    r = entrenamiento.entrenar(p)
    assert r.apto and len(r.datos["por_horizonte"]) == 4
    assert {x["columna"] for x in r.datos["por_segmento"]} == {"zona"}
    assert entrenamiento.cargar_resultados(p, r.version)["sha256"] == r.datos["sha256"]
    for archivo in ("reporte.html", "resumen.md", "predicciones_validacion.parquet"):
        assert (r.carpeta_reporte / archivo).is_file()
    prueba = r.predicciones[r.predicciones["uso"] == "prueba"]
    medida = metricas.calcular(prueba["real"], prueba["prediccion"], ["wape"])["wape"]
    assert medida == pytest.approx(r.datos["prueba"]["wape"])
    with pytest.raises(ErrorModelo, match=r.version):
        entrenamiento.cargar_resultados(p, "otra")


# --- lo que debe saber quien aprueba --------------------------------------------------------


def _con_edad_y_sexo(p: config.Proyecto) -> None:
    df = datos_clientes(MESES)
    df["SEXO"] = ["F" if c % 2 else "M" for c in df["CLIENTE"]]
    df["EDAD"] = 20.0 + df["CLIENTE"] % 50
    guardar_base(p.raiz, "historia", "2025-02", df)


@pytest.mark.parametrize(
    ("excluir", "variables", "usadas"),
    [
        ([], "", ["sexo", "edad"]),
        (["sexo", "edad"], "", []),
        (["sexo", "edad"], 'df["mayor"] = (df["edad"] > 40) * 1.0', ["edad"]),
        ([], 'df = df.drop(columns=["sexo", "edad"])', []),
    ],
)
def test_el_reporte_dice_que_datos_sensibles_usa(crear_proyecto, excluir, variables, usadas):
    p = crear_proyecto(
        "regresion",
        modelo={"candidatos": ["lineal"]},
        datos={"sensibles": ["SEXO", "EDAD"], "excluir": ["cancela", *excluir]},
    )
    _con_edad_y_sexo(p)
    _variables(p, variables or "pass")
    r = entrenamiento.entrenar(p)
    assert r.datos["sensibles_en_uso"] == usadas
    resumen = (r.carpeta_reporte / "resumen.md").read_text(encoding="utf-8")
    pagina = (r.carpeta_reporte / "reporte.html").read_text(encoding="utf-8")
    for texto in (resumen, pagina):
        assert ("datos sensibles: el modelo usa" in texto) == bool(usadas)
        assert all(f"{c}, marcada" in texto or f"{c}," in texto for c in usadas[:1])


def test_en_pronostico_tambien_se_avisan_los_datos_sensibles(crear_proyecto):
    p = crear_proyecto(
        "pronostico", modelo={"candidatos": ["lineal"]}, datos={"sensibles": ["promo", "zona"]}
    )
    assert entrenamiento.entrenar(p).datos["sensibles_en_uso"] == ["promo", "zona"]


def test_no_se_muestran_grupos_de_pocas_personas(crear_proyecto):
    p = crear_proyecto("regresion")
    pocos = pd.DataFrame({"cliente": [f"C{i % 5}" for i in range(60)]})
    muchos = pd.DataFrame({"cliente": [f"C{i % 20}" for i in range(60)]})
    assert entrenamiento.grupo_chico(p, pocos)
    assert not entrenamiento.grupo_chico(p, muchos)
    assert entrenamiento.grupo_chico(p, muchos.head(21))
