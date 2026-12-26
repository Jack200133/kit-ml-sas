"""Nadie cambia el modelo en producción sin una persona, y nada se pierde si algo falla.

Los repositorios y el servidor (``git init --bare``) son de verdad, en carpetas temporales.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import comparar_con

from mlsas import campeon, config, estado, modelo, promocion
from mlsas.errores import EnMarcha, ErrorAprobacion, ErrorMLSAS, ErrorModelo

IGNORADOS = ".mlsas/\ndatos/\nreportes/\nmodelos/candidatos/\nmodelos/anteriores/\n"


@pytest.fixture(autouse=True)
def _git_limpio(monkeypatch, tmp_path):
    """Sin la configuración de quien corre las pruebas ni el entorno de GitHub Actions."""
    configuracion = tmp_path / "gitconfig"
    configuracion.write_text(
        "[user]\n\tname = Ana\n\temail = ana@example.com\n[init]\n\tdefaultBranch = main\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(configuracion))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in ("GITHUB_REF_NAME", "GITHUB_HEAD_REF", "MLSAS_TRABAJO"):
        monkeypatch.delenv(variable, raising=False)
    return configuracion


def git(carpeta: Path, *orden: str) -> str:
    r = subprocess.run(
        ["git", *orden], cwd=carpeta, capture_output=True, text=True, encoding="utf-8"
    )
    assert r.returncode == 0, r.stderr + r.stdout
    return r.stdout.strip()


def confirmar(carpeta: Path, mensaje: str = "avance") -> None:
    git(carpeta, "add", "-A")
    git(carpeta, "commit", "-q", "-m", mensaje)


@pytest.fixture
def sin_git(crear_proyecto, guardar_candidato):
    """Proyecto con v1 en producción y v2 comparado y listo."""
    p = crear_proyecto("regresion", "mi proyecto añejo")
    guardar_candidato(p, "v1")
    promocion.promover(p, "v1", "Ana Prueba", "el primero")
    guardar_candidato(p, "v2", mejor_que="v1")
    return p


@pytest.fixture
def con_git(sin_git):
    (sin_git.raiz / ".gitignore").write_text(IGNORADOS, encoding="utf-8")
    git(sin_git.raiz, "init", "-q")
    confirmar(sin_git.raiz, "inicio")
    return sin_git


def foto(carpeta: Path) -> dict[str, bytes]:
    """Contenido de todo lo que no es estado interno, para comprobar que nada se tocó."""
    return {
        x.relative_to(carpeta).as_posix(): x.read_bytes()
        for x in carpeta.rglob("*")
        if x.is_file() and not {".git", ".mlsas"} & set(x.relative_to(carpeta).parts)
    }


# --- directo --------------------------------------------------------------------------------


@pytest.mark.parametrize("nombre", ["", "  ", "x"])
def test_promover_exige_el_nombre_de_una_persona(sin_git, nombre):
    with pytest.raises(ErrorAprobacion, match="quien aprueba"):
        promocion.promover(sin_git, "v2", nombre)
    assert campeon.leer(sin_git)["version"] == "v1"


def test_promover_exige_la_evidencia(crear_proyecto, guardar_candidato):
    p = crear_proyecto("regresion")
    guardar_candidato(p, "malo", veredicto="no_apto")
    for motivo in ("", "   "):
        with pytest.raises(ErrorAprobacion, match="no cumple lo acordado"):
            promocion.promover(p, "malo", "Ana Prueba", motivo)
    promocion.promover(p, "malo", "Ana Prueba", "es mejor que nada")

    guardar_candidato(p, "v2")
    with pytest.raises(ErrorAprobacion, match="Falta comparar v2"):
        promocion.promover(p, "v2", "Ana Prueba", "con motivo tampoco")
    comparar_con(p, "v2", "otro")
    with pytest.raises(ErrorAprobacion, match="Falta comparar v2"):
        promocion.promover(p, "v2", "Ana Prueba")
    comparar_con(p, "v2", "malo", veredicto="mantener")
    with pytest.raises(ErrorAprobacion, match="recomienda mantener"):
        promocion.promover(p, "v2", "Ana Prueba")
    promocion.promover(p, "v2", "Ana Prueba", "decisión del comité")
    with pytest.raises(ErrorModelo, match="ya está en producción"):
        promocion.promover(p, "v2", "Ana Prueba")


def test_un_candidato_de_practica_no_llega_a_produccion(sin_git, monkeypatch):
    p = sin_git
    ruta = p.ruta("modelos", "candidatos", "v2", "ficha.json")
    ficha = json.loads(ruta.read_text("utf-8")) | {"datos_simulados": True}
    ruta.write_text(json.dumps(ficha), encoding="utf-8")
    monkeypatch.setenv("SAS_METODO", "com")
    with pytest.raises(ErrorAprobacion, match="datos inventados"):
        promocion.promover(p, "v2", "Ana Prueba", "con motivo tampoco")
    assert campeon.leer(p)["version"] == "v1"
    monkeypatch.setenv("SAS_METODO", "simulado")  # el demo sí tiene que poder terminarse
    promocion.promover(p, "v2", "Ana Prueba")
    assert campeon.leer(p)["datos_simulados"]
    cuerpo = promocion._cuerpo(p, "v2", "")
    assert "**Es una práctica.**" in cuerpo and "en producción" not in cuerpo


def test_uno_de_practica_no_le_hace_sombra_al_real(sin_git, monkeypatch):
    """Con SAS de verdad, comparar contra el de práctica recomendaba quedarse con el de práctica."""
    p = sin_git
    campeon.escribir(p, campeon.leer(p) | {"datos_simulados": True})
    shutil.rmtree(p.ruta("reportes/comparacion"))
    guardado = p.ruta("modelos", "campeon", "ficha.json")
    ficha = json.loads(guardado.read_text("utf-8")) | {"datos_simulados": True}
    guardado.write_text(json.dumps(ficha), encoding="utf-8")
    assert "--motivo" not in promocion.como_aprobar(p, "v2")
    promocion.promover(p, "v2", "Ana Prueba")
    assert campeon.leer(p)["version"] == "v2"
    with pytest.raises(ErrorAprobacion, match="v1 se entrenó con datos inventados"):
        promocion.regresar(p, "Ana Prueba", "falló")
    assert campeon.leer(p)["version"] == "v2"
    monkeypatch.setenv("SAS_METODO", "simulado")
    assert promocion.regresar(p, "Ana Prueba", "sigo practicando")["version"] == "v1"


def test_el_comando_de_aprobar_funciona_copiado_tal_cual(crear_proyecto, guardar_candidato):
    p = crear_proyecto("regresion")
    guardar_candidato(p, "malo", veredicto="no_apto")
    assert promocion.como_aprobar(p, "malo").endswith('"Su Nombre" --motivo "..."')
    guardar_candidato(p, "v1")
    assert promocion.como_aprobar(p, "v1").endswith('"Su Nombre"')
    promocion.promover(p, "v1", "Ana Prueba")
    guardar_candidato(p, "v2", mejor_que="v1")
    assert promocion.como_aprobar(p, "v2").endswith('"Su Nombre"')
    comparar_con(p, "v2", "v1", veredicto="mantener")
    assert promocion.como_aprobar(p, "v2").endswith('--motivo "..."')


@pytest.mark.parametrize(
    ("acordado", "dice"),
    [
        ({"aceptable": 4.0}, r"4.80 no alcanza el valor aceptable \(4.00\).*era 12.00"),
        ({"principal": "rmse"}, "se midió con MAE y hoy proyecto.yaml pide RMSE"),
        ({"aceptable": None}, "no dice desde qué valor"),
    ],
)
def test_manda_lo_acordado_hoy_y_no_lo_de_cuando_se_entreno(
    crear_proyecto, guardar_candidato, capsys, acordado, dice
):
    from mlsas import cli

    p = crear_proyecto("regresion")
    guardar_candidato(p, "v1")
    reporte = p.carpeta_reporte("entrenamiento", "v1")
    reporte.mkdir(parents=True)
    guardado = {"metrica": {"principal": "mae", "aceptable": 12}}
    (reporte / "resultados.json").write_text(json.dumps(guardado), encoding="utf-8")
    ruta = p.raiz / "proyecto.yaml"
    contenido = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    contenido["metrica"] |= acordado
    ruta.write_text(yaml.safe_dump(contenido, allow_unicode=True), encoding="utf-8")
    p = config.cargar(p.raiz)
    with pytest.raises(ErrorAprobacion, match=dice):
        promocion.promover(p, "v1", "Ana Prueba")
    assert promocion.como_aprobar(p, "v1").endswith('--motivo "..."')
    assert "hoy no cumple lo acordado" in promocion._cuerpo(p, "v1", "")
    assert cli.principal(["modelos", "--proyecto", str(p.raiz)]) == 0
    assert "era apto; hoy no cumple" in capsys.readouterr().out
    assert cli.principal(["modelos", "--json", "--proyecto", str(p.raiz)]) == 0
    assert json.loads(capsys.readouterr().out)["candidatos"][0]["cumple_hoy"] is False
    promocion.promover(p, "v1", "Ana Prueba", "de todos modos sirve")
    assert campeon.leer(p)["veredicto"] == "no_apto"


def test_aflojar_lo_acordado_no_vuelve_apto_a_un_candidato(crear_proyecto, guardar_candidato):
    p = crear_proyecto("regresion")
    guardar_candidato(p, "v1", veredicto="no_apto")
    reporte = p.carpeta_reporte("entrenamiento", "v1")
    reporte.mkdir(parents=True)
    guardado = {"metrica": {"aceptable": 4}, "motivos": ["mae 4.80 no alcanza."]}
    (reporte / "resultados.json").write_text(json.dumps(guardado), encoding="utf-8")
    with pytest.raises(ErrorAprobacion, match="era 4.00; hoy es 12.00; .*no lo vuelve apto"):
        promocion.promover(p, "v1", "Ana Prueba")


def test_dice_si_lo_entregado_es_del_modelo_que_se_quito(sin_git, capsys):
    from mlsas import cli

    p = sin_git
    for corte, version in (("2025-01", "v2"), ("2025-02", "v1")):
        carpeta = p.ruta("datos", "salida", corte)
        carpeta.mkdir(parents=True)
        ficha = {"caso": p.nombre, "corte": corte, "modelo": version, "datos_simulados": False}
        (carpeta / "manifiesto.json").write_text(json.dumps(ficha), encoding="utf-8")
    orden = ["promover", "--aprobado-por", "Ana Prueba", "--proyecto", str(p.raiz)]
    assert cli.principal([*orden, "v2"]) == 0
    dicho = capsys.readouterr().out
    assert "corte 2025-02 siguen siendo del modelo v1" in dicho
    assert dicho.strip().endswith("mlsas correr --corte 2025-02 --forzar")
    assert cli.principal([*orden, "--regresar", "--motivo", "falló", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["siguiente"] is None  # lo entregado ya es de v1


def test_ida_y_vuelta_varias_veces(sin_git):
    p = sin_git
    huellas = {
        v: modelo.sha256(p.ruta("modelos", "candidatos", v, modelo.ARCHIVO)) for v in ("v1", "v2")
    }
    promocion.promover(p, "v2", "Ana Prueba", "mejora | mucho\ny bien")
    for esperado in ("v1", "v2", "v1"):
        promocion.regresar(p, "Luis Prueba", "falló")
        ficha = campeon.cargar(p)[1]
        assert (ficha["version"], ficha["sha256"]) == (esperado, huellas[esperado])
        assert ficha["aprobacion"]["por"] == "Luis Prueba"
    filas = p.ruta("modelos", "historial.md").read_text(encoding="utf-8").splitlines()[4:]
    modelos = [f.split("|")[2].split()[0] for f in filas]
    reemplazados = [f.split("|")[3].strip() for f in filas]
    assert modelos == ["v1", "v2", "v1", "v2", "v1"]
    assert reemplazados == ["ninguno", "v1", "v2", "v1", "v2"]
    assert "mejora mucho y bien" in filas[1]


def test_regresar_exige_quien_y_por_que(sin_git):
    with pytest.raises(ErrorAprobacion):
        promocion.regresar(sin_git, "Ana Prueba", " ")
    with pytest.raises(ErrorModelo, match="es el primero"):
        promocion.regresar(sin_git, "Ana Prueba", "falló")


def test_el_reemplazado_se_guarda_aunque_sea_un_modelo_viejo(crear_proyecto, guardar_candidato):
    p = crear_proyecto("regresion")
    viejo = guardar_candidato(p, "a0")
    os.utime(viejo, (1e9, 1e9))
    for version in ("b1", "b2", "b3", "b4"):
        guardar_candidato(p, version)
    anterior = ""
    for version in ("b1", "b2", "b3", "b4", "a0", "b1"):
        if anterior:
            comparar_con(p, version, anterior)
        promocion.promover(p, version, "Ana Prueba")
        anterior = version
    guardados = {x.name for x in p.ruta("modelos", "anteriores").iterdir()}
    assert len(guardados) == 3 and "a0" in guardados
    assert promocion.regresar(p, "Ana Prueba", "falló")["version"] == "a0"


PASOS = ["_armar", "_guardar_anterior", "escribir", "cargar", "_anotar_historial"]


@pytest.mark.parametrize("paso", PASOS)
@pytest.mark.parametrize("error", [OSError("disco lleno"), KeyboardInterrupt()])
def test_si_la_instalacion_falla_sigue_el_modelo_anterior(sin_git, monkeypatch, paso, error):
    antes = foto(sin_git.ruta("modelos"))

    def falla(*_):
        raise error

    donde = campeon if hasattr(campeon, paso) else promocion
    with monkeypatch.context() as m:
        m.setattr(donde, paso, falla)
        with pytest.raises(type(error)):
            promocion.promover(sin_git, "v2", "Ana Prueba")
    despues = foto(sin_git.ruta("modelos"))
    assert {k: v for k, v in despues.items() if not k.startswith("anteriores/")} == antes
    assert campeon.cargar(sin_git)[1]["version"] == "v1"
    assert promocion.promover(sin_git, "v2", "Ana Prueba")["version"] == "v2"


@pytest.mark.parametrize("movimientos", [1, 2])
def test_un_corte_de_luz_a_la_mitad_se_arregla_repitiendo(sin_git, movimientos):
    """El proceso muere de golpe entre un cambio de nombre y el siguiente."""
    guion = f"""
