"""El instalador, contra un kit de juguete: dos skills y un subagente."""

from __future__ import annotations

import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest

from mlsas import instalador, recursos
from mlsas.cli import principal
from mlsas.errores import ErrorConfiguracion, ErrorMLSAS

REPO = Path(__file__).resolve().parents[1]
SKILL = "ml-uno/SKILL.md"


def _escribir(ruta: Path, texto: str | bytes) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(texto if isinstance(texto, bytes) else texto.encode("utf-8"))
    return ruta


@pytest.fixture
def casa(tmp_path, monkeypatch):
    """Una carpeta personal vacía, para no mirar ni tocar la de quien corre las pruebas."""
    casa = tmp_path / "casa"
    casa.mkdir()
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(casa))
    for variable in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "MLSAS_PROYECTO"):
        monkeypatch.delenv(variable, raising=False)
    return casa


@pytest.fixture
def kit(tmp_path, casa, monkeypatch):
    """Carpeta ``plugins/kit-ml-sas`` del kit de juguete; las plantillas son las de verdad."""
    raiz = tmp_path / "kit"
    plugin = raiz / "plugins/kit-ml-sas"
    _escribir(plugin / "skills" / SKILL, "---\nname: ml-uno\n---\n\nUno: qué hacer.\n")
    _escribir(plugin / "skills/ml-uno/references/detalle.md", "Detalle.\n")
    _escribir(plugin / "skills/ml-uno/assets/figura.png", b"\x89PNG\r\n\x1a\n\0\0")
    _escribir(plugin / "skills/ml-dos/SKILL.md", "---\nname: ml-dos\n---\n\nDos.\n")
    _escribir(plugin / "agents/ml-revisor.md", "---\nname: ml-revisor\n---\n\nRevisa.\n")
    _escribir(plugin / "codex/agents/ml-revisor.toml", 'name = "ml-revisor"\n')
    monkeypatch.setattr(recursos, "raices", lambda: [raiz, REPO])
    return plugin


@pytest.fixture
def proyecto(tmp_path, kit):
    carpeta = tmp_path / "mi proyecto ñandú"
    carpeta.mkdir()
    return carpeta


def _arbol(carpeta: Path) -> dict[str, bytes]:
    return {
        r.relative_to(carpeta).as_posix(): r.read_bytes()
        for r in sorted(carpeta.rglob("*"))
        if r.is_file()
    }


def _acciones(resultado: instalador.Resultado) -> dict[str, str]:
    return {c.ruta: c.accion for c in resultado.cambios}


# --- skills y subagentes ----------------------------------------------------------------------


def test_cada_programa_encuentra_lo_suyo(proyecto):
    r = instalador.instalar(proyecto)
    assert set(_arbol(proyecto)) == {
        ".claude/skills/ml-uno/SKILL.md",
        ".claude/skills/ml-uno/references/detalle.md",
        ".claude/skills/ml-uno/assets/figura.png",
        ".claude/skills/ml-dos/SKILL.md",
        ".claude/agents/ml-revisor.md",
        ".agents/skills/ml-uno/SKILL.md",
        ".agents/skills/ml-uno/references/detalle.md",
        ".agents/skills/ml-uno/assets/figura.png",
        ".agents/skills/ml-dos/SKILL.md",
        ".codex/agents/ml-revisor.toml",
        ".github/agents/ml-revisor.agent.md",
        "AGENTS.md",
        "CLAUDE.md",
        ".mlsas-instalacion.json",
    }
    assert set(_acciones(r).values()) == {"crear"}
    assert r.instalado == {"para": ["claude", "codex", "copilot"], "gancho": [], "mcp": []}
    assert (proyecto / "CLAUDE.md").read_text("utf-8") == "@AGENTS.md\n"
    assert "ml-punta-a-punta" in (proyecto / "AGENTS.md").read_text("utf-8")


@pytest.mark.parametrize(
    ("para", "carpetas"),
    [
        ("claude", {".claude"}),
        ("codex", {".agents", ".codex"}),
        ("copilot", {".agents", ".github"}),
    ],
)
def test_un_solo_programa(proyecto, para, carpetas):
    instalador.instalar(proyecto, [para])
    assert {r.name for r in proyecto.iterdir() if r.is_dir()} == carpetas
    assert (proyecto / "CLAUDE.md").exists() == (para == "claude")


