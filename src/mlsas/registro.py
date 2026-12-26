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

import contextlib
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any

from . import __version__, campeon, salida
from .config import Proyecto
from .errores import DependenciaFaltante, ErrorMLSAS
from .modelo import Modelo, cargar, leer_ficha

_MARCA = "mlsas_version"
VERSION_MLFLOW = ">=3.9,<4"  # la misma del extra 'mlflow' en pyproject.toml


def _importar() -> Any:
    """MLflow sin telemetría ni mensajes que no le sirven a la persona."""
    os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    os.environ.setdefault("MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR", "false")
    try:
        import mlflow
        import sqlalchemy  # noqa: F401  mlflow-skinny no lo trae y la base local lo necesita
    except ImportError as error:
        raise DependenciaFaltante(
            "mlflow",
            "anotar modelos",
            f'Instálalo con: python -m pip install "mlflow{VERSION_MLFLOW}". Es opcional: sin él, '
            "los modelos y su historia quedan en git, y puedes seguir con mlsas proponer.",
        ) from error
    import logging

    logging.getLogger("mlflow").setLevel(logging.ERROR)
    logging.getLogger("alembic").setLevel(logging.ERROR)
    return mlflow


def _conectar(p: Proyecto, mlflow: Any) -> None:
    """Apunta MLflow al servidor, o a la base local, y elige el experimento del proyecto."""
    artefactos = None
    servidor = os.environ.get("MLFLOW_TRACKING_URI")
    if not servidor:
        from sqlalchemy.engine import URL

        carpeta = p.estado / "mlflow"
        carpeta.mkdir(parents=True, exist_ok=True)
        base = URL.create("sqlite", database=(carpeta / "mlflow.db").as_posix())
        servidor = base.render_as_string()
        artefactos = (carpeta / "artefactos").as_uri()
    mlflow.set_tracking_uri(servidor)
    # Sin esto, un servidor caído tarda más de diez minutos en fallar. Sólo vale para el primer
    # contacto: subir el modelo sí puede tardar.
    paciencia = {"MLFLOW_HTTP_REQUEST_TIMEOUT": "10", "MLFLOW_HTTP_REQUEST_MAX_RETRIES": "1"}
    propias = {k: v for k, v in paciencia.items() if k not in os.environ}
    os.environ.update(propias)
    try:
        existe = mlflow.get_experiment_by_name(p.experimento)
    finally:
        for clave in propias:
            del os.environ[clave]
    if existe is None:
        mlflow.create_experiment(p.experimento, artifact_location=artefactos)
    mlflow.set_experiment(p.experimento)


def registrar(p: Proyecto, version: str) -> dict[str, Any]:
    """Anota ``version`` y le pone el alias que le toca. Repetirlo no crea duplicados."""
    actual = campeon.leer(p)
    es_campeon = bool(actual and actual["version"] == version)
    if actual and es_campeon:
        campeon.cargar(p)  # sólo se anota como aprobado el archivo que se aprobó
        carpeta = campeon.carpeta(p, actual)
    else:
        _, _, carpeta = campeon.abrir_candidato(p, version)
    ficha = leer_ficha(carpeta)
    mlflow = _importar()
    try:
        # MLflow escribe avisos en la salida estándar, donde --json sólo admite el resultado.
        with contextlib.redirect_stdout(sys.stderr):
            return _registrar(p, mlflow, version, carpeta, ficha, actual if es_campeon else None)
    except mlflow.exceptions.MlflowException as error:
        detalle = re.sub(r"://[^/@\s]+@", "://", str(error).splitlines()[0])
        if len(detalle) > 300:
            detalle = detalle[:300] + "..."
        raise ErrorMLSAS(
            f"MLflow no aceptó el registro: {detalle}",
            "Revisa que MLFLOW_TRACKING_URI sea la dirección correcta, que el servidor esté "
            "encendido y que tu usuario pueda escribir en él. Los nombres de la sección registro "
            "de proyecto.yaml no pueden llevar / ni :",
        ) from error


def _registrar(
    p: Proyecto,
    mlflow: Any,
    version: str,
    carpeta: Path,
    ficha: dict[str, Any],
    aprobado: dict[str, Any] | None,
) -> dict[str, Any]:
    _conectar(p, mlflow)
    cliente = mlflow.MlflowClient()
    nombre = p.nombre_registro
    previa = _buscar(cliente, nombre, version)
    numero = previa or _crear(p, mlflow, carpeta, ficha, nombre, version)
    etiquetas = {
        _MARCA: version,
        "veredicto": ficha.get("veredicto") or "",
        "entrenado_hasta": ficha.get("entrenado_hasta") or "",
        "sha256": ficha.get("sha256") or "",
    }
    if aprobado:
        aprobacion = aprobado.get("aprobacion") or {}
        etiquetas |= {
            "aprobado_por": aprobacion.get("por") or aprobacion.get("medio") or "",
            "aprobado_el": aprobacion.get("fecha") or "",
        }
    for clave, valor in etiquetas.items():
        cliente.set_model_version_tag(nombre, numero, clave, str(valor))
    return {
        "version": version,
        "modelo": nombre,
        "numero": int(numero),
        "alias": _poner_alias(cliente, nombre, numero, aprobado is not None),
        "nuevo": previa is None,
        "servidor": _sin_clave(mlflow.get_tracking_uri()),
    }


def _buscar(cliente: Any, nombre: str, version: str) -> str | None:
    comilla = '"' if "'" in nombre else "'"
    for encontrada in cliente.search_model_versions(f"name={comilla}{nombre}{comilla}"):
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
