"""Corre mlsas en un runner propio. Lo llaman los flujos de .github/workflows; no lleva paquetes.

    python despliegue/actions/en_runner.py correr
    python despliegue/actions/en_runner.py reentrenar

Los paquetes se instalan en MLSAS_TRABAJO/entorno, y otra vez sólo si cambia requisitos.txt.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
AVISOS = {
    1: "Falló::Error inesperado. El motivo está en el registro de este paso.",
    2: "Hay que corregir algo::Configuración o credenciales. Repetir no sirve.",
    4: "Todavía no::SAS no respondió o la fuente no está lista. Se intenta el próximo día hábil.",
}


def python_del_proyecto() -> Path:
    trabajo = os.environ.get("MLSAS_TRABAJO", "").strip()
    if not trabajo:
        sys.exit("::error title=Falta MLSAS_TRABAJO::Créala en Settings > Variables > Actions.")
    entorno = Path(trabajo) / "entorno"
    python = entorno / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    marca = entorno / "huella.txt"
    huella = hashlib.sha256((AQUI / "requisitos.txt").read_bytes() + sys.version.encode())
    if not marca.is_file() or marca.read_text(encoding="utf-8") != huella.hexdigest():
        subprocess.run([sys.executable, "-m", "venv", "--clear", str(entorno)], check=True)
        instalar = [str(python), "-m", "pip", "install", "--quiet", "-r", "requisitos.txt"]
        subprocess.run(instalar, cwd=AQUI, check=True)
        marca.write_text(huella.hexdigest(), encoding="utf-8")
    return python


def mlsas(python: Path, *argumentos: str, json_: bool = False) -> tuple[int, dict]:
    """Código de salida y, con ``json_``, el resultado."""
    orden = [str(python), "-m", "mlsas", *argumentos, *(["--json"] if json_ else [])]
    r = subprocess.run(
        orden,
        cwd=RAIZ,
        env=os.environ | {"PYTHONUTF8": "1"},
        stdout=subprocess.PIPE if json_ else None,
        encoding="utf-8",
    )
    return r.returncode, json.loads(r.stdout) if json_ and r.returncode in (0, 3) else {}


def publicar(**salidas: str) -> None:
    """Deja valores para los trabajos que siguen."""
    if destino := os.environ.get("GITHUB_OUTPUT"):
        with open(destino, "a", encoding="utf-8", newline="\n") as archivo:
            for nombre, valor in salidas.items():
                fin = f"FIN-{uuid.uuid4().hex}"
                archivo.write(f"{nombre}<<{fin}\n{valor}\n{fin}\n")


def terminar(codigo: int) -> int:
    """Verde si terminó, aunque haya alerta: de la alerta se encarga el aviso, no una falla."""
    if codigo in (0, 3):
        return 0
    print(f"::error title={AVISOS.get(codigo, f'Falló::Código de salida {codigo}.')}", flush=True)
    return codigo


def correr(python: Path) -> int:
    # Con "Run workflow" la inicia una persona: eso no prueba que el horario funcione.
    por_horario = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    codigo, _ = mlsas(python, "correr", *(["--programada"] if por_horario else []))
    publicar(codigo=str(codigo))
    return terminar(codigo)


def reentrenar(python: Path) -> int:
    codigo, r = mlsas(python, "reentrenar", json_=True)
    if codigo != 3:
        if codigo == 0:
            print(
                "::notice title=Se mantiene el modelo actual::El nuevo no lo mejora lo suficiente."
            )
        return terminar(codigo)
    for clave, valor in (
        ("user.name", "github-actions[bot]"),
        ("user.email", "41898282+github-actions[bot]@users.noreply.github.com"),
    ):
        subprocess.run(["git", "config", clave, valor], cwd=RAIZ, check=True)
    motivo = os.environ.get("MOTIVO", "")
    codigo, propuesta = mlsas(
        python, "proponer", r["version"], "--motivo", motivo, "--subir", json_=True
    )
    if codigo == 0:
        cuerpo = Path(propuesta["descripcion"]).read_text(encoding="utf-8")
        publicar(rama=propuesta["rama"], titulo=f"Modelo {r['version']}", cuerpo=cuerpo)
    return terminar(codigo)


if __name__ == "__main__":
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    acciones = {"correr": correr, "reentrenar": reentrenar}
    if len(sys.argv) != 2 or sys.argv[1] not in acciones:
        sys.exit("Uso: python despliegue/actions/en_runner.py correr|reentrenar")
    raise SystemExit(acciones[sys.argv[1]](python_del_proyecto()))