def test_repetir_no_toca_nada(proyecto):
    instalador.instalar(proyecto, gancho=True, mcp=True)
    antes = {r: r.stat().st_mtime_ns for r in proyecto.rglob("*") if r.is_file()}
    r = instalador.instalar(proyecto)
    assert set(_acciones(r).values()) == {"igual"}
    assert {r: r.stat().st_mtime_ns for r in proyecto.rglob("*") if r.is_file()} == antes
    assert "Todo estaba al día" in instalador.como_texto(r)


def test_se_puede_sumar_un_programa_despues(proyecto):
    instalador.instalar(proyecto, ["claude"], gancho=True)
    r = instalador.instalar(proyecto, ["codex"])
    assert r.instalado == {"para": ["claude", "codex"], "gancho": ["claude"], "mcp": []}
    assert not (proyecto / ".codex/hooks.json").exists()


def test_simular_no_escribe(proyecto):
    r = instalador.instalar(proyecto, gancho=True, mcp=True, simular=True)
    assert _arbol(proyecto) == {}
    assert _acciones(r)[".claude/skills/ml-uno/SKILL.md"] == "crear"
    assert instalador.como_texto(r).startswith("SIMULACIÓN")


def test_actualiza_lo_que_nadie_toco(proyecto, kit):
    instalador.instalar(proyecto)
    _escribir(kit / "skills" / SKILL, "versión nueva\n")
    (kit / "skills/ml-uno/references/detalle.md").unlink()
    r = instalador.instalar(proyecto)
    acciones = _acciones(r)
    for carpeta in (".claude/skills", ".agents/skills"):
        assert acciones[f"{carpeta}/{SKILL}"] == "actualizar"
        assert acciones[f"{carpeta}/ml-uno/references/detalle.md"] == "borrar"
        assert (proyecto / carpeta / SKILL).read_text("utf-8") == "versión nueva\n"
        assert not (proyecto / carpeta / "ml-uno/references").exists()
    assert not r.pendientes


def test_respeta_lo_que_cambio_la_persona(proyecto, kit):
    instalador.instalar(proyecto)
    mia = _escribir(proyecto / ".claude/skills" / SKILL, "con mis reglas\n")

    r = instalador.instalar(proyecto)
    assert _acciones(r)[f".claude/skills/{SKILL}"] == "tuyo"
    assert not r.pendientes  # el kit no trae nada nuevo: no hay nada que decidir

    _escribir(kit / "skills" / SKILL, "versión nueva\n")
    for _ in range(2):  # avisa hasta que alguien lo resuelva
        r = instalador.instalar(proyecto)
        assert [c.ruta for c in r.pendientes] == [f".claude/skills/{SKILL}"]
        assert mia.read_text("utf-8") == "con mis reglas\n"
    assert (proyecto / ".agents/skills" / SKILL).read_text("utf-8") == "versión nueva\n"

    r = instalador.instalar(proyecto, forzar=True)
    assert not r.pendientes
    assert mia.read_text("utf-8") == "versión nueva\n"
    (copia,) = proyecto.glob(f".mlsas/respaldo/*/.claude/skills/{SKILL}")
    assert copia.read_text("utf-8") == "con mis reglas\n"
    assert (proyecto / ".mlsas/.gitignore").read_text("utf-8") == "*\n"


def test_no_pisa_una_skill_ajena_con_el_mismo_nombre(proyecto):
    ajena = _escribir(proyecto / ".claude/skills" / SKILL, "otra cosa\n")
    r = instalador.instalar(proyecto)
    assert [c.ruta for c in r.pendientes] == [f".claude/skills/{SKILL}"]
    instalador.quitar(proyecto)
    assert ajena.read_text("utf-8") == "otra cosa\n"


