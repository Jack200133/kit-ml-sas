"""``mlsas nuevo``, la plantilla del proyecto y los ejemplos de las skills que hablan de ella."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from mlsas import cli, config, estado, extraccion, instalador, proyecto_nuevo, recursos
from mlsas.errores import ErrorConfiguracion, ErrorMLSAS

TIPOS = config.TIPOS
FALTA = {
    "caso.decision", "caso.descripcion", "caso.poblacion", "caso.duenos.negocio",
    "caso.duenos.tecnico", "caso.duenos.aprueba", "datos.entidad", "datos.fecha",
    "datos.objetivo", "datos.unidad", "metrica.aceptable", "metrica.alerta",
}  # fmt: skip
con_git = pytest.mark.skipif(shutil.which("git") is None, reason="falta git")


@pytest.fixture(autouse=True)
def _entorno_limpio(monkeypatch, tmp_path):
    casa = tmp_path / "casa"
    casa.mkdir()
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(casa))
    for variable in ("MLSAS_TRABAJO", "MLSAS_PROYECTO", "SAS_LIB_TRABAJO", "CLAUDE_CONFIG_DIR",
                     "CODEX_HOME", "COPILOT_HOME"):  # fmt: skip
        monkeypatch.delenv(variable, raising=False)


def _crear(carpeta: Path, tipo: str = "pronostico", **opciones):
    return proyecto_nuevo.crear(carpeta, tipo, **{"arneses": ["ninguno"], **opciones})


def _completar(carpeta: Path) -> config.Proyecto:
    """Responde lo que falta, como lo haría una persona en su editor."""
    ruta = carpeta / "proyecto.yaml"
    c = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    c["caso"].update(decision="cuánto comprar", descripcion="ventas", poblacion="todas")
    c["caso"]["duenos"] = dict.fromkeys(("negocio", "tecnico", "aprueba"), "alguien")
    c["datos"].update(entidad=["producto", "bodega"], fecha="semana", objetivo="unidades")
    if "unidad" in c["datos"]:
        c["datos"]["unidad"] = "cajas"
    if c["caso"]["tipo"] == "clasificacion":
        c["datos"]["maduracion"] = 1
    c["metrica"].update(aceptable=0.7, alerta=0.7)
    ruta.write_text(yaml.safe_dump(c, allow_unicode=True), encoding="utf-8")
    return config.cargar(carpeta)


def _programas_del_ejemplo(carpeta: Path) -> None:
    texto = (carpeta / "sas/historia/LEEME.md").read_text(encoding="utf-8")
    for numero, codigo in enumerate(re.findall(r"```sas\n(.*?)```", texto, re.S), 1):
        ruta = carpeta / f"sas/historia/{numero:02d}_paso.sas"
        ruta.write_text(codigo, encoding="utf-8")


def _pytest(carpeta: Path) -> str:
    entorno = {**os.environ, "PYTHONPATH": str(Path(config.__file__).parents[1])}
    entorno["PYTHONUTF8"], entorno["PYTHONIOENCODING"] = "1", "utf-8"
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider"],
        cwd=carpeta, env=entorno, capture_output=True, encoding="utf-8", errors="replace",
    )  # fmt: skip
    return r.stdout + r.stderr


# --- la plantilla ---------------------------------------------------------------------------


@pytest.mark.parametrize("tipo", TIPOS)
@pytest.mark.parametrize("frecuencia", ["diaria", "semanal", "mensual"])
def test_caso_pide_solo_lo_que_decide_una_persona(tmp_path, tipo, frecuencia):
    r = _crear(tmp_path / "mi proyecto año", tipo, frecuencia=frecuencia, git=False)
    p = config.cargar(r.carpeta)
    esperado = FALTA ^ ({"datos.unidad", "datos.maduracion"} if tipo == "clasificacion" else set())
    hallazgos = config.revisar(p)
    assert {x.donde for x in hallazgos} == esperado
    assert len(hallazgos) == len(esperado)
    assert (p.nombre, p.tipo, p.datos.frecuencia) == ("mi-proyecto-anio", tipo, frecuencia)
    assert config.revisar(_completar(r.carpeta)) == []


def test_pronostico_semanal_usa_ocho_cortes(tmp_path):
    p = config.cargar(_crear(tmp_path / "x", git=False).carpeta)
    assert (p.datos.frecuencia, p.validacion.cortes) == ("semanal", 8)


@pytest.mark.parametrize("tipo", TIPOS)
def test_por_dia_la_prueba_cubre_una_semana(tmp_path, tipo):
    p = config.cargar(_crear(tmp_path / "x", tipo, frecuencia="diaria", git=False).carpeta)
    v = p.validacion
    assert v.prueba * (v.horizonte if tipo == "pronostico" else 1) == 7 and v.cortes >= 7


@pytest.mark.parametrize("tipo", TIPOS)
def test_el_ejemplo_de_sas_pasa_la_revision(tmp_path, tipo):
    carpeta = _crear(tmp_path / "x", tipo, git=False).carpeta
    p = _completar(carpeta)
    paso_datos = estado.revisar(p)["pasos"][2]
    assert paso_datos["estado"] == estado.FALTA, "el ejemplo no debe contar como programa"
    _programas_del_ejemplo(carpeta)
    r = extraccion.extraer(p, "historia", p.periodo("2025-01-06"), solo_revisar=True)
    assert [h for paso in r["pasos"] for h in paso["hallazgos"]] == []


def test_marcadores(tmp_path, monkeypatch):
    for ruta, texto in proyecto_nuevo._archivos({"nombre": "x", "tipo": "regresion"}).items():
        assert "{{" not in texto, ruta
    plantilla = tmp_path / "plantilla"
    plantilla.mkdir()
    (plantilla / "a.md").write_text("{{nombre}} {{otro}}", encoding="utf-8")
    monkeypatch.setattr(recursos, "carpeta", lambda _: plantilla)
    with pytest.raises(ErrorMLSAS, match="otro"):
        proyecto_nuevo.copiar_base(tmp_path / "x", {"nombre": "x", "tipo": "regresion"})


def test_los_archivos_con_punto_llegan(tmp_path):
    escritos = proyecto_nuevo.copiar_base(tmp_path, {"nombre": "x", "tipo": "pronostico"})
    ocultos = {x for x in escritos if x.startswith(".")}
    assert ocultos == {
        ".gitignore",
        ".gitattributes",
        ".env.example",
        ".github/pull_request_template.md",
    }
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8") == "@AGENTS.md\n"
    assert len((tmp_path / "AGENTS.md").read_text(encoding="utf-8").splitlines()) < 80
    assert not [x for x in escritos if "_por_tipo" in x or "__pycache__" in x]
    assert proyecto_nuevo.copiar_base(tmp_path, {"nombre": "x", "tipo": "pronostico"}) == []


def test_env_de_ejemplo_no_trae_valores(tmp_path):
    proyecto_nuevo.copiar_base(tmp_path, {"nombre": "x", "tipo": "pronostico"})
    valores = config.leer_env(tmp_path / ".env.example")
    assert {k: v for k, v in valores.items() if v} == {
        "SAS_METODO": "auto", "SAS_PUERTO": "8591", "SAS_LIMITE_ABRIR": "120",
        "SAS_LIMITE_PASO": "3600", "AVISO_CUANDO": "siempre", "SMTP_PUERTO": "587",
    }  # fmt: skip


# --- las pruebas que recibe el proyecto -----------------------------------------------------


@con_git
def test_pruebas_del_proyecto(tmp_path):
    carpeta = _crear(tmp_path / "año nuevo").carpeta
    assert "1 passed, 4 skipped" in _pytest(carpeta)

    _completar(carpeta)
    _programas_del_ejemplo(carpeta)
    assert "4 passed, 1 skipped" in _pytest(carpeta)

    # Cada prueba tiene que notar aquello para lo que existe.
    (carpeta / "src/variables.py").write_text(
        "def construir(df, contexto):\n"
        "    df['manana'] = df.groupby(list(contexto.entidad))[contexto.objetivo].shift(-1)\n"
        "    return df\n",
        encoding="utf-8",
    )
    programa = carpeta / "sas/historia/01_paso.sas"
    texto = programa.read_text(encoding="utf-8")
    programa.write_text(texto.replace("table &LIB..BASE", "table VENTAS.BASE"), encoding="utf-8")
    (carpeta / "datos").mkdir()
    (carpeta / "datos/x.csv").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "-f", "datos/x.csv"], cwd=carpeta, check=True)
    salida = _pytest(carpeta)
    assert "3 failed, 1 passed, 1 skipped" in salida
    assert "usa información futura" in salida and "git rm --cached" in salida


# --- el comando -----------------------------------------------------------------------------


def test_sin_tipo_explica_como_elegir(tmp_path, capsys):
    assert cli.principal(["nuevo", str(tmp_path / "x")]) == 2
    error = capsys.readouterr().err
    assert all(t in error for t in TIPOS)
    assert not (tmp_path / "x").exists()
    assert cli.principal(["nuevo", str(tmp_path / "x"), "--tipo", "otro"]) == 2


@con_git
def test_comando_completo(tmp_path, capsys):
    destino = tmp_path / "Pronóstico de Ventas"
    assert cli.principal(["nuevo", str(destino), "--tipo", "pronostico", "--simular"]) == 0
    assert "SIMULACIÓN" in capsys.readouterr().out
    assert not destino.exists()

    assert cli.principal(["nuevo", str(destino), "--tipo", "pronostico", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["nombre"] == "pronostico-de-ventas"
    assert r["arneses"] == list(instalador.ARNESES)
    assert len(r["siguientes"]) == 3 and r["pendientes"] == []
    assert (destino / ".git/HEAD").read_text(encoding="utf-8").strip() == "ref: refs/heads/main"
    assert (destino / ".claude/skills/ml-definir-caso/SKILL.md").is_file()
    assert "mlsas:inicio" in (destino / "AGENTS.md").read_text(encoding="utf-8")
    assert estado.revisar(config.cargar(destino))["pasos"][1]["estado"] == estado.HECHO

    antes = {x: x.read_bytes() for x in destino.rglob("*") if x.is_file()}
    assert cli.principal(["nuevo", str(destino), "--tipo", "pronostico"]) == 0
    assert antes == {x: x.read_bytes() for x in destino.rglob("*") if x.is_file()}


@con_git
def test_sobre_un_repositorio_que_ya_existe(tmp_path, monkeypatch, capsys):
    subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
    repo = tmp_path / "repo"
    propios = {"README.md": "mío\n", ".gitignore": "*.joblib\n.env\n", "CLAUDE.md": "reglas\n"}
    for nombre, texto in propios.items():
        (repo / nombre).write_text(texto, encoding="utf-8")
    (repo / "AGENTS.md").write_text("mis reglas\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    assert cli.principal(["nuevo", ".", "--tipo", "clasificacion", "--json"]) == 3
    r = json.loads(capsys.readouterr().out)
    for nombre, texto in propios.items():
        assert (repo / nombre).read_text(encoding="utf-8") == texto
        assert nombre in r["ya_estaban"] and nombre not in r["creados"]
    assert r["con_bloque"] == ["AGENTS.md"] and "AGENTS.md" not in r["ya_estaban"]
    assert (repo / "AGENTS.md").read_text(encoding="utf-8").startswith("mis reglas\n")
    assert r["git"] == "ya estaba"
    privados, modelo, claude = r["pendientes"]
    assert "datos/" in privados and "*.egp" in privados and " .env " not in privados
    assert "modelos/campeon/modelo.joblib" in modelo
    assert "CLAUDE.md" in claude and "@AGENTS.md" in claude

    # Hacer lo que dice el aviso lo resuelve.
    (repo / ".gitignore").write_text(
        "*.joblib\n.env\ndatos/\nreportes/\n.mlsas/\nmodelos/candidatos/\nmodelos/anteriores/\n"
        "*.egp\n!modelos/campeon/**\n",
        encoding="utf-8",
    )
    (repo / "CLAUDE.md").write_text("reglas\n@AGENTS.md\n", encoding="utf-8")
    assert cli.principal(["nuevo", ".", "--tipo", "clasificacion"]) == 0


def test_se_puede_cambiar_de_tipo_mientras_este_vacio(tmp_path, capsys):
    """El tipo correcto se sabe hasta que se define el caso, y para entonces ya hay carpeta."""
    destino, todos = tmp_path / "compras", ["claude", "codex", "copilot"]
    _crear(destino, "regresion", nombre="compra-clientes", git=False, arneses=todos)
    (destino / ".env").write_text("SAS_USUARIO=x\n", encoding="utf-8")
    (destino / "docs/decisiones.md").write_text("mío\n", encoding="utf-8")
    reglas = (destino / "AGENTS.md").read_text(encoding="utf-8")
    (destino / "AGENTS.md").write_text(reglas + "Regla mía\n", encoding="utf-8")
    ensayo = _crear(destino, "pronostico", git=False, simular=True, arneses=todos)
    assert config.cargar(destino).tipo == "regresion" and "proyecto.yaml" in ensayo.rehechos
    assert cli.principal(["nuevo", str(destino), "--tipo", "pronostico", "--sin-git"]) == 0
    assert "Era de tipo regresion" in capsys.readouterr().out
    _crear(tmp_path / "nuevo", "pronostico", nombre="compra-clientes", git=False, arneses=todos)
    for uno in (x for x in (tmp_path / "nuevo").rglob("*") if x.is_file()):
        otro = destino / uno.relative_to(tmp_path / "nuevo")
        if otro.name == "AGENTS.md":
            assert otro.read_text(encoding="utf-8") == uno.read_text("utf-8") + "Regla mía\n"
        elif otro.name != "decisiones.md":
            assert otro.read_bytes() == uno.read_bytes(), otro
    assert (destino / "docs/decisiones.md").read_text(encoding="utf-8") == "mío\n"
    assert (destino / ".env").is_file()


def test_no_mezcla_tipos_ni_pisa_un_archivo(tmp_path):
    _crear(tmp_path / "x", "pronostico", git=False)
    yaml_ = tmp_path / "x" / "proyecto.yaml"
    antes = yaml_.read_text(encoding="utf-8").replace("horizonte: 4", "horizonte: 6")
    yaml_.write_text(antes, encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="proyecto.yaml ya no está como se creó"):
        _crear(tmp_path / "x", "regresion", git=False)
    assert yaml_.read_text(encoding="utf-8") == antes
    yaml_.write_text(antes.replace("tipo: pronostico", "tipo: otro"), encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="tipo 'otro'"):
        _crear(tmp_path / "x", "regresion", git=False)
    (tmp_path / "archivo").write_text("", encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="es un archivo"):
        _crear(tmp_path / "archivo")
    with pytest.raises(ErrorConfiguracion, match="claud"):
        _crear(tmp_path / "y", arneses=["claud"])
    assert not (tmp_path / "y").exists()


def test_sin_git(tmp_path, monkeypatch):
    def falta(*_, **__):
        raise FileNotFoundError("git")

    monkeypatch.setattr(proyecto_nuevo.subprocess, "run", falta)
    r = _crear(tmp_path / "x")
    assert (r.carpeta / "proyecto.yaml").is_file()
    assert "git init" in r.pendientes[0]


@pytest.mark.parametrize(
    ("origen", "esperado"),
    [
        (None, "kit-ml-sas[sas]==9.9"),
        ({"url": "file:///x", "dir_info": {}}, "github.com/Jack200133/"),
        (
            {"url": "https://u:secreto@ejemplo.org/kit.git", "vcs_info": {"commit_id": "abc"}},
            "kit-ml-sas[sas] @ git+https://ejemplo.org/kit.git@abc",
        ),
        (  # quien no tiene git instala el ZIP
            {"url": "https://u:secreto@ejemplo.org/kit.zip", "archive_info": {"hash": "x"}},
            "kit-ml-sas[sas] @ https://ejemplo.org/kit.zip",
        ),
    ],
)
def test_requisito_dice_de_donde_salio_el_kit(monkeypatch, origen, esperado):
    class Kit:
        version = "9.9"

        def read_text(self, _):
            return json.dumps(origen) if origen else None

    monkeypatch.setattr(proyecto_nuevo.metadata, "distribution", lambda _: Kit())
    assert esperado in proyecto_nuevo._requisito()
    assert "secreto" not in proyecto_nuevo._requisito()


# --- lo que dicen las skills ----------------------------------------------------------------


def test_ejemplos_de_la_entrevista_son_validos(tmp_path):
    guia = recursos.carpeta(
        "plugins/kit-ml-sas/skills/ml-definir-caso/references/entrevista.md"
    ).read_text(encoding="utf-8")
    completo, cambios = (yaml.safe_load(x) for x in re.findall(r"```yaml\n(.*?)```", guia, re.S))
    assert config.revisar(config.desde_dict(completo, tmp_path)) == []

    # El segundo trae «sólo lo que cambia»: se escribe sobre un proyecto recién creado.
    carpeta = _crear(tmp_path / "x", "clasificacion", git=False).carpeta
    nuevo = yaml.safe_load((carpeta / "proyecto.yaml").read_text(encoding="utf-8"))
    for seccion, valores in cambios.items():
        nuevo[seccion].update(valores)
    nuevo["caso"]["duenos"] = completo["caso"]["duenos"]
    assert config.revisar(config.desde_dict(nuevo, tmp_path)) == []
