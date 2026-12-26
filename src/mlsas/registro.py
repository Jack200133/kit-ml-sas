"""Paso 5: anota entrenamientos y modelos aprobados en MLflow.

Qué modelo está en producción lo dice git (``modelos/campeon.yaml``). MLflow lo refleja, para
comparar corridas en su página y para que otros sistemas encuentren el modelo por su alias:

================  ==============================================
``champion``      el modelo aprobado
``challenger``    el último candidato anotado
``previous``      el que estaba antes, para poder regresar
================  ==============================================

Sin ``MLFLOW_TRACKING_URI`` usa una base local en ``.mlsas/mlflow``. Esa base guarda rutas
absolutas: sirve a una persona en una PC. Para un equipo hace falta un servidor.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

from . import __version__, campeon, salida
from .config import Proyecto
from .errores import DependenciaFaltante, ErrorMLSAS, ErrorModelo
from .modelo import Modelo, cargar, leer_ficha

_MARCA = "mlsas_version"


def _mlflow(p: Proyecto) -> Any:
    """Importa MLflow sin telemetría y lo apunta al servidor o a la base local."""
    os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    os.environ.setdefault("MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR", "false")
    try:
        import mlflow
    except ImportError as error:
        raise DependenciaFaltante("mlflow", "anotar modelos", "kit-ml-sas[mlflow]") from error
    import logging

    logging.getLogger("mlflow").setLevel(logging.ERROR)
    logging.getLogger("alembic").setLevel(logging.ERROR)
    local = not os.environ.get("MLFLOW_TRACKING_URI")
    artefactos = None
    if local:
        from sqlalchemy.engine import URL

        carpeta = p.estado / "mlflow"
        carpeta.mkdir(parents=True, exist_ok=True)
        base = URL.create("sqlite", database=(carpeta / "mlflow.db").as_posix())
        mlflow.set_tracking_uri(base.render_as_string())
        artefactos = (carpeta / "artefactos").as_uri()
    if mlflow.get_experiment_by_name(p.experimento) is None:
        mlflow.create_experiment(p.experimento, artifact_location=artefactos)
    mlflow.set_experiment(p.experimento)
    return mlflow


def _carpeta(p: Proyecto, version: str) -> Path:
    candidato = p.ruta("modelos", "candidatos", version)
    if (candidato / "ficha.json").is_file():
        return candidato
    actual = campeon.leer(p)
    if actual and actual["version"] == version:
        return campeon.carpeta(p, actual)
    raise ErrorModelo(f"No existe el modelo {version}.", "Mira los que hay con: mlsas modelos")


def registrar(p: Proyecto, version: str) -> dict[str, Any]:
    """Anota ``version`` y le pone el alias que le toca. Repetirlo no crea duplicados."""
    carpeta = _carpeta(p, version)
    ficha = leer_ficha(carpeta)
    actual = campeon.leer(p)
    es_campeon = bool(actual and actual["version"] == version)
    mlflow = _mlflow(p)
    cliente = mlflow.MlflowClient()
    nombre = p.nombre_registro
    try:
        previa = _buscar(cliente, nombre, version)
        numero = previa or _crear(p, mlflow, carpeta, ficha, nombre, version)
        etiquetas = {
            _MARCA: version,
            "veredicto": ficha.get("veredicto") or "",
            "entrenado_hasta": ficha.get("entrenado_hasta") or "",
            "sha256": ficha.get("sha256") or "",
        }
        if es_campeon and actual:
            aprobacion = actual.get("aprobacion") or {}
            etiquetas |= {
                "aprobado_por": aprobacion.get("por") or aprobacion.get("medio") or "",
                "aprobado_el": aprobacion.get("fecha") or "",
            }
        for clave, valor in etiquetas.items():
            cliente.set_model_version_tag(nombre, numero, clave, str(valor))
        alias = _poner_alias(cliente, nombre, numero, es_campeon)
    except mlflow.exceptions.MlflowException as error:
        raise ErrorMLSAS(
            f"MLflow no aceptó el registro: {str(error).splitlines()[0]}",
            "Revisa MLFLOW_TRACKING_URI y que tu usuario pueda escribir en ese servidor.",
        ) from error
    return {
        "version": version,
        "modelo": nombre,
        "numero": int(numero),
        "alias": alias,
        "nuevo": previa is None,
        "servidor": _sin_clave(mlflow.get_tracking_uri()),
    }


def _buscar(cliente: Any, nombre: str, version: str) -> str | None:
    for encontrada in cliente.search_model_versions(f"name='{nombre}'"):
        if (encontrada.tags or {}).get(_MARCA) == version:
            return str(encontrada.version)
    return None


def _crear(
    p: Proyecto, mlflow: Any, carpeta: Path, ficha: dict[str, Any], nombre: str, version: str
) -> str:
    reporte = p.carpeta_reporte("entrenamiento", version)
    resultados = {}
    if (reporte / "resultados.json").is_file():
        resultados = json.loads((reporte / "resultados.json").read_text(encoding="utf-8"))
    with mlflow.start_run(run_name=version):
        mlflow.set_tags({_MARCA: version, "caso": p.nombre, "version_kit": __version__})
        mlflow.log_params(_parametros(p, ficha, resultados))
        medidas = _medidas(ficha, resultados)
        if medidas:
            mlflow.log_metrics(medidas)
        for archivo in ("reporte.html", "resumen.md", "resultados.json"):
            if (reporte / archivo).is_file():
                mlflow.log_artifact(str(reporte / archivo), "entrenamiento")
        # loader_module: MLflow guarda nuestra carpeta tal cual y la abre con _load_pyfunc,
        # sin volver a serializar el modelo.
        anotado = mlflow.pyfunc.log_model(
            name="modelo",
            loader_module=__name__,
            data_path=str(carpeta),
            pip_requirements=_requisitos(carpeta),
            registered_model_name=nombre,
        )
    return str(anotado.registered_model_version)


def _requisitos(carpeta: Path) -> list[str]:
    archivo = carpeta / "requisitos.txt"
    lineas = archivo.read_text(encoding="utf-8").splitlines() if archivo.is_file() else []
    return [x.strip() for x in lineas if x.strip() and not x.startswith("#")] or ["scikit-learn"]


def _parametros(p: Proyecto, ficha: dict[str, Any], r: dict[str, Any]) -> dict[str, Any]:
    return {
        "tipo": p.tipo,
        "algoritmo": ficha.get("candidato"),
        "entrenado_hasta": ficha.get("entrenado_hasta"),
        "horizonte": p.validacion.horizonte if p.es_pronostico else 0,
        "validacion": f"{p.validacion.esquema}, {p.validacion.cortes} + {p.validacion.prueba}",
        "linea_base": p.linea_base.metodo,
        "filas": (r.get("datos") or {}).get("filas"),
        "datos_sha256": (r.get("datos") or {}).get("sha256"),
    }


def _medidas(ficha: dict[str, Any], r: dict[str, Any]) -> dict[str, float]:
    """Prueba, validación y línea base, con nombres que se ordenan juntos en la página."""
    medidas: dict[str, Any] = {}
    if r:
        ganador = next((c for c in r["candidatos"] if c["nombre"] == r["ganador"]), {})
        for grupo, valores in (
            ("prueba", r["prueba"]),
            ("validacion", ganador.get("validacion", {})),
            ("linea_base", r["linea_base"]["prueba"]),
        ):
            medidas |= {f"{grupo}_{k}": v for k, v in valores.items()}
    elif ficha.get("metrica"):
        m = ficha["metrica"]
        medidas = {
            f"prueba_{m['nombre']}": m.get("valor"),
            f"linea_base_{m['nombre']}": m.get("linea_base"),
        }
    return {k: float(v) for k, v in medidas.items() if v is not None and math.isfinite(float(v))}


def _poner_alias(cliente: Any, nombre: str, numero: str, es_campeon: bool) -> str:
    alias = dict(cliente.get_registered_model(nombre).aliases or {})
    if not es_campeon:
        cliente.set_registered_model_alias(nombre, "challenger", numero)
        return "challenger"
    antes = str(alias.get("champion") or "")
    if antes and antes != str(numero):
        cliente.set_registered_model_alias(nombre, "previous", antes)
    cliente.set_registered_model_alias(nombre, "champion", numero)
    if str(alias.get("challenger") or "") == str(numero):
        cliente.delete_registered_model_alias(nombre, "challenger")
    return "champion"


def _sin_clave(direccion: str) -> str:
    """Quita usuario y clave de la dirección del servidor antes de mostrarla."""
    from urllib.parse import urlsplit, urlunsplit

    partes = urlsplit(direccion)
    if "@" not in partes.netloc:
        return direccion
    return urlunsplit(partes._replace(netloc=partes.netloc.rsplit("@", 1)[1]))


def como_texto(r: dict[str, Any]) -> str:
    filas = [
        ["modelo", f"{r['modelo']} v{r['numero']}"],
        ["alias", r["alias"]],
        ["versión del kit", r["version"]],
        ["servidor", r["servidor"]],
        ["estado", "anotado ahora" if r["nuevo"] else "ya estaba; se actualizó el alias"],
    ]
    return salida.tabla(["MLflow", ""], filas)


# --- uso desde MLflow -----------------------------------------------------------------------


class _ParaMLflow:
    """El modelo como lo espera ``mlflow.pyfunc``: recibe la tabla base y devuelve predicciones."""

    def __init__(self, modelo: Modelo) -> None:
        self.modelo = modelo

    def predict(self, tabla: Any, params: dict[str, Any] | None = None) -> Any:
        from . import datos
        from .periodos import Periodo

        receta = self.modelo.receta
        d = receta.datos
        base = datos.normalizar(d, tabla)
        if params and params.get("corte"):
            corte = Periodo.desde_texto(params["corte"], d.frecuencia, d.inicio_semana)
        else:
            corte = datos.periodo_de(d, base[d.fecha].max())
        return self.modelo.predecir(receta.preparar(base), corte)


def _load_pyfunc(ruta: str) -> _ParaMLflow:
    """Lo llama MLflow al abrir un modelo guardado por :func:`registrar`."""
    return _ParaMLflow(cargar(Path(ruta)))
