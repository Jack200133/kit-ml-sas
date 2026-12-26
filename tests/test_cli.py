"""La línea de comandos: un solo JSON en stdout, códigos de salida y errores que se entienden."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from mlsas import campeon, candado, cli, config, correr, promocion, reentrenamiento
from mlsas.errores import ErrorDatos


@pytest.fixture
def mlsas(capsys):
    def ejecutar(*argumentos: str) -> tuple[int, str, str]:
        capsys.readouterr()
        try:
            codigo = cli.principal(list(argumentos))
        except SystemExit as salida:  # así terminan los errores de uso
            codigo = salida.code
        return codigo, *capsys.readouterr()

    return ejecutar


def _proceso(*argumentos: str, carpeta=None, **entorno: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "mlsas", *argumentos],
        capture_output=True,
        cwd=carpeta,
        env={**os.environ, "PYTHONPATH": str(Path(cli.__file__).parents[1]), **entorno},
        timeout=60,
    )


# --- JSON -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "orden, codigo",
    [
        ("caso", 0),
        ("estado", 0),
        ("modelos", 0),
        ("predecir --corte 2025-06", 0),
        ("monitorear --corte 2025-06", 0),
        ("correr --corte 2025-06", 0),
        ("comparar", 1),
        ("comparar no-existe", 1),
        ("promover", 2),
        ("promover x", 2),
        ("promover x --aprobado-por Ana", 1),
        ("promover --regresar --aprobado-por Ana", 2),
        ("predecir --corte malo", 2),
        ("predecir --corte 2020-01", 4),
        ("entrenar --candidatos otro", 2),
    ],
)
def test_con_json_hay_un_solo_objeto(con_modelo, sas_falso, mlsas, orden, codigo):
    p = con_modelo("regresion")
    obtenido, texto, avance = mlsas(*orden.split(), "--proyecto", str(p.raiz), "--json")
    r = json.loads(texto)
    assert obtenido == codigo and isinstance(r, dict)
    if codigo in (1, 2, 4):
        assert set(r) == {"error", "que_hacer", "codigo"} and r["codigo"] == codigo
        assert r["error"] in avance


def test_modelos_muestra_validacion_antes_que_prueba(con_modelo, mlsas):
    p = con_modelo("regresion")
    codigo, texto, _ = mlsas("modelos", "--proyecto", str(p.raiz))
    encabezado = next(x for x in texto.splitlines() if x.startswith("| candidato"))
    assert codigo == 0 and encabezado.index("validación") < encabezado.index("prueba")
    assert "sin dato" not in texto


def test_correr_respeta_sus_opciones(con_modelo, sas_falso, mlsas):
    p = con_modelo("regresion", produccion={"tabla_sas": "TRABAJO.PRED"})
    orden = ["correr", "--corte", "2025-06", "--proyecto", str(p.raiz), "--forzar"]
    for opciones, pasos in (
        (["--sin-extraer", "--sin-publicar"], []),
        (["--sin-extraer"], ["abrir", "publicar", "cerrar"]),
        (["--sin-publicar"], ["abrir", "extraer", "cerrar"]),
        ([], ["abrir", "extraer", "publicar", "cerrar"]),
    ):
        sas_falso.llamadas.clear()
        assert mlsas(*orden, *opciones)[0] == 0
        assert sas_falso.llamadas == pasos
    marca = p.estado / "programada.json"
    assert not marca.exists()  # las corridas a mano no cuentan
    assert mlsas(*orden, "--programada")[0] == 0 and marca.is_file()


def test_lo_que_alguien_debe_mirar_sale_con_3(con_modelo, mlsas, monkeypatch):
    p = con_modelo("regresion", metrica={"alerta": 0.5})
    orden = ["--corte", "2025-06", "--proyecto", str(p.raiz)]
    assert mlsas("monitorear", *orden)[0] == 3

    def reentrenar(*_):
        r = {"reporte_entrenamiento": p.raiz, "comparacion": None, "siguiente": "Decide."}
        return r | {"recomendacion": "cambiar"}

    (p.raiz / "resumen.md").write_text("Resumen.", encoding="utf-8")
    monkeypatch.setattr(reentrenamiento, "reentrenar", reentrenar)
    codigo, texto, _ = mlsas("reentrenar", *orden)
    assert codigo == 3 and "Decide." in texto


def test_comparar_sin_modelo_en_uso_no_es_un_error(crear_proyecto, mlsas):
    p = crear_proyecto("regresion")
    codigo, texto, avance = mlsas("comparar", "--proyecto", str(p.raiz))
    assert codigo == 4 and "Todavía no hay un modelo en producción" in texto
    assert "ERROR" not in avance


def test_lo_que_solo_hay_que_esperar_no_se_llama_error(con_modelo, mlsas):
    p = con_modelo("regresion")
    codigo, _, avance = mlsas("predecir", "--corte", "2020-01", "--proyecto", str(p.raiz))
    assert codigo == 4 and avance.startswith("TODAVÍA NO: ")


def test_caso_dice_que_falta_confirmar(crear_proyecto, mlsas):
    p = crear_proyecto("regresion", caso={"duenos": {"aprueba": "PROVISIONAL: Ana"}})
    codigo, texto, _ = mlsas("caso", "--proyecto", str(p.raiz))
    assert codigo == 0 and "caso.duenos.aprueba" in texto and "es PROVISIONAL" in texto


def test_sin_servidor_de_git_proponer_dice_quien_y_como(crear_proyecto, mlsas, monkeypatch):
    """«Sube la rama y abre el pull request» no le sirve a quien no usa GitHub."""
    p = crear_proyecto("regresion")
    hecho = {"rama": "modelo/v1", "base": "main", "pull_request": "", "subida": False}
    monkeypatch.setattr(
        promocion, "proponer", lambda *_: hecho | {"descripcion": ".mlsas/propuestas/v1.md"}
    )
    orden = ("proponer", "v1", "--proyecto", str(p.raiz))
    texto = mlsas(*orden)[1]
    assert "mlsas promover v1 --aprobado-por" in texto and "git push" not in texto
    monkeypatch.setattr(promocion, "tiene_servidor", lambda _: True)
    texto = mlsas(*orden)[1]
    assert "git push -u origin modelo/v1" in texto and "promover" not in texto


def test_entrenar_dice_que_sigue(crear_proyecto, mlsas):
    p = crear_proyecto("regresion", modelo={"candidatos": ["lineal"]})
    orden = ["entrenar", "--proyecto", str(p.raiz), "--json"]
    r = json.loads(mlsas(*orden)[1])
    assert r["siguiente"].endswith(f"mlsas proponer {r['version']}")
    assert mlsas("promover", r["version"], "--aprobado-por", "Ana", *orden[1:])[0] == 0
    r = json.loads(mlsas(*orden)[1])
    assert r["siguiente"].endswith(f"mlsas comparar {r['version']}")
    codigo, texto, avance = mlsas("comparar", *orden[1:3])
    assert codigo in (0, 3) and "1 de " in avance
    # Si el que está en uso era de práctica, no hay con quién comparar al que aprendió de SAS.
    campeon.escribir(p, campeon.leer(p) | {"datos_simulados": True})
    codigo, texto, _ = mlsas("comparar", *orden[1:3])
    assert codigo == 4 and "es de práctica" in texto
    assert texto.strip().endswith(f"mlsas proponer {r['version']}")
    assert mlsas("comparar", "no-existe", *orden[1:3])[0] == 1


def test_un_metodo_mal_escrito_es_algo_por_corregir(crear_proyecto, mlsas, monkeypatch):
    monkeypatch.setenv("SAS_METODO", "simulada")
    p = crear_proyecto("regresion")
    codigo, _, avance = mlsas("sas", "librerias", "--proyecto", str(p.raiz))
    assert codigo == 2 and "'simulada'" in avance and ".env" in avance


@pytest.mark.parametrize("orden", ["entrnar", "entrenar --corte", "proponer", "", "sas porbar"])
def test_los_errores_de_uso_tambien_salen_en_json(mlsas, orden):
    codigo, texto, _ = mlsas(*orden.split(), "--json")
    r = json.loads(texto)
    assert codigo == r["codigo"] == 2 and "--help" in r["que_hacer"]


def test_un_print_ajeno_no_rompe_el_json(con_modelo, sas_falso, mlsas, monkeypatch):
    """El código de variables lo escribe cada quien, y un print() ahí es lo más común."""
    p = con_modelo("regresion")
    real = correr.correr

    def con_print(*a, **k):
        print("aquí voy")
        return real(*a, **k)

    monkeypatch.setattr(correr, "correr", con_print)
    orden = ["correr", "--corte", "2025-06", "--proyecto", str(p.raiz)]
    codigo, texto, avance = mlsas(*orden, "--json")
    assert codigo == 0 and json.loads(texto)["corte"] == "2025-06" and "aquí voy" in avance


# --- errores --------------------------------------------------------------------------------


def test_sugiere_el_comando_parecido(mlsas):
    codigo, texto, error = mlsas("entrnar")
    assert codigo == 2 and texto == "" and "¿quisiste escribir 'entrenar'?" in error
    assert "¿quisiste escribir 'probar'?" in mlsas("sas", "porbar")[2]
    assert "estado, " in mlsas("xyz")[2]


def test_los_errores_de_uso_estan_en_espanol(mlsas):
    assert "Falta version" in mlsas("proponer")[2]
    assert "--corte: falta su valor" in mlsas("correr", "--corte")[2]
    assert "No se reconoce: --rapido" in mlsas("correr", "--rapido")[2]
    assert "mlsas proponer --help" in mlsas("proponer")[2]


@pytest.mark.parametrize(
    "error, codigo, dice",
    [
        (ErrorDatos("Falta la columna.", "Agrégala."), 1, "Qué hacer: Agrégala."),
        (OSError(28, "No space left"), 1, "No queda espacio en el disco"),
        (PermissionError(13, "Denied", "salida.csv"), 1, "salida.csv"),
        (MemoryError(), 1, "baja sas.historia"),
        (ValueError("could not convert string to float: 'Ana'"), 1, "MLSAS_DEPURAR=1"),
        (KeyboardInterrupt(), 1, "Interrumpido"),
    ],
)
def test_cualquier_falla_se_explica(mlsas, monkeypatch, error, codigo, dice):
    def falla(*_):
        raise error

    monkeypatch.setattr(config, "cargar", falla)
    monkeypatch.delenv("MLSAS_DEPURAR", raising=False)
    obtenido, texto, leido = mlsas("estado")
    assert (obtenido, texto) == (codigo, "") and dice in leido and "Traceback" not in leido
    obtenido, texto, _ = mlsas("estado", "--json")
    assert obtenido == codigo and json.loads(texto)["codigo"] == codigo
    if isinstance(error, ValueError):
        # pandas copia en el mensaje el valor que no entendió: eso no se imprime.
        assert "Ana" not in leido + texto and "Error inesperado: ValueError en " in leido
        monkeypatch.setenv("MLSAS_DEPURAR", "1")
        assert "Traceback" in mlsas("estado")[2]


def test_fuera_de_un_proyecto(mlsas, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MLSAS_PROYECTO", raising=False)
    codigo, _, error = mlsas("estado")
    assert codigo == 2 and "mlsas nuevo mi-proyecto" in error
    assert "mlsas nuevo . --tipo" in error and "pronostico, regresion, clasificacion" in error


def test_predecir_espera_a_que_termine_la_corrida(con_modelo, mlsas):
    """Los dos escriben la misma carpeta de salida."""
    p = con_modelo("regresion")
    orden = ["predecir", "--corte", "2025-06", "--proyecto", str(p.raiz)]
    with candado.tomar(p.estado / "candado", "mlsas correr 2025-06"):
        codigo, _, error = mlsas(*orden)
    assert codigo == 4 and "mlsas correr 2025-06" in error
    assert not p.ruta("datos/salida/2025-06").exists()
    assert mlsas(*orden)[0] == 0


# --- consola --------------------------------------------------------------------------------


def test_la_ayuda_es_inmediata():
    segundos = []
    for _ in range(3):
        inicio = time.monotonic()
        r = _proceso("--help")
        segundos.append(time.monotonic() - inicio)
        assert r.returncode == 0
    texto = r.stdout.decode("utf-8")
    assert "opciones:" in texto and "correr" in texto and "usage" not in texto
    assert min(segundos) < 0.5


def test_sin_comando_muestra_la_ayuda(mlsas):
    codigo, texto, _ = mlsas()
    assert codigo == 0 and "mlsas demo demanda" in texto


def test_consola_de_windows(con_modelo):
    """Con cp1252, la configuración clásica, un «—» detendría el proceso."""
    p = con_modelo("regresion", caso={"decision": "a quién llamar — «ya» ≥ 5"})
    r = _proceso("caso", carpeta=p.raiz, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    assert r.returncode == 0, r.stderr
    assert "a quién llamar — «ya» ≥ 5" in r.stdout.decode("utf-8")
