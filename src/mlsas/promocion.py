"""Pasos 5 y 8: poner un candidato en producción, con la aprobación de una persona.

Hay dos caminos y los dos dejan constancia de quién aprobó:

- **Pull request** (:func:`proponer`): se prepara una rama con el modelo y su evidencia. Aprobar
  y unir la rama es la aprobación.
- **Directo** (:func:`promover`): para quien trabaja sin GitHub. Pide el nombre de quien aprueba.

Ninguna corrida automática llama a estas funciones.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

from . import campeon, metricas, salida
from .config import Proyecto
from .errores import ErrorAprobacion, ErrorMLSAS, ErrorModelo

_MAXIMO_GITHUB = 95 * 1024 * 1024
_CONSERVAR = 3
PREFIJO_RAMA = "modelo/"


def _instalar(p: Proyecto, version: str, aprobacion: dict[str, str]) -> dict[str, Any]:
    """Copia el candidato a ``modelos/campeon`` y actualiza ``campeon.yaml``."""
    modelo, ficha, origen = campeon.abrir_candidato(p, version)
    anterior = campeon.leer(p)
    destino = p.ruta("modelos", campeon.CARPETA)
    nueva = p.ruta("modelos", f".{campeon.CARPETA}.nuevo")
    if nueva.exists():
        shutil.rmtree(nueva)
    shutil.copytree(origen, nueva)
    for tipo in ("entrenamiento", "comparacion"):
        for archivo in ("resumen.md", "reporte.html"):
            evidencia = p.carpeta_reporte(tipo, version) / archivo
            if evidencia.is_file():
                shutil.copy2(evidencia, nueva / f"{tipo}-{archivo}")
    if destino.exists():
        _guardar_anterior(p, destino, str((anterior or {}).get("version") or "desconocida"))
    os.replace(nueva, destino)

    registro = {
        "version": version,
        "sha256": ficha["sha256"],
        "carpeta": f"modelos/{campeon.CARPETA}",
        "candidato": ficha.get("candidato"),
        "entrenado_hasta": str(modelo.entrenado_hasta),
        "metrica": ficha.get("metrica") or {},
        "veredicto": ficha.get("veredicto"),
        "aprobacion": aprobacion,
        "anterior": (anterior or {}).get("version"),
    }
    campeon.escribir(p, registro)
    campeon.cargar(p)
    _anotar_historial(p, registro)
    return registro


def _guardar_anterior(p: Proyecto, carpeta: Path, version: str) -> None:
    """Deja a mano los últimos modelos aprobados, para poder regresar sin internet."""
    anteriores = p.ruta("modelos", "anteriores")
    anteriores.mkdir(parents=True, exist_ok=True)
    guardado = anteriores / version
    if guardado.exists():
        shutil.rmtree(guardado)
    shutil.move(str(carpeta), str(guardado))
    por_fecha = sorted(anteriores.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True)
    for sobrante in por_fecha[_CONSERVAR:]:
        shutil.rmtree(sobrante)


def _anotar_historial(p: Proyecto, registro: dict[str, Any]) -> None:
    ruta = p.ruta("modelos", "historial.md")
    aprobacion, m = registro["aprobacion"], registro["metrica"]
    encabezado = (
        "# Historial de modelos en producción\n\n"
        "| Fecha | Modelo | Reemplaza a | Métrica | Aprobó | Motivo |\n"
        "|---|---|---|---|---|---|\n"
    )
    previo = ruta.read_text(encoding="utf-8") if ruta.is_file() else encabezado
    metrica = f"{m['nombre']} {metricas.texto(m['nombre'], m.get('valor'))}" if m else ""
    celdas = [
        aprobacion["fecha"],
        f"{registro['version']} ({registro['candidato']})",
        registro["anterior"] or "ninguno",
        metrica,
        aprobacion["por"] or aprobacion["medio"],
        aprobacion.get("motivo", ""),
    ]
    limpias = [re.sub(r"[\r\n|]+", " ", str(c)).strip() for c in celdas]
    texto = previo.rstrip("\n") + "\n| " + " | ".join(limpias) + " |\n"
    ruta.write_text(texto, encoding="utf-8", newline="\n")


def _exigir_evidencia(p: Proyecto, version: str, motivo: str) -> None:
    _, ficha, _ = campeon.abrir_candidato(p, version)
    if ficha.get("veredicto") == "no_apto" and not motivo:
        raise ErrorAprobacion(
            f"El candidato {version} no cumple lo acordado en proyecto.yaml.",
            "Lee su reporte. Si quien aprueba decide usarlo de todos modos, que escriba por qué: "
            '--motivo "..."',
        )
    actual = campeon.leer(p)
    if actual is None:
        return
    if actual["version"] == version:
        raise ErrorModelo(f"El modelo {version} ya está en producción.")
    comparado = p.carpeta_reporte("comparacion", version) / "comparacion.json"
    contra = json.loads(comparado.read_text(encoding="utf-8")) if comparado.is_file() else {}
    if (contra.get("campeon") or {}).get("version") != actual["version"]:
        raise ErrorAprobacion(
            f"Falta comparar {version} con el modelo en producción ({actual['version']}).",
            f"Ejecuta: mlsas comparar {version}",
        )
    if contra.get("recomendacion") != "cambiar" and not motivo:
        raise ErrorAprobacion(
            "La comparación recomienda mantener el modelo actual.",
            "Lee su reporte. Si quien aprueba decide cambiarlo de todos modos, que escriba por "
            'qué: --motivo "..."',
        )


# --- camino directo -------------------------------------------------------------------------


def promover(p: Proyecto, version: str, aprobado_por: str, motivo: str = "") -> dict[str, Any]:
    """Pone ``version`` en producción. ``aprobado_por`` es la persona que lo decidió."""
    if len(aprobado_por.strip()) < 3:
        raise ErrorAprobacion(
            "Falta el nombre de quien aprueba.", 'Usa: --aprobado-por "Nombre Apellido"'
        )
    _exigir_evidencia(p, version, motivo)
    return _instalar(p, version, _aprobacion(aprobado_por, "mlsas promover", motivo))


def regresar(p: Proyecto, aprobado_por: str, motivo: str) -> dict[str, Any]:
    """Vuelve al modelo anterior."""
    if len(aprobado_por.strip()) < 3 or not motivo.strip():
        raise ErrorAprobacion(
            "Para regresar hace falta quién lo decide y por qué.",
            'Usa: mlsas promover --regresar --aprobado-por "Nombre" --motivo "..."',
        )
    actual = campeon.exigir(p)
    version = actual.get("anterior")
    if not version:
        raise ErrorModelo("El modelo en producción es el primero: no hay uno anterior.")
    guardado = p.ruta("modelos", "anteriores", str(version))
    if not guardado.is_dir():
        raise ErrorModelo(
            f"Aquí no está la copia del modelo anterior ({version}).",
            "Si el cambio se hizo con un pull request, ábrelo en GitHub y usa el botón Revert.",
        )
    candidato = p.ruta("modelos", "candidatos", str(version))
    if not candidato.is_dir():
        candidato.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(guardado, candidato)
    return _instalar(p, str(version), _aprobacion(aprobado_por, "mlsas promover", motivo))


def _aprobacion(por: str, medio: str, motivo: str) -> dict[str, str]:
    return {
        "por": por.strip(),
        "fecha": datetime.now().strftime("%Y-%m-%d"),
        "medio": medio,
        "motivo": motivo.strip(),
    }


# --- camino con pull request ----------------------------------------------------------------


def _git(p: Proyecto, *argumentos: str, permitir_error: bool = False) -> str:
    try:
        r = subprocess.run(
            ["git", *argumentos],
            cwd=p.raiz,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError as error:
        raise ErrorMLSAS("No encuentro git.", "Instálalo desde https://git-scm.com") from error
    if r.returncode and not permitir_error:
        raise ErrorMLSAS(f"git {argumentos[0]} falló: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip() if r.returncode == 0 else ""


def rama_actual(p: Proyecto) -> str:
    """Rama en uso, también dentro de GitHub Actions. Vacío si no hay git."""
    if os.environ.get("GITHUB_HEAD_REF") or os.environ.get("GITHUB_REF_NAME"):
        return os.environ.get("GITHUB_HEAD_REF") or os.environ["GITHUB_REF_NAME"]
    try:
        return _git(p, "branch", "--show-current", permitir_error=True)
    except ErrorMLSAS:
        return ""


def exigir_aprobado(p: Proyecto) -> None:
    """Impide correr producción parado en la rama de una propuesta."""
    ficha = campeon.exigir(p)
    if (ficha.get("aprobacion") or {}).get("por"):
        return
    rama = rama_actual(p)
    if rama.startswith(PREFIJO_RAMA):
        raise ErrorAprobacion(
            f"Estás en la rama '{rama}': ese modelo está propuesto, pero nadie lo ha aprobado.",
            "Vuelve a la rama principal, o espera a que se apruebe y se una el pull request.",
        )


def proponer(
    p: Proyecto, version: str, motivo: str = "", subir: bool = False, abrir_pr: bool = False
) -> dict[str, Any]:
    """Crea la rama ``modelo/<version>`` con el cambio listo para revisar.

    Al terminar regresa a la rama en la que estabas: el modelo en uso no cambia.
    """
    if not _git(p, "rev-parse", "--is-inside-work-tree", permitir_error=True):
        raise ErrorMLSAS(
            "El proyecto no está en git.",
            "Ejecuta git init, o aprueba sin pull request: "
            'mlsas promover VERSION --aprobado-por "Nombre"',
        )
    _exigir_evidencia(p, version, motivo)
    origen = _git(p, "branch", "--show-current")
    if not origen or not _git(p, "rev-parse", "--verify", "HEAD", permitir_error=True):
        raise ErrorMLSAS("Haz primero un commit en la rama principal.")
    archivo = p.ruta("modelos", "candidatos", version, "modelo.joblib")
    if archivo.stat().st_size > _MAXIMO_GITHUB:
        raise ErrorMLSAS(
            f"El modelo pesa {archivo.stat().st_size / 1e6:,.0f} MB y GitHub no acepta más de 100.",
            "Reduce max_iter o max_leaf_nodes en modelo.parametros, o usa Git LFS.",
        )
    pendientes = _git(p, "status", "--porcelain", "--", "modelos/campeon", "modelos/campeon.yaml")
    if pendientes:
        raise ErrorMLSAS(
            "Hay cambios sin guardar en modelos/campeon.",
            "Guárdalos o descártalos con git antes de proponer otro modelo.",
        )
    rama = f"{PREFIJO_RAMA}{version}"
    if _git(p, "rev-parse", "--verify", f"refs/heads/{rama}", permitir_error=True):
        raise ErrorMLSAS(f"Ya existe la rama {rama}.", "Revísala, o bórrala con git branch -D.")

    rutas = ["modelos/campeon", "modelos/campeon.yaml", "modelos/historial.md"]
    cuerpo = _cuerpo(p, version, motivo)
    _git(p, "switch", "-c", rama)
    try:
        ficha = _instalar(p, version, _aprobacion("", "pull request", motivo))
        _git(p, "add", "--", *rutas)
        _git(p, "commit", "-m", f"Propone el modelo {version}", "--", *rutas)
    except Exception:
        _git(p, "checkout", "-f", "--", *rutas, permitir_error=True)
        _git(p, "switch", origen, permitir_error=True)
        _git(p, "branch", "-D", rama, permitir_error=True)
        raise
    _git(p, "switch", origen)

    descripcion = p.estado / "propuestas" / f"{version}.md"
    descripcion.parent.mkdir(parents=True, exist_ok=True)
    descripcion.write_text(cuerpo, encoding="utf-8", newline="\n")
    resultado: dict[str, Any] = {
        "rama": rama,
        "base": origen,
        "version": version,
        "anterior": ficha["anterior"],
        "descripcion": descripcion,
        "subida": False,
        "pull_request": None,
    }
    if subir or abrir_pr:
        _git(p, "push", "-u", "origin", rama)
        resultado["subida"] = True
    if abrir_pr:
        resultado["pull_request"] = _abrir_pr(p, rama, origen, version, descripcion)
    return resultado


def _abrir_pr(p: Proyecto, rama: str, base: str, version: str, descripcion: Path) -> str:
    if not shutil.which("gh"):
        raise ErrorMLSAS(
            f"La rama {rama} ya está en el servidor, pero falta el programa gh para abrir el PR.",
            f"Ábrelo en GitHub y pega como descripción el contenido de {descripcion}.",
        )
    orden = ["gh", "pr", "create", "--base", base, "--head", rama]
    orden += ["--title", f"Modelo {version} para {p.nombre}", "--body-file", str(descripcion)]
    r = subprocess.run(
        orden, cwd=p.raiz, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if r.returncode:
        raise ErrorMLSAS(f"gh no pudo abrir el pull request: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip().splitlines()[-1]


def _cuerpo(p: Proyecto, version: str, motivo: str) -> str:
    """Texto del pull request: la evidencia y lo que debe mirar quien aprueba."""
    partes = []
    for tipo in ("comparacion", "entrenamiento"):
        resumen = p.carpeta_reporte(tipo, version) / "resumen.md"
        if resumen.is_file():
            texto = resumen.read_text(encoding="utf-8").strip()
            partes.append(re.sub(r"^# ", "## ", texto, flags=re.MULTILINE))
    if motivo:
        partes.insert(0, f"**Motivo:** {motivo}")
    partes.append(
        "## Antes de aprobar\n\n"
        "- [ ] El resultado tiene sentido para el negocio, no sólo en el promedio.\n"
        "- [ ] Ninguna variable usa información que no existe al momento de predecir.\n"
        "- [ ] Los segmentos donde falla son aceptables.\n"
        "- [ ] Se sabe quién lo usa y qué hacer si empieza a fallar.\n\n"
        "Aprobar y unir este cambio pone el modelo en producción."
    )
    return "\n\n".join(partes) + "\n"


def como_texto(ficha: dict[str, Any]) -> str:
    """Resumen de una promoción para la consola."""
    m = ficha.get("metrica") or {}
    filas = [
        ["modelo", f"{ficha['version']} ({ficha.get('candidato')})"],
        ["entrenado hasta", ficha.get("entrenado_hasta")],
        ["reemplaza a", ficha.get("anterior") or "ninguno"],
    ]
    if m:
        filas.append([m["nombre"], metricas.texto(m["nombre"], m.get("valor"))])
    aprobacion = ficha.get("aprobacion") or {}
    filas.append(["aprobó", aprobacion.get("por") or aprobacion.get("medio")])
    return salida.tabla(["en producción", ""], filas)