def test_no_cuenta_el_fin_de_linea_que_cambia_git(proyecto):
    instalador.instalar(proyecto, gancho=True, mcp=True)
    for ruta in proyecto.rglob("*"):
        if ruta.is_file() and ruta.suffix in (".md", ".toml", ".json"):
            ruta.write_bytes(ruta.read_bytes().replace(b"\n", b"\r\n"))
    r = instalador.instalar(proyecto)
    assert set(_acciones(r).values()) == {"igual"}


def test_un_kit_bajado_con_fin_de_linea_de_windows_instala_lo_mismo(proyecto, kit):
    ruta = kit / "skills" / SKILL
    ruta.write_bytes(ruta.read_bytes().replace(b"\n", b"\r\n"))
    instalador.instalar(proyecto)
    assert b"\r" not in (proyecto / ".agents/skills" / SKILL).read_bytes()
    figura = "ml-uno/assets/figura.png"
    assert (proyecto / ".agents/skills" / figura).read_bytes() == (
        kit / "skills" / figura
    ).read_bytes()


# --- AGENTS.md y CLAUDE.md --------------------------------------------------------------------


@pytest.mark.parametrize(
    "texto",
    [
        b"# Mi proyecto\n\nReglas de antes.\n",
        "# Año\r\n\r\nReglas de antes.\r\n".encode(),
        "\ufeff# Con BOM\r\n".encode(),
    ],
    ids=["linux", "windows", "bom"],
)
def test_agents_md_conserva_lo_que_habia(proyecto, texto):
    ruta = _escribir(proyecto / "AGENTS.md", texto)
    instalador.instalar(proyecto)
    nuevo = ruta.read_bytes()
    assert nuevo.startswith(texto)
    assert (b"\r\n" in texto) == (b"\r\n" in nuevo)
    assert nuevo.count(b"\n") == nuevo.count(b"\r\n") or b"\r\n" not in nuevo
    instalador.quitar(proyecto)
    assert ruta.read_bytes() == texto


def test_agents_md_cambia_solo_su_bloque(proyecto, monkeypatch, tmp_path):
    instalador.instalar(proyecto, ["codex"])
    ruta = proyecto / "AGENTS.md"
    ruta.write_text(f"Antes.\n\n{ruta.read_text('utf-8')}\nDespués.\n", encoding="utf-8")
    otras = tmp_path / "otras/plantillas/arneses"
    shutil.copytree(REPO / "plantillas/arneses", otras)
    _escribir(otras / "AGENTS.bloque.md", "Bloque nuevo.\n")
    raices = [tmp_path / "otras", *recursos.raices()]
    monkeypatch.setattr(recursos, "raices", lambda: raices)

    r = instalador.instalar(proyecto)
    texto = ruta.read_text("utf-8")
    assert _acciones(r)["AGENTS.md"] == "actualizar"
    assert texto.startswith("Antes.\n\n<!-- mlsas:inicio") and texto.endswith("\nDespués.\n")
    assert "Bloque nuevo." in texto and "ml-punta-a-punta" not in texto

    ruta.write_text(texto.replace("Bloque nuevo.", "Lo cambié yo."), encoding="utf-8")
    assert _acciones(instalador.instalar(proyecto))["AGENTS.md"] == "tuyo"
    _escribir(otras / "AGENTS.bloque.md", "Bloque más nuevo.\n")
    assert [c.accion for c in instalador.instalar(proyecto).pendientes] == ["distinto"]
    assert "Lo cambié yo." in ruta.read_text("utf-8")


@pytest.mark.parametrize(
    "texto",
    [
        b"<!-- mlsas:inicio -->\nsin final\n",
        b"<!-- mlsas:fin -->\n<!-- mlsas:inicio -->\n",
        b"<!-- mlsas:inicio -->\na\n<!-- mlsas:fin -->\n<!-- mlsas:inicio -->\n",
        "Año en otra codificación\n".encode("cp1252"),
    ],
)
def test_agents_md_que_no_se_puede_cambiar(proyecto, texto):
    ruta = _escribir(proyecto / "AGENTS.md", texto)
    r = instalador.instalar(proyecto)
    assert [(c.ruta, c.accion) for c in r.pendientes] == [("AGENTS.md", "a_mano")]
    assert ruta.read_bytes() == texto


