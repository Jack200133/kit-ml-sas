"""El generador de subagentes, contra un repositorio de juguete."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "herramientas"))

import generar  # noqa: E402

AGENTE = """---
name: ml-revisor
description: "Revisa: busca \\"fugas\\" en un año de datos."
acceso: lectura
skills: [ml-uno, ml-dos]
---

Eres revisor.

Ruta: C:\\datos\\x y \"\"\"comillas\"\"\".
"""
PLUGIN = generar.PLUGIN
SALIDAS = [
    PLUGIN / "agents/ml-revisor.md",
    PLUGIN / "codex/agents/ml-revisor.toml",
    PLUGIN / "skills/ml-uno/references/agente-ml-revisor.md",
    PLUGIN / "skills/ml-dos/references/agente-ml-revisor.md",
]


@pytest.fixture
def repo(tmp_path):
    for skill in ("ml-uno", "ml-dos"):
        (tmp_path / PLUGIN / "skills" / skill).mkdir(parents=True)
    (tmp_path / "agentes").mkdir()
    (tmp_path / "agentes/ml-revisor.md").write_text(AGENTE, encoding="utf-8")
    return tmp_path


def _correr(repo: Path, *argumentos: str) -> int:
    return generar.main(["--raiz", str(repo), *argumentos])


def test_genera_para_los_tres_programas(repo):
    assert _correr(repo, "--check") == 1
    assert _correr(repo) == 0
    assert _correr(repo, "--check") == 0
    for ruta in SALIDAS:
        datos = (repo / ruta).read_bytes()
        assert b"\r" not in datos and not datos.startswith(b"\xef\xbb\xbf")
    descripcion = 'Revisa: busca "fugas" en un año de datos.'
    cuerpo = AGENTE.split("---\n\n", 1)[1]

    _, encabezado, resto = (repo / SALIDAS[0]).read_text("utf-8").split("---\n", 2)
    campos = yaml.safe_load(encabezado)
    assert (campos["name"], campos["description"]) == ("ml-revisor", descripcion)
    assert campos["tools"] == "Read, Grep, Glob"
    assert resto.strip() == cuerpo.strip()

    codex = tomllib.loads((repo / SALIDAS[1]).read_text("utf-8"))
    assert (codex["name"], codex["description"]) == ("ml-revisor", descripcion)
    assert codex["developer_instructions"].endswith(cuerpo)
    assert "Sólo lees" in codex["developer_instructions"]  # Codex no limita las herramientas


def test_el_fin_de_linea_de_windows_no_cuenta(repo):
    _correr(repo)
    for ruta in SALIDAS:
        (repo / ruta).write_bytes((repo / ruta).read_bytes().replace(b"\n", b"\r\n"))
    assert _correr(repo, "--check") == 0


def test_borra_lo_que_ya_no_sale_de_ninguna_fuente(repo):
    _correr(repo)
    fuente = repo / "agentes/ml-revisor.md"
    fuente.write_text(AGENTE.replace(", ml-dos", ""), encoding="utf-8")
    assert _correr(repo, "--check") == 1
    assert _correr(repo) == 0
    assert [(repo / r).exists() for r in SALIDAS] == [True, True, True, False]


def test_no_borra_un_archivo_que_no_genero(repo, capsys):
    ajeno = repo / PLUGIN / "agents/mio.md"
    ajeno.parent.mkdir()
    ajeno.write_text("mío\n", encoding="utf-8")
    assert _correr(repo) == 1
    assert "mio.md" in capsys.readouterr().err
    assert ajeno.exists()


@pytest.mark.parametrize(
    ("antes", "despues", "mensaje"),
    [
        ("name: ml-revisor", "name: otro", "el archivo se llama"),
        ("acceso: lectura", "acceso: total", "acceso debe ser"),
        ("acceso: lectura\n", "", "falta 'acceso'"),
        ("acceso: lectura", "acceso: lectura\nmodel: x", "sobra 'model'"),
        ("ml-dos]", "ml-tres]", "no existe la skill 'ml-tres'"),
        ('de datos."', "de datos.", "comillas"),
        ("---\nname", "name", "falta el encabezado"),
    ],
)
def test_dice_que_tiene_mal_la_fuente(repo, capsys, antes, despues, mensaje):
    assert antes in AGENTE
    (repo / "agentes/ml-revisor.md").write_text(AGENTE.replace(antes, despues, 1), "utf-8")
    assert _correr(repo) == 1
    error = capsys.readouterr().err
    assert "agentes/ml-revisor.md" in error and mensaje in error


def test_los_subagentes_del_kit_estan_al_dia():
    assert generar.main(["--check"]) == 0
    assert len(list((REPO / PLUGIN / "agents").glob("*.md"))) == 5