import os, sys
from mlsas import config, promocion, salida
hechos = [0]
def insistir(accion):
    accion(); hechos[0] += 1
    if hechos[0] == {movimientos}: os._exit(9)
salida.insistir = insistir
promocion.promover(config.cargar(sys.argv[1]), "v2", "Ana Prueba")
"""
    r = subprocess.run([sys.executable, "-c", guion, str(sin_git.raiz)], env=_entorno())
    assert r.returncode == 9
    with pytest.raises(ErrorModelo):  # producción se detiene: no usa un modelo a medias
        campeon.cargar(sin_git)
    promocion.promover(sin_git, "v2", "Ana Prueba")
    assert campeon.cargar(sin_git)[1]["version"] == "v2"
    promocion.regresar(sin_git, "Ana Prueba", "falló")
    assert campeon.cargar(sin_git)[1]["version"] == "v1"


def _entorno() -> dict[str, str]:
    fuente = Path(promocion.__file__).parents[1]
    return {**os.environ, "PYTHONPATH": str(fuente)}


def test_no_se_cambia_el_modelo_mientras_hay_una_corrida(sin_git):
    from mlsas import candado

    with candado.tomar(sin_git.estado / "candado", "mlsas correr 2025-02"):
        with pytest.raises(EnMarcha, match="mlsas correr"):
            promocion.promover(sin_git, "v2", "Ana Prueba")
    assert campeon.leer(sin_git)["version"] == "v1"


def test_funciona_con_la_carpeta_de_trabajo_aparte(
    crear_proyecto, guardar_candidato, monkeypatch, tmp_path
):
    monkeypatch.setenv("MLSAS_TRABAJO", str(tmp_path / "otro disco"))
    p = crear_proyecto("regresion")
    guardar_candidato(p, "v1")
    promocion.promover(p, "v1", "Ana Prueba")
    guardar_candidato(p, "v2", mejor_que="v1")
    promocion.promover(p, "v2", "Ana Prueba")
    assert (p.raiz / "modelos/campeon" / modelo.ARCHIVO).is_file()
    assert (tmp_path / "otro disco/modelos/anteriores/v1").is_dir()
    assert promocion.regresar(p, "Ana Prueba", "falló")["version"] == "v1"


# --- pull request ---------------------------------------------------------------------------


def test_proponer_no_toca_nada_de_la_persona(con_git):
    """Con trabajo a medias, preparado y sin preparar."""
    p = con_git
    (p.raiz / "notas.txt").write_text("sin guardar", encoding="utf-8")
    (p.raiz / "listo.txt").write_text("preparado", encoding="utf-8")
    git(p.raiz, "add", "listo.txt")
    with (p.raiz / "proyecto.yaml").open("a", encoding="utf-8") as archivo:
        archivo.write("# a medias\n")
    antes, sin_guardar = foto(p.raiz), git(p.raiz, "status", "--porcelain")
    r = promocion.proponer(p, "v2", "baja el error")
    assert foto(p.raiz) == antes and git(p.raiz, "status", "--porcelain") == sin_guardar
    assert git(p.raiz, "branch", "--show-current") == r["base"] == "main"
    assert len(git(p.raiz, "worktree", "list").splitlines()) == 1
    cambiados = git(p.raiz, "diff", "--name-only", "main", "modelo/v2").splitlines()
    assert cambiados and all(x.startswith("modelos/") for x in cambiados)
    assert (r["anterior"], r["subida"], r["pull_request"]) == ("v1", False, None)
    descripcion = r["descripcion"].read_text(encoding="utf-8")
    assert "**Motivo:** baja el error" in descripcion and "- [ ] Lo revisó alguien" in descripcion
    assert descripcion.endswith("pone el modelo en producción.\n")


def test_se_sabe_que_hay_propuesto(con_git, tmp_path):
    """También lo que propuso otra persona, o GitHub Actions, y sólo está en el servidor."""
    assert promocion.propuestas(con_git) == []
    promocion.proponer(con_git, "v2")
    assert promocion.propuestas(con_git) == ["v2"]
    servidor = tmp_path / "servidor.git"
    git(tmp_path, "init", "-q", "--bare", str(servidor))
    git(con_git.raiz, "remote", "add", "origin", str(servidor))
    git(con_git.raiz, "push", "-q", "origin", "modelo/v2", "modelo/v2:modelo/v3")
    ordenes = "git branch -D modelo/v2   y   git push origin --delete modelo/v2"
    assert promocion.como_descartar(con_git, "v2") == ordenes
    git(con_git.raiz, "branch", "-D", "modelo/v2")
    git(con_git.raiz, "fetch", "-q")
    assert promocion.propuestas(con_git) == ["v3", "v2"]
    # Lo que se aconseja tiene que quitarla de la lista; si no, insistiría para siempre.
    assert promocion.como_descartar(con_git, "v2") == "git push origin --delete modelo/v2"
    git(con_git.raiz, "push", "-q", "origin", "--delete", "modelo/v2")
    assert promocion.propuestas(con_git) == ["v3"]


@pytest.mark.parametrize("como", ["merge", "squash"])
def test_un_revert_en_git_tambien_la_retira(con_git, como):
    """El Revert borra su renglón del historial, y la rama puede quedar o no."""
    p = con_git
    promocion.proponer(p, "v2")
    assert "v2 propuesto" in estado.revisar(p)["pasos"][7]["evidencia"]
    if como == "merge":
        git(p.raiz, "merge", "-q", "--no-ff", "-m", "une", "modelo/v2")
        git(p.raiz, "revert", "--no-edit", "-m", "1", "HEAD")
    else:
        git(p.raiz, "merge", "-q", "--squash", "modelo/v2")
        confirmar(p.raiz)
        git(p.raiz, "revert", "--no-edit", "HEAD")
    assert "v2" not in p.ruta("modelos", "historial.md").read_text(encoding="utf-8")
    for con_rama in (True, False):
        if not con_rama:
            git(p.raiz, "branch", "-D", "modelo/v2")
        paso = estado.revisar(p)["pasos"][7]
        assert (paso["estado"], paso["evidencia"]) == ("hecho", "v2 ya estuvo en uso y se quitó")


def test_se_ve_lo_que_propuso_otro_equipo(con_git, tmp_path):
    promocion.proponer(con_git, "v2")
    git(tmp_path, "clone", "-q", "--bare", str(con_git.raiz), "srv.git")
    git(tmp_path, "clone", "-q", "srv.git", "colega")
    paso = estado.revisar(config.cargar(tmp_path / "colega"))["pasos"][7]
    assert paso["estado"] == "en curso" and "v2 propuesto" in paso["evidencia"]
    assert "pull request de la rama modelo/v2" in paso["siguiente"]


def test_se_sabe_si_una_propuesta_es_de_practica(con_git, monkeypatch):
    """Aunque el candidato no esté en este equipo: lo dice la rama."""
    p, ficha = con_git, con_git.ruta("modelos", "candidatos", "v2", "ficha.json")
    promocion.proponer(p, "v2")
    assert not promocion.es_de_practica(p, "v2")
    git(p.raiz, "branch", "-D", "modelo/v2")
    dicho = json.loads(ficha.read_text("utf-8")) | {"datos_simulados": True}
    ficha.write_text(json.dumps(dicho), encoding="utf-8")
    monkeypatch.setenv("SAS_METODO", "simulado")
    promocion.proponer(p, "v2")
    assert promocion.es_de_practica(p, "v2")
    shutil.rmtree(ficha.parent)
    assert promocion.es_de_practica(p, "v2")


def test_unir_la_rama_es_aprobar(con_git):
    p = con_git
    promocion.proponer(p, "v2")
    git(p.raiz, "switch", "-q", "modelo/v2")
    assert campeon.cargar(p)[1]["version"] == "v2"
    with pytest.raises(ErrorAprobacion, match="nadie lo ha aprobado"):
        promocion.exigir_aprobado(p)
    git(p.raiz, "switch", "-q", "main")
    assert campeon.cargar(p)[1]["version"] == "v1"
    git(p.raiz, "merge", "-q", "modelo/v2")
    promocion.exigir_aprobado(p)
    assert campeon.cargar(p)[1]["aprobacion"]["medio"] == "pull request"


def test_el_proyecto_puede_ser_una_subcarpeta(con_git):
    p = con_git
    # Un repositorio con varios proyectos: se mueve el .git una carpeta arriba.
    (p.raiz / ".git").rename(p.raiz.parent / ".git")
    (p.raiz.parent / "otro.txt").write_text("de otro equipo", encoding="utf-8")
    confirmar(p.raiz.parent, "varios proyectos")
    promocion.proponer(p, "v2")
    cambiados = git(p.raiz, "-c", "core.quotepath=off", "diff", "--name-only", "main", "modelo/v2")
    assert all(x.startswith("mi proyecto añejo/modelos/") for x in cambiados.splitlines())
    git(p.raiz, "switch", "-q", "modelo/v2")
    assert campeon.cargar(p)[1]["version"] == "v2"


@pytest.mark.parametrize("primero", [True, False])
def test_si_el_commit_falla_no_queda_nada(crear_proyecto, guardar_candidato, primero):
    """Un gancho que rechaza. Con el primer modelo es peor: quedaría en uso sin aprobación."""
    p = crear_proyecto("regresion")
    guardar_candidato(p, "v2")
    if not primero:
        guardar_candidato(p, "v1")
        promocion.promover(p, "v1", "Ana Prueba")
        comparar_con(p, "v2", "v1")
    (p.raiz / ".gitignore").write_text(IGNORADOS, encoding="utf-8")
    git(p.raiz, "init", "-q")
    confirmar(p.raiz)
    gancho = p.raiz / ".git/hooks/pre-commit"
    gancho.parent.mkdir(exist_ok=True)
    gancho.write_text("#!/bin/sh\necho 'falta la revision' >&2\nexit 1\n", encoding="utf-8")
    gancho.chmod(0o755)
    antes = foto(p.raiz)
    with pytest.raises(ErrorMLSAS, match="falta la revision") as error:
        promocion.proponer(p, "v2")
    assert "git commit falló" in error.value.mensaje
    assert "No cambió nada" in error.value.que_hacer
    assert foto(p.raiz) == antes and git(p.raiz, "status", "--porcelain") == ""
    assert git(p.raiz, "branch", "--format=%(refname:short)") == "main"
    assert (campeon.leer(p) or {}).get("version") == (None if primero else "v1")


def test_sin_identidad_se_dice_como_ponerla(con_git, _git_limpio, monkeypatch):
    _git_limpio.write_text("[user]\n\tuseConfigOnly = true\n", encoding="utf-8")
    with pytest.raises(ErrorMLSAS, match="no sabe quién eres") as error:
        promocion.proponer(con_git, "v2")
    assert "git config --global user.name" in error.value.que_hacer
    assert git(con_git.raiz, "branch", "--list", "modelo/*") == ""


def test_el_modelo_llega_igual_a_windows(crear_proyecto, guardar_candidato, tmp_path):
    """Con conversión de fines de línea y una regla general que ignora los .joblib."""
    p = crear_proyecto("regresion", "mi proyecto añejo")
    guardar_candidato(p, "v2")  # el primero: git todavía no conoce ningún .joblib
    (p.raiz / ".gitignore").write_text(IGNORADOS, encoding="utf-8")
    git(p.raiz, "init", "-q")
    confirmar(p.raiz)
    ignorados = tmp_path / "ignorados"
    ignorados.write_text("*.joblib\n", encoding="utf-8")
    git(p.raiz, "config", "core.autocrlf", "true")
    git(p.raiz, "config", "core.excludesFile", ignorados.as_posix())
    promocion.proponer(p, "v2")
    clon = tmp_path / "clon"
    orden = ("clone", "-q", "-c", "core.autocrlf=true", "-b", "modelo/v2")
    git(tmp_path, *orden, str(p.raiz), str(clon))
    huella = modelo.sha256(p.ruta("modelos", "candidatos", "v2", modelo.ARCHIVO))
    assert modelo.sha256(clon / "modelos/campeon" / modelo.ARCHIVO) == huella
    assert b"\r\n" in (clon / "proyecto.yaml").read_bytes()  # la conversión sí estaba activa


def test_subir_solo_si_se_pide(con_git, tmp_path):
    p = con_git
    servidor = tmp_path / "servidor.git"
    git(tmp_path, "init", "-q", "--bare", str(servidor))
    with pytest.raises(ErrorMLSAS, match="no tiene un servidor"):
        promocion.proponer(p, "v2", subir=True)
    git(p.raiz, "remote", "add", "origin", str(servidor))
    promocion.proponer(p, "v2")
    assert git(servidor, "branch", "--list") == ""
    with pytest.raises(ErrorMLSAS, match="Ya existe la rama modelo/v2"):
        promocion.proponer(p, "v2", subir=True)
    git(p.raiz, "branch", "-D", "modelo/v2")
    assert promocion.proponer(p, "v2", subir=True)["subida"]
    assert "modelo/v2" in git(servidor, "branch", "--list")


def test_si_el_servidor_falla_la_rama_queda_y_no_se_ve_la_clave(con_git):
    p = con_git
    direccion = "http://ana:secreto123@127.0.0.1:9/x.git"
    git(p.raiz, "remote", "add", "origin", direccion)
    with pytest.raises(ErrorMLSAS) as error:
        promocion.proponer(p, "v2", subir=True)
    assert "secreto123" not in str(error.value)
    assert "git push -u origin modelo/v2" in error.value.que_hacer
    assert git(p.raiz, "branch", "--list", "modelo/v2")


def test_los_errores_de_git_no_muestran_la_clave(con_git):
    with pytest.raises(ErrorMLSAS, match="example.com") as error:
        promocion._git(con_git, "remote", "get-url", "https://ana:secreto123@example.com/x.git")
    assert "secreto123" not in str(error.value)


def test_sin_gh_se_dice_como_abrir_el_pull_request(con_git, tmp_path, monkeypatch):
    p = con_git
    git(tmp_path, "init", "-q", "--bare", str(tmp_path / "servidor.git"))
    git(p.raiz, "remote", "add", "origin", str(tmp_path / "servidor.git"))
    monkeypatch.setattr(promocion.shutil, "which", lambda _: None)
    with pytest.raises(ErrorMLSAS, match="falta el programa gh") as error:
        promocion.proponer(p, "v2", abrir_pr=True)
    assert "v2.md" in error.value.que_hacer


def test_un_modelo_que_github_no_acepta_se_dice_antes(con_git, monkeypatch):
    monkeypatch.setattr(promocion, "_MAXIMO_GITHUB", 10)
    with pytest.raises(ErrorMLSAS, match="GitHub no acepta"):
        promocion.proponer(con_git, "v2")
    assert git(con_git.raiz, "branch", "--list", "modelo/*") == ""


def test_proponer_solo_desde_un_punto_claro(con_git):
    p = con_git
    promocion.proponer(p, "v2")
    git(p.raiz, "switch", "-q", "modelo/v2")
    comparar_con(p, "v1", "v2")
    with pytest.raises(ErrorMLSAS, match="en la propuesta 'modelo/v2'"):
        promocion.proponer(p, "v1")
    git(p.raiz, "switch", "-q", "--detach", "main")
    with pytest.raises(ErrorMLSAS, match="commit suelto"):
        promocion.proponer(p, "v2")
    git(p.raiz, "switch", "-q", "main")
    with campeon.ruta(p).open("a", encoding="utf-8") as archivo:
        archivo.write("# algo\n")
    with pytest.raises(ErrorMLSAS, match="cambios sin guardar"):
        promocion.proponer(p, "v2")


def test_proponer_sin_repositorio_o_sin_commit(sin_git):
    with pytest.raises(ErrorMLSAS, match="no está en git"):
        promocion.proponer(sin_git, "v2")
    git(sin_git.raiz, "init", "-q")
    with pytest.raises(ErrorMLSAS, match="todavía no está guardado en git"):
        promocion.proponer(sin_git, "v2")


# --- ¿alguien lo aprobó? --------------------------------------------------------------------


def _sin_nombre(p) -> None:
    ficha = campeon.leer(p)
    campeon.escribir(p, ficha | {"aprobacion": {"por": "", "medio": ""}})


def test_sin_constancia_de_quien_aprobo_no_se_corre(sin_git):
    promocion.exigir_aprobado(sin_git)
    _sin_nombre(sin_git)
    with pytest.raises(ErrorAprobacion, match="no dice quién aprobó"):
        promocion.exigir_aprobado(sin_git)


def test_si_git_no_abre_la_carpeta_no_se_da_por_aprobado(con_git, monkeypatch):
    """Carpeta de red o tarea con otra cuenta: git se niega a decir en qué rama está."""
    p = con_git
    promocion.proponer(p, "v2")
    git(p.raiz, "switch", "-q", "modelo/v2")
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    for accion in (promocion.exigir_aprobado, lambda x: promocion.proponer(x, "v2")):
        with pytest.raises(ErrorMLSAS, match="es de otro usuario") as error:
            accion(p)
        assert "git config --global --add safe.directory" in error.value.que_hacer


def test_en_un_commit_suelto_de_la_propuesta_tampoco(con_git, tmp_path):
    p = con_git
    promocion.proponer(p, "v2")
    git(p.raiz, "switch", "-q", "--detach", "modelo/v2")
    with pytest.raises(ErrorAprobacion, match="modelo/v2"):
        promocion.exigir_aprobado(p)
    git(p.raiz, "switch", "-q", "main")
    git(p.raiz, "merge", "-q", "modelo/v2")
    git(p.raiz, "switch", "-q", "--detach", "main")
    promocion.exigir_aprobado(p)


def test_copiar_la_propuesta_a_la_carpeta_no_es_aprobar(con_git):
    p = con_git
    promocion.proponer(p, "v2")
    git(p.raiz, "restore", "--source=modelo/v2", "--", "modelos")
    assert campeon.cargar(p)[1]["version"] == "v2"
    with pytest.raises(ErrorAprobacion, match="no ha pasado por un pull request"):
        promocion.exigir_aprobado(p)


@pytest.mark.parametrize(
    ("variables", "se_corre"),
    [
        ({"GITHUB_REF_NAME": "main"}, True),
        ({"GITHUB_REF_NAME": "modelo/v2"}, False),
        ({"GITHUB_REF_NAME": "12/merge", "GITHUB_HEAD_REF": "modelo/v2"}, False),
    ],
)
def test_en_github_actions_manda_la_rama_del_flujo(con_git, monkeypatch, variables, se_corre):
    p = con_git
    promocion.proponer(p, "v2")
    git(p.raiz, "switch", "-q", "--detach", "modelo/v2")
    for nombre, valor in variables.items():
        monkeypatch.setenv(nombre, valor)
    if se_corre:
        promocion.exigir_aprobado(p)
    else:
        with pytest.raises(ErrorAprobacion, match="modelo/v2"):
            promocion.exigir_aprobado(p)


def test_donde_no_hay_git_se_confia_en_el_archivo(con_git, monkeypatch):
    """En Docker se copia el proyecto ya unido, y puede no haber git instalado."""
    p = con_git
    promocion.proponer(p, "v2")
    git(p.raiz, "merge", "-q", "modelo/v2")
    monkeypatch.setenv("PATH", "")
    assert promocion.rama_actual(p) == ""
    promocion.exigir_aprobado(p)
    with pytest.raises(ErrorMLSAS, match="No encuentro git") as error:
        promocion.proponer(p, "v2")
    assert "sin pull request: mlsas promover v2 --aprobado-por" in error.value.que_hacer