def test_claude_md_ajeno_no_se_toca(proyecto):
    ruta = _escribir(proyecto / "CLAUDE.md", "Mis reglas.\n")
    r = instalador.instalar(proyecto)
    assert [(c.ruta, c.accion) for c in r.pendientes] == [("CLAUDE.md", "a_mano")]
    ruta.write_text("Mis reglas.\n@AGENTS.md\n", encoding="utf-8")
    assert not instalador.instalar(proyecto, forzar=True).pendientes
    instalador.quitar(proyecto)
    assert ruta.read_text("utf-8") == "Mis reglas.\n@AGENTS.md\n"


# --- gancho y servidor MCP --------------------------------------------------------------------


def test_gancho_y_mcp_en_su_formato(proyecto):
    instalador.instalar(proyecto, gancho=True, mcp=True)

    def leer(ruta: str) -> dict:
        return json.loads((proyecto / ruta).read_text("utf-8"))

    (grupo,) = leer(".claude/settings.json")["hooks"]["PreToolUse"]
    assert (grupo["hooks"][0]["command"], grupo["hooks"][0]["args"]) == ("mlsas", ["gancho"])
    (grupo,) = leer(".codex/hooks.json")["hooks"]["PreToolUse"]
    assert grupo["hooks"][0]["command"] == "mlsas gancho"
    (gancho,) = leer(".github/hooks/mlsas.json")["hooks"]["preToolUse"]
    assert "mlsas gancho" in gancho["bash"] and "mlsas gancho" in gancho["powershell"]

    assert leer(".mcp.json")["mcpServers"]["mlsas"]["args"] == ["mcp"]
    assert not (proyecto / ".vscode").exists()  # VS Code también lee .mcp.json
    codex = tomllib.loads((proyecto / ".codex/config.toml").read_text("utf-8"))
    assert codex["mcp_servers"]["mlsas"]["args"] == ["mcp"]
    assert {"SAS_CLAVE", "JAVA_HOME"} <= set(codex["mcp_servers"]["mlsas"]["env_vars"])
    assert codex["mcp_optional_startup_grace_ms"] == 8000  # general, no de una sección


PERMISOS = {"permissions": {"allow": ["Bash(git status)"]}, "nota": "año"}
OTRO_GANCHO = {"matcher": "Write", "hooks": [{"type": "command", "command": "./revisar.sh"}]}
OTRO_SERVIDOR = {"otro": {"type": "http", "url": "https://ejemplo.com/mcp"}}
CON_COSAS = {
    ".claude/settings.json": {
        **PERMISOS,
        "hooks": {"PreToolUse": [OTRO_GANCHO], "Stop": [{"hooks": []}]},
    },
    ".codex/hooks.json": {"hooks": {"PreToolUse": [OTRO_GANCHO]}},
    ".mcp.json": {"mcpServers": OTRO_SERVIDOR},
}


@pytest.mark.parametrize("sangria", [2, 4, "\t"])
def test_fusiona_sin_borrar_lo_que_hay(proyecto, sangria):
    for ruta, datos in CON_COSAS.items():
        texto = json.dumps(datos, ensure_ascii=False, indent=sangria) + "\n"
        _escribir(proyecto / ruta, texto)
    toml = 'model = "x"  # mi comentario\n\n[mcp_servers.otro]\ncommand = "otro"\n'
    _escribir(proyecto / ".codex/config.toml", toml)
    antes = _arbol(proyecto)

    for _ in range(2):
        r = instalador.instalar(proyecto, gancho=True, mcp=True)
        assert not r.pendientes
    ajustes = json.loads((proyecto / ".claude/settings.json").read_text("utf-8"))
    assert ajustes["permissions"] == PERMISOS["permissions"]
    assert [g["hooks"][0]["command"] for g in ajustes["hooks"]["PreToolUse"]] == [
        "./revisar.sh",
        "mlsas",
    ]
    assert ajustes["hooks"]["Stop"] == [{"hooks": []}]
    servidores = json.loads((proyecto / ".mcp.json").read_text("utf-8"))["mcpServers"]
    assert set(servidores) == {"otro", "mlsas"}
    texto = (proyecto / ".codex/config.toml").read_text("utf-8")
    assert texto.startswith(toml)
    assert set(tomllib.loads(texto)["mcp_servers"]) == {"otro", "mlsas"}
    assert "startup_grace" not in texto  # al final caería dentro de la última sección

    instalador.quitar(proyecto)
    assert _arbol(proyecto) == antes


