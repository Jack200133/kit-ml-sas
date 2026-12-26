"""Lo que se imprime y lo que se escribe en disco."""

from __future__ import annotations

import errno
import json
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from mlsas import salida
from mlsas.errores import del_disco


def test_json_de_cualquier_cosa():
    @dataclass
    class Ficha:
        cuando: date
        valores: list

    texto = salida.volcar_json(
        {1: Ficha(date(2026, 1, 5), [np.float64("nan"), np.int64(3), float("inf"), "ñ"])}
        | {"ruta": Path("a") / "b", "conjunto": {1}, "sí": np.bool_(True)}
    )
    assert json.loads(texto) == {
        "1": {"cuando": "2026-01-05", "valores": [None, 3, None, "ñ"]},
        "ruta": "a/b",
        "conjunto": [1],
        "sí": True,
    }
    assert "ñ" in texto


def test_escribir_es_de_una_sola_vez(tmp_path, monkeypatch):
    ruta = tmp_path / "nueva" / "a.json"
    salida.volcar_json({"a": 1}, ruta)

    def falla(*_):
        raise OSError(errno.ENOSPC, "lleno")

    monkeypatch.setattr(os, "replace", falla)
    with pytest.raises(OSError):
        salida.volcar_json({"a": 2}, ruta)
    assert salida.leer_json(ruta) == {"a": 1}
    assert [x.name for x in ruta.parent.iterdir()] == ["a.json"]


def test_insistir_se_rinde(monkeypatch):
    esperas = []
    monkeypatch.setattr(salida.time, "sleep", esperas.append)

    def nunca():
        raise PermissionError

    with pytest.raises(PermissionError):
        salida.insistir(nunca)
    assert sum(esperas) == pytest.approx(2.0)


def test_una_carpeta_temporal_que_no_se_deja_borrar(monkeypatch, capsys):
    """En Windows el antivirus la retiene un instante; perder lo ya hecho por eso, no."""
    monkeypatch.setattr(salida.time, "sleep", lambda _: None)
    borrar, intentos = salida.shutil.rmtree, []

    def retenida(carpeta, *_):
        intentos.append(carpeta)
        if len(intentos) < 3:
            raise PermissionError
        borrar(carpeta)

    monkeypatch.setattr(salida.shutil, "rmtree", retenida)
    with salida.carpeta_temporal() as carpeta:
        (carpeta / "a.txt").write_text("a", encoding="utf-8")
    assert not carpeta.exists() and capsys.readouterr().err == ""

    def nunca(*_):
        raise PermissionError

    monkeypatch.setattr(salida.shutil, "rmtree", nunca)
    with salida.carpeta_temporal() as carpeta:
        pass
    assert f"No se pudo borrar {carpeta}" in capsys.readouterr().err
    borrar(carpeta)


@pytest.mark.parametrize("contenido", [b"", b"{", b"[1]", b"\xff\xfe", b"null"])
def test_leer_json_tolera_archivos_danados(tmp_path, contenido):
    ruta = tmp_path / "a.json"
    ruta.write_bytes(contenido)
    assert salida.leer_json(ruta) is None
    assert salida.leer_json(tmp_path / "no-existe.json") is None


def test_numeros_para_personas():
    casos = [(None, "—"), (float("nan"), "—"), (float("inf"), "—"), (True, "sí")]
    casos += [(1234567, "1,234,567"), (0.12345, "0.123"), (2500.0, "2,500"), ("texto", "texto")]
    assert [salida.numero(v) for v, _ in casos] == [t for _, t in casos]


def test_tabla_no_se_parte():
    texto = salida.tabla(["a", "nombre"], [[1.5, "uno|dos\ntres"], [2, "ñ"]])
    renglones = texto.splitlines()
    assert len(renglones) == 4 and len({len(x) for x in renglones}) == 1
    assert "uno\\|dos tres" in texto


def test_errores_de_disco_en_palabras():
    assert "espacio" in del_disco(OSError(errno.ENOSPC, "x")).mensaje
    permiso = del_disco(PermissionError(errno.EACCES, "x", "salida.csv"))
    assert "salida.csv" in permiso.mensaje and "Excel" in permiso.que_hacer
    assert del_disco(OSError(errno.EROFS, "x")).codigo_salida == 1
    assert del_disco(FileNotFoundError()) is None and del_disco(ValueError()) is None
