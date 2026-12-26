"""Un modelo guardado se abre igual, o no se abre."""

from __future__ import annotations

import json

import numpy as np
import pytest

from mlsas import campeon, datos, modelo, prediccion, promocion
from mlsas.errores import ErrorModelo


def test_se_guarda_y_se_abre_igual(crear_proyecto, guardar_candidato, _modelo_chico):
    p = crear_proyecto("regresion", "con espacios y acéntos")
    carpeta = guardar_candidato(p, "v1")
    abierto = modelo.cargar(carpeta)
    base = datos.cargar(p, "historia")
    tabla = abierto.receta.preparar(base.df)
    antes = _modelo_chico.predecir(tabla, base.corte)
    assert np.allclose(antes["prediccion"], abierto.predecir(tabla, base.corte)["prediccion"])
    ficha = modelo.leer_ficha(carpeta)
    assert ficha["sha256"] == modelo.sha256(carpeta / modelo.ARCHIVO)
    assert "scikit-learn==" in (carpeta / "requisitos.txt").read_text(encoding="utf-8")
    assert not list(carpeta.glob("*.tmp"))


def test_un_byte_distinto_y_no_se_abre(crear_proyecto, guardar_candidato, monkeypatch):
    p = crear_proyecto("regresion")
    carpeta = guardar_candidato(p, "v1")
    archivo = carpeta / modelo.ARCHIVO
    contenido = bytearray(archivo.read_bytes())
    contenido[len(contenido) // 2] ^= 1
    archivo.write_bytes(contenido)
    monkeypatch.setattr("joblib.load", lambda _: pytest.fail("abrió un archivo cambiado"))
    with pytest.raises(ErrorModelo, match="huella"):
        modelo.cargar(carpeta)


def test_sin_huella_conocida_no_se_abre(crear_proyecto, guardar_candidato):
    carpeta = guardar_candidato(crear_proyecto("regresion"), "v1")
    (carpeta / "ficha.json").unlink()
    with pytest.raises(ErrorModelo, match="huella"):
        modelo.cargar(carpeta)


def test_ficha_danada_da_un_mensaje_entendible(crear_proyecto, guardar_candidato):
    carpeta = guardar_candidato(crear_proyecto("regresion"), "v1")
    (carpeta / "ficha.json").write_text('{"version": ', encoding="utf-8")
    with pytest.raises(ErrorModelo, match="está dañado"):
        modelo.cargar(carpeta)


def test_otra_version_de_scikit_learn_se_dice_antes_de_abrir(crear_proyecto, guardar_candidato):
    carpeta = guardar_candidato(crear_proyecto("regresion", "mi carpeta"), "v1")
    ficha = json.loads((carpeta / "ficha.json").read_text(encoding="utf-8"))
    ficha["versiones"]["scikit-learn"] = "1.2.0"
    (carpeta / "ficha.json").write_text(json.dumps(ficha), encoding="utf-8")
    with pytest.raises(ErrorModelo) as error:
        modelo.cargar(carpeta)
    assert "scikit-learn 1.2.0 (aquí:" in error.value.mensaje
    assert f'-r "{(carpeta / "requisitos.txt").as_posix()}"' in error.value.que_hacer


def test_un_joblib_que_no_es_del_kit_no_se_acepta(tmp_path):
    import joblib

    joblib.dump({"a": 1}, tmp_path / modelo.ARCHIVO)
    with pytest.raises(ErrorModelo, match="no es un modelo"):
        modelo.cargar(tmp_path, modelo.sha256(tmp_path / modelo.ARCHIVO))


def test_produccion_usa_las_variables_con_que_se_entreno(crear_proyecto):
    from mlsas import entrenamiento

    p = crear_proyecto("regresion", modelo={"candidatos": ["lineal"]})
    ruta = p.ruta(p.modelo.variables)
    ruta.parent.mkdir(parents=True)
    texto = 'def construir(df, contexto):\n    df["doble"] = df["uso"] * {}\n    return df\n'
    ruta.write_text(texto.format(2), encoding="utf-8")
    r = entrenamiento.entrenar(p)
    promocion.promover(p, r.version, "Ana Prueba")
    corte = p.periodo("2025-02")
    antes = prediccion.predecir(p, corte).df["prediccion"]
    for cambio in (texto.format(-50), None):
        if cambio:
            ruta.write_text(cambio, encoding="utf-8")
        else:
            ruta.unlink()
        assert np.allclose(antes, prediccion.predecir(p, corte).df["prediccion"])
    copia = campeon.carpeta(p) / "variables.py"
    assert copia.read_text(encoding="utf-8") == texto.format(2)


def test_la_huella_de_un_texto_no_depende_de_windows():
    assert modelo.sha256_texto("a\r\nb\r\n") == modelo.sha256_texto("a\nb\n")