def test_quita_solo_su_gancho_aunque_comparta_grupo(proyecto):
    instalador.instalar(proyecto, ["claude"], gancho=True)
    ruta = proyecto / ".claude/settings.json"
    datos = json.loads(ruta.read_text("utf-8"))
    datos["hooks"]["PreToolUse"][0]["hooks"].append(OTRO_GANCHO["hooks"][0])
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    assert _acciones(instalador.instalar(proyecto))[".claude/settings.json"] == "igual"
    r = instalador.quitar(proyecto, gancho=True)
    assert r.instalado == {"para": ["claude"], "gancho": [], "mcp": []}
    (grupo,) = json.loads(ruta.read_text("utf-8"))["hooks"]["PreToolUse"]
    assert grupo["hooks"] == OTRO_GANCHO["hooks"]
    assert (proyecto / ".claude/skills" / SKILL).exists()


@pytest.mark.parametrize(
    ("ruta", "texto", "pista"),
    [
        (".claude/settings.json", '{\n  // comentario\n  "a": 1\n}\n', "PreToolUse"),
        (".claude/settings.json", '{"hooks": []}', "PreToolUse"),
        (".mcp.json", '{"mcpServers": {}, }', "mcpServers"),
        (".mcp.json", "[]", "mcpServers"),
        (".codex/config.toml", "esto no es toml\n", "TOML"),
        (".codex/config.toml", "mcp_servers = {}\n", "agrégalo tú"),
        (".codex/config.toml", '[mcp_servers."mlsas"]\ncommand = "x"\n', "ya tiene"),
    ],
)
def test_archivo_que_no_se_puede_fusionar(proyecto, ruta, texto, pista):
    archivo = _escribir(proyecto / ruta, texto)
    r = instalador.instalar(proyecto, gancho=True, mcp=True, forzar=True)
    ((pendiente),) = r.pendientes
    assert (pendiente.ruta, pendiente.accion) == (ruta, "a_mano")
    assert pista in pendiente.motivo
    assert archivo.read_text("utf-8") == texto


def test_servidor_mlsas_puesto_a_mano(proyecto):
    a_mano = {"mcpServers": {"mlsas": {"command": "uv", "args": ["run", "mlsas", "mcp"]}}}
    ruta = _escribir(proyecto / ".mcp.json", json.dumps(a_mano))
    r = instalador.instalar(proyecto, ["claude"], mcp=True)
    assert [(c.ruta, c.accion) for c in r.pendientes] == [(".mcp.json", "distinto")]
    assert json.loads(ruta.read_text("utf-8")) == a_mano
    instalador.instalar(proyecto, mcp=True, forzar=True)
    assert json.loads(ruta.read_text("utf-8"))["mcpServers"]["mlsas"]["command"] == "mlsas"
    (copia,) = proyecto.glob(".mlsas/respaldo/*/.mcp.json")
    assert json.loads(copia.read_text("utf-8")) == a_mano


# --- quitar -----------------------------------------------------------------------------------


@pytest.mark.parametrize("gancho_y_mcp", [False, True])
def test_quitar_deja_la_carpeta_como_estaba(proyecto, gancho_y_mcp):
    _escribir(proyecto / "proyecto.yaml", "nombre: x\n")
    _escribir(proyecto / ".github/workflows/correr.yml", "on: push\n")
    antes = _arbol(proyecto)
    instalador.instalar(proyecto, gancho=gancho_y_mcp, mcp=gancho_y_mcp)
    r = instalador.quitar(proyecto)
    assert _arbol(proyecto) == antes
    assert {x.name for x in proyecto.iterdir()} == {"proyecto.yaml", ".github"}
    assert "no queda nada" in instalador.como_texto(r)


