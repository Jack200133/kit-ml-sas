"""Las revisiones del repositorio: primero con errores puestos a propósito, después el kit."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "herramientas"))

import revisar  # noqa: E402

SKILL = '---\nname: ml-uno\ndescription: "Hace una cosa. Úsala cuando la pidan."\n---\n\n# Uno\n'


@pytest.fixture
def raiz(tmp_path):
    _escribir(tmp_path / revisar.SKILLS / "ml-uno/SKILL.md", SKILL)
    return tmp_path


def _escribir(ruta: Path, texto: str | bytes) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(texto if isinstance(texto, bytes) else texto.encode("utf-8"))
    return ruta


# --- skills -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "mensaje"),
    [
        (SKILL.replace("name: ml-uno", "name: ml-dos"), "la carpeta se llama 'ml-uno'"),
        (SKILL.replace('"', ""), "entre comillas"),
        (SKILL.replace("Hace una cosa", "x" * 1100), "van de 1 a 1024"),
        (SKILL.replace("\n---\n\n", "\nmodel: x\n---\n\n"), "no tiene: model"),
        (SKILL + "ñ" * 3800, "el máximo es 7500"),
        ("\ufeff" + SKILL, "BOM"),
        ("# Sin encabezado\n", "falta el encabezado"),
    ],
)
def test_skill_con_un_error(raiz, texto, mensaje):
    assert list(revisar.revisar_skills(raiz)) == []
    _escribir(raiz / revisar.SKILLS / "ml-uno/SKILL.md", texto)
    (hallazgo,) = revisar.revisar_skills(raiz)
    assert mensaje in hallazgo.mensaje


def test_carpeta_sin_skill_o_con_acentos(raiz):
    (raiz / revisar.SKILLS / "ml-vacia").mkdir()
    _escribir(raiz / revisar.SKILLS / "ml-año/SKILL.md", SKILL.replace("ml-uno", "ml-año"))
    mensajes = [h.mensaje for h in revisar.revisar_skills(raiz)]
    assert len(mensajes) == 2
    assert any("sin acento" in m for m in mensajes) and "falta este archivo" in mensajes


# --- enlaces ----------------------------------------------------------------------------------


def test_enlaces(raiz):
    uno = raiz / revisar.SKILLS / "ml-uno"
    _escribir(uno / "references/a.md", "[vuelve](../SKILL.md) [b](b.md)\n")
    _escribir(raiz / "docs/tema.md", "[web](https://ejemplo.com) [aquí](#aqui)\n")
    _escribir(
        uno / "SKILL.md",
        f"{SKILL}[bien](references/a.md#parte) `references/falta.md`\n"
        "[fuera](../../../../docs/tema.md)\n",
    )
    hallados = [(h.archivo.rsplit("/", 1)[1], h.linea, h.mensaje) for h in _enlaces(raiz)]
    assert [(a, n) for a, n, _ in hallados] == [("SKILL.md", 7), ("SKILL.md", 8), ("a.md", 1)]
    assert "references/falta.md, que no existe" in hallados[0][2]
    assert "fuera de la skill" in hallados[1][2]


def _enlaces(raiz):
    return sorted(revisar.revisar_enlaces(raiz))


# --- comandos ---------------------------------------------------------------------------------


def test_citas():
    texto = (
        "El paquete mlsas entrena solo. Usa `mlsas estado` y `python -m mlsas correr --forzar`.\n"
        "```text\n"
        "mlsas desplegar pc        (o docker)\n"
        ".venv\\Scripts\\mlsas.exe caso   # comentario\n"
        "```\n"
        "`import mlsas` y `kit-mlsas otro`\n"
    )
    assert list(revisar.citas(texto)) == [
        (1, "estado"),
        (1, "correr --forzar"),
        (3, "desplegar pc"),
        (4, "caso"),
    ]


@pytest.mark.parametrize(
    ("orden", "mensaje"),
    [
        ("estado", None),
        ("--version", None),
        ("instalar --para claude codex --simular", None),
        ("instalar --para ... --en CARPETA", None),
        ('promover VERSION --aprobado-por "Su nombre"', None),
        ("<comando> --lo-que-sea", None),
        ("volar", "no existe el comando 'mlsas volar'"),
        ("estado|volar", "no existe el comando 'mlsas volar'"),
        ("estado --rapido", "'mlsas estado' no tiene la opción --rapido"),
        ("instalar --para emacs", "no acepta --para emacs"),
    ],
)
def test_comandos(orden, mensaje):
    from mlsas import cli

    hallado = revisar.revisar_comando(cli.construir(), orden)
    assert (hallado is None) if mensaje is None else mensaje in hallado


def test_comando_inventado_en_un_documento(raiz):
    _escribir(raiz / "docs/tema.md", "Corre:\n\n```bash\nmlsas volar --alto\n```\n")
    (hallazgo,) = revisar.revisar_comandos(raiz)
    assert str(hallazgo) == "docs/tema.md:4: no existe el comando 'mlsas volar'"


# --- versiones y fichas -----------------------------------------------------------------------


def test_versiones(tmp_path):
    manifiesto = (revisar.generar.PLUGIN / ".claude-plugin/plugin.json").as_posix()
    tienda = ".claude-plugin/marketplace.json"
    for ruta in (
        "pyproject.toml",
        "src/mlsas/__init__.py",
        manifiesto,
        tienda,
        ".agents/plugins/marketplace.json",
    ):
        (tmp_path / ruta).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / ruta, tmp_path / ruta)
    assert list(revisar.revisar_versiones(tmp_path)) == []

    datos = json.loads((tmp_path / manifiesto).read_text("utf-8"))
    _escribir(tmp_path / manifiesto, json.dumps({**datos, "version": "9.9.9"}))
    catalogo = json.loads((tmp_path / tienda).read_text("utf-8"))
    catalogo["plugins"][0]["source"] = "./otra"
    _escribir(tmp_path / tienda, json.dumps(catalogo))
    hallados = {h.archivo: h.mensaje for h in revisar.revisar_versiones(tmp_path)}
    assert set(hallados) == {manifiesto, tienda}
    assert "9.9.9" in hallados[manifiesto] and "./otra" in hallados[tienda]


def test_fichas_de_tablas_fuera_de_los_ejemplos(raiz):
    ficha = "---\ntype: Tabla SAS\n---\n\n# Ventas\n"
    _escribir(raiz / "plantillas/demo/catalogo/ventas.md", ficha)
    _escribir(raiz / "docs/formato.md", f"Así se ve:\n\n```\n{ficha}```\n")
    assert list(revisar.revisar_fichas(raiz)) == []
    _escribir(raiz / "catalogo/tablas/clientes.md", ficha)
    assert [h.archivo for h in revisar.revisar_fichas(raiz)] == ["catalogo/tablas/clientes.md"]


# --- el kit -----------------------------------------------------------------------------------


@pytest.mark.parametrize("revision", revisar.REVISIONES, ids=lambda r: r.__name__)
def test_el_kit_cuadra(revision):
    hallazgos = "\n".join(map(str, sorted(revision(REPO))))
    assert not hallazgos, f"\n{hallazgos}"
    assert len(list((REPO / revisar.SKILLS).glob("*/SKILL.md"))) == 11