def test_quitar_un_programa_deja_a_los_demas(proyecto):
    instalador.instalar(proyecto, gancho=True, mcp=True)
    r = instalador.quitar(proyecto, ["codex"])
    assert r.instalado["para"] == r.instalado["gancho"] == ["claude", "copilot"]
    assert not (proyecto / ".codex").exists()
    assert (proyecto / ".agents/skills" / SKILL).exists()  # también las lee Copilot
    assert (proyecto / "AGENTS.md").exists()


def test_quitar_respeta_lo_cambiado(proyecto):
    instalador.instalar(proyecto)
    mia = _escribir(proyecto / ".claude/skills" / SKILL, "con mis reglas\n")
    r = instalador.quitar(proyecto)
    assert _acciones(r)[f".claude/skills/{SKILL}"] == "tuyo"
    assert mia.exists() and not (proyecto / ".claude/skills/ml-dos").exists()


def test_quitar_sin_nada_instalado(proyecto):
    with pytest.raises(ErrorConfiguracion, match="no hay nada"):
        instalador.quitar(proyecto)


@pytest.mark.skipif(os.name == "nt", reason="crear enlaces pide permisos en Windows")
def test_carpeta_de_skills_enlazada(proyecto):
    instalador.instalar(proyecto, ["codex"])
    (proyecto / ".claude").mkdir()
    (proyecto / ".claude/skills").symlink_to("../.agents/skills", target_is_directory=True)
    instalador.instalar(proyecto, ["claude"])
    instalador.quitar(proyecto, ["claude"])
    assert (proyecto / ".agents/skills" / SKILL).exists()


# --- carpeta personal -------------------------------------------------------------------------


def test_para_toda_la_cuenta(kit, casa, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex aparte"))
    r = instalador.instalar(casa, usuario=True)
    assert set(_arbol(casa)) == {
        ".mlsas-instalacion.json",
        ".claude/agents/ml-revisor.md",
        ".copilot/agents/ml-revisor.agent.md",
        *(
            f"{carpeta}/skills/{archivo}"
            for carpeta in (".claude", ".agents")
            for archivo in (
                SKILL,
                "ml-uno/references/detalle.md",
                "ml-uno/assets/figura.png",
                "ml-dos/SKILL.md",
            )
        ),
    }
    assert set(_arbol(tmp_path / "codex aparte")) == {"agents/ml-revisor.toml"}
    assert "codex aparte/agents" in instalador.como_texto(r)
    instalador.quitar(casa, usuario=True)
    assert _arbol(casa) == {} and (tmp_path / "codex aparte").is_dir()


def test_avisa_si_ya_estan_en_la_cuenta(proyecto, casa):
    instalador.instalar(casa, usuario=True)
    assert any("carpeta personal" in a for a in instalador.instalar(proyecto).avisos)


def test_carpetas_equivocadas(kit, casa, tmp_path):
    with pytest.raises(ErrorConfiguracion, match="carpeta personal"):
        instalador.instalar(casa)
    with pytest.raises(ErrorConfiguracion, match="propio kit"):
        instalador.instalar(tmp_path / "kit")
    with pytest.raises(ErrorConfiguracion, match="No existe"):
        instalador.instalar(tmp_path / "no-esta")
    with pytest.raises(ErrorConfiguracion, match="en cada proyecto"):
        instalador.instalar(casa, usuario=True, gancho=True)


# --- avisos y registro ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("programa", "ruta", "texto"),
    [
        ("claude", ".claude/settings.json", '{"enabledPlugins": {"kit-ml-sas@kit-ml-sas": true}}'),
        ("codex", ".codex/config.toml", '[plugins."kit-ml-sas@x"]\r\nenabled = true\r\n'),
        ("copilot", ".copilot/settings.json", '{"enabledPlugins":{"kit-ml-sas@x":true}}'),
    ],
)
def test_avisa_si_ya_esta_como_plugin(proyecto, casa, programa, ruta, texto):
    assert instalador.con_plugin(proyecto) == []
    _escribir(casa / ruta, texto)
    assert instalador.con_plugin(proyecto) == [programa]
    avisos = instalador.instalar(proyecto, ["todos"]).avisos
    assert any("dos veces" in a and f"{programa} plugin" in a for a in avisos)


def test_avisa_si_el_agente_no_va_a_encontrar_el_comando(proyecto, monkeypatch):
    monkeypatch.setattr(instalador.shutil, "which", lambda _: None)
    assert not instalador.instalar(proyecto).avisos  # sólo importa para el gancho y el servidor
    assert any(
        "no encuentra el comando" in a for a in instalador.instalar(proyecto, mcp=True).avisos
    )


def test_avisa_que_el_agente_necesita_el_entorno_activado(proyecto, monkeypatch, tmp_path):
    monkeypatch.setattr(instalador.sys, "prefix", str(tmp_path / ".venv"))
    monkeypatch.setattr(instalador.sys, "executable", str(tmp_path / ".venv/bin/python"))
    for carpeta, avisa in ((".venv/bin", True), ("de-uv/bin", False)):
        comando = str(tmp_path / carpeta / "mlsas")
        monkeypatch.setattr(instalador.shutil, "which", lambda _, c=comando: c)
        avisos = instalador.instalar(proyecto, gancho=True).avisos
        assert any("entorno activado" in a for a in avisos) == avisa


def test_avisa_si_codex_va_a_cortar_agents_md(proyecto):
    _escribir(proyecto / "AGENTS.md", "x" * 33_000)
    assert any("32 KB" in a for a in instalador.instalar(proyecto).avisos)


def test_registro_danado(proyecto):
    for texto in ("{", "[]", '{"para": 3}'):
        _escribir(proyecto / instalador.REGISTRO, texto)
        with pytest.raises(ErrorMLSAS, match="dañado"):
            instalador.instalar(proyecto)


def test_el_registro_no_puede_senalar_archivos_de_otra_carpeta(proyecto, tmp_path):
    ajeno = _escribir(tmp_path / "importante.txt", "no me borres\n")
    instalador.instalar(proyecto)
    ruta = proyecto / instalador.REGISTRO
    registro = json.loads(ruta.read_text("utf-8"))
    huella = instalador._huella(ajeno.read_bytes())
    registro["archivos"] |= {"../importante.txt": huella, ajeno.as_posix(): huella}
    ruta.write_text(json.dumps(registro), encoding="utf-8")
    instalador.quitar(proyecto, forzar=True)
    assert ajeno.exists()


def test_si_no_puede_escribir_lo_dice_y_no_deja_restos(proyecto, monkeypatch):
    def ocupado(origen, destino):
        raise PermissionError(13, "Acceso denegado")

    monkeypatch.setattr(instalador.os, "replace", ocupado)
    with pytest.raises(ErrorMLSAS, match="Acceso denegado"):
        instalador.instalar(proyecto)
    assert _arbol(proyecto) == {}
    monkeypatch.undo()


# --- comando ----------------------------------------------------------------------------------


def test_comando(proyecto, kit, capsys, monkeypatch):
    _escribir(proyecto / "proyecto.yaml", "nombre: x\n")
    (proyecto / "sas").mkdir()
    monkeypatch.chdir(proyecto / "sas")  # desde adentro sube hasta la carpeta del proyecto
    assert principal(["instalar", "--para", "claude", "codex", "--gancho"]) == 0
    assert "Claude Code, Codex. Gancho: Claude Code, Codex." in capsys.readouterr().out
    assert (proyecto / ".claude/skills" / SKILL).exists()

    _escribir(proyecto / ".claude/skills" / SKILL, "mía\n")
    _escribir(kit / "skills" / SKILL, "nueva\n")
    assert principal(["instalar", "--json"]) == 3
    cambios = json.loads(capsys.readouterr().out)["cambios"]
    assert {c["accion"] for c in cambios} >= {"distinto", "actualizar", "igual"}

    assert principal(["instalar", "--quitar", "--forzar"]) == 0
    assert not (proyecto / ".claude").exists()
    assert principal(["instalar", "--quitar"]) == 2
    assert "Qué hacer" in capsys.readouterr().err


def test_comando_rechaza_opciones_que_chocan(proyecto, capsys):
    for argumentos in (["--en", str(proyecto), "--usuario"], ["--para", "emacs"]):
        with pytest.raises(SystemExit) as salida:
            principal(["instalar", *argumentos])
        assert salida.value.code == 2
