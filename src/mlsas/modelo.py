"""Un modelo es una receta más lo que aprendió.

La :class:`Receta` guarda todo lo que hace falta para volver a entrenar igual con otros datos:
columnas, algoritmo, parámetros y el texto de ``src/variables.py``. El :class:`Modelo` guarda
además el estimador entrenado. Viajan juntos en un archivo, y ese archivo sólo se abre si su
huella SHA-256 es la esperada: abrir un ``.joblib`` ajeno equivale a ejecutar un programa.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
from dataclasses import asdict, dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

import pandas as pd

from . import __version__, salida, variables
from .config import Datos, Proyecto
from .errores import ErrorModelo
from .periodos import Periodo
from .pronostico import TEMPORADA, Ajustes, Panel, Pronosticador
from .tabular import EstimadorTabular

FORMATO = 1
ARCHIVO = "modelo.joblib"
_PAQUETES = ("numpy", "pandas", "scikit-learn", "lightgbm", "joblib")


@dataclass
class Receta:
    """Cómo se construye el modelo, sin los datos."""

    tipo: str
    datos: Datos
    candidato: str
    codigo_variables: str = variables.SIN_VARIABLES
    parametros: dict[str, Any] = field(default_factory=dict)
    transformacion: str = "ninguna"
    semilla: int = 42
    horizonte: int = 1
    temporada: int = 0
    excluir: list[str] = field(default_factory=list)

    @classmethod
    def desde_proyecto(cls, p: Proyecto, candidato: str, codigo: str | None = None) -> Receta:
        # La estimación actual del negocio es la vara de medir, no una variable del modelo.
        excluir = [p.linea_base.columna] if p.linea_base.columna else []
        return cls(
            tipo=p.tipo,
            datos=p.datos,
            candidato=candidato,
            codigo_variables=variables.leer_codigo(p) if codigo is None else codigo,
            parametros=dict(p.modelo.parametros.get(candidato) or {}),
            transformacion=p.modelo.transformacion,
            semilla=p.modelo.semilla,
            horizonte=p.validacion.horizonte if p.es_pronostico else 0,
            temporada=p.linea_base.periodo or TEMPORADA.get(p.datos.frecuencia, 0),
            excluir=excluir,
        )

    @property
    def es_pronostico(self) -> bool:
        return self.tipo == "pronostico"

    @property
    def llave(self) -> list[str]:
        return [*self.datos.entidad, self.datos.fecha]

    def ajustes(self) -> Ajustes:
        """La parte de la receta que usa el motor de pronóstico."""
        d = self.datos
        fuera = {*d.excluir, *self.excluir}
        return Ajustes(
            entidad=list(d.entidad),
            fecha=d.fecha,
            objetivo=d.objetivo,
            frecuencia=d.frecuencia,
            inicio_semana=d.inicio_semana,
            horizonte=self.horizonte,
            temporada=self.temporada,
            categoricas=[c for c in d.categoricas if c not in fuera],
            conocidas_futuro=[c for c in d.conocidas_futuro if c not in fuera],
            excluir=sorted(fuera),
            rellenar=d.rellenar,
            vigencia=d.vigencia,
            transformacion=self.transformacion,
            semilla=self.semilla,
        )

    def preparar(self, df: pd.DataFrame) -> pd.DataFrame:
        """Agrega las variables del proyecto a la base ya normalizada."""
        return variables.aplicar(self.codigo_variables, self.datos, df)

    def entrenar(self, preparada: pd.DataFrame, hasta: Periodo) -> Modelo:
        """Entrena con lo ocurrido hasta ``hasta``, ese período incluido."""
        if self.es_pronostico:
            panel = Panel(preparada, self.ajustes(), hasta)
            estimador: Pronosticador | EstimadorTabular = Pronosticador(
                self.ajustes(), self.candidato, self.parametros
            ).ajustar(panel)
        else:
            pasadas = preparada[self.datos.fecha] <= pd.Timestamp(hasta.inicio)
            estimador = self.entrenar_filas(preparada[pasadas])
        return Modelo(self, estimador, hasta)

    def entrenar_filas(self, filas: pd.DataFrame) -> EstimadorTabular:
        """Entrena un modelo tabular con las filas dadas."""
        estimador = EstimadorTabular(
            self.datos,
            self.tipo,
            self.candidato,
            self.transformacion,
            self.semilla,
            self.parametros,
            tuple(self.excluir),
        )
        X, objetivo = estimador.preparar(filas)
        del filas  # con millones de filas, la tabla y la matriz juntas pueden no caber
        return estimador.ajustar(X, objetivo)


@dataclass
class Modelo:
    """Una receta ya entrenada."""

    receta: Receta
    estimador: Any
    entrenado_hasta: Periodo
    version: str = ""
    referencia: dict[str, Any] = field(default_factory=dict)
    formato: int = FORMATO
    version_kit: str = __version__

    def predecir(self, preparada: pd.DataFrame, corte: Periodo) -> pd.DataFrame:
        """Predicciones hechas «parado» al cierre de ``corte``.

        En pronóstico son los períodos siguientes de cada serie; en regresión y clasificación,
        las filas de ese período.
        """
        if self.receta.es_pronostico:
            return self.estimador.predecir(Panel(preparada, self.estimador.a, corte))
        d = self.receta.datos
        filas = preparada[preparada[d.fecha] == pd.Timestamp(corte.inicio)]
        if filas.empty:
            raise ErrorModelo(
                f"La base no tiene filas del corte {corte}.", "Extrae ese corte: mlsas extraer"
            )
        return self.estimador.predecir(filas)

    # --- disco ------------------------------------------------------------------------

    def guardar(self, carpeta: Path, ficha: dict[str, Any] | None = None) -> str:
        """Escribe ``modelo.joblib``, ``ficha.json`` y ``requisitos.txt``. Devuelve la huella."""
        import joblib

        carpeta.mkdir(parents=True, exist_ok=True)
        temporal = carpeta / f"{ARCHIVO}.tmp"
        joblib.dump(self, temporal, compress=3)
        salida.insistir(lambda: os.replace(temporal, carpeta / ARCHIVO))
        huella = sha256(carpeta / ARCHIVO)
        usadas = versiones()
        contenido = {
            "version": self.version,
            "sha256": huella,
            "formato": self.formato,
            "version_kit": self.version_kit,
            "tipo": self.receta.tipo,
            "candidato": self.receta.candidato,
            "entrenado_hasta": str(self.entrenado_hasta),
            "versiones": usadas,
            "receta": {
                k: v for k, v in asdict(self.receta).items() if k not in ("codigo_variables",)
            },
            "variables_sha256": sha256_texto(self.receta.codigo_variables),
            **(ficha or {}),
        }
        salida.volcar_json(contenido, carpeta / "ficha.json")
        (carpeta / "variables.py").write_text(
            self.receta.codigo_variables, encoding="utf-8", newline="\n"
        )
        fijos = [f"{n}=={v}" for n, v in usadas.items() if n in _PAQUETES]
        if self.receta.candidato != "lightgbm":
            fijos = [x for x in fijos if not x.startswith("lightgbm")]
        (carpeta / "requisitos.txt").write_text(
            "# Versiones con las que se entrenó este modelo. Instálalas donde vaya a correr.\n"
            + "\n".join(fijos)
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return huella


def cargar(carpeta: Path, huella: str | None = None) -> Modelo:
    """Abre un modelo guardado después de comprobar su huella y las versiones instaladas."""
    archivo = carpeta / ARCHIVO
    if not archivo.is_file():
        raise ErrorModelo(f"No existe el modelo {archivo}.")
    ficha = leer_ficha(carpeta)
    esperada = huella or ficha.get("sha256")
    contenido = archivo.read_bytes()
    if not esperada or hashlib.sha256(contenido).hexdigest() != esperada:
        raise ErrorModelo(
            f"La huella de {archivo.name} en {carpeta} no coincide con la registrada.",
            "El archivo cambió después de aprobarse (o git le cambió los fines de línea). "
            "No se abre: recupera el original con git o vuelve a entrenar.",
        )
    _exigir_versiones(ficha.get("versiones") or {}, str(ficha.get("candidato", "")), carpeta)

    import joblib

    try:
        modelo = joblib.load(io.BytesIO(contenido))
    except Exception as error:
        raise ErrorModelo(
            f"No se pudo abrir el modelo: {type(error).__name__}: {error}",
            _instalar_versiones(carpeta),
        ) from error
    if not isinstance(modelo, Modelo) or modelo.formato != FORMATO:
        raise ErrorModelo(
            "El archivo no es un modelo de esta versión del kit.",
            f"Se guardó con mlsas {ficha.get('version_kit', '?')} y aquí hay {__version__}.",
        )
    return modelo


def leer_ficha(carpeta: Path) -> dict[str, Any]:
    ruta = carpeta / "ficha.json"
    if not ruta.is_file():
        return {}
    try:
        ficha = json.loads(ruta.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ErrorModelo(f"{ruta} está dañado: {error}", "Recupéralo con git.") from error
    return ficha if isinstance(ficha, dict) else {}


def _instalar_versiones(carpeta: Path) -> str:
    archivo = (carpeta / "requisitos.txt").as_posix()
    return f'Instala las versiones con que se entrenó: python -m pip install -r "{archivo}"'


def _exigir_versiones(guardadas: dict[str, str], candidato: str, carpeta: Path) -> None:
    """scikit-learn no garantiza abrir modelos de otra versión: puede abrir y predecir mal."""
    aqui = versiones()
    distintas = []
    for paquete, partes in (("scikit-learn", 2), ("numpy", 1), ("lightgbm", 1)):
        if paquete == "lightgbm" and candidato != "lightgbm":
            continue
        antes, ahora = guardadas.get(paquete, ""), aqui.get(paquete, "")
        if antes and antes.split(".")[:partes] != ahora.split(".")[:partes]:
            distintas.append(f"{paquete} {antes} (aquí: {ahora or 'no instalado'})")
    if distintas:
        raise ErrorModelo(
            f"El modelo se entrenó con otras versiones: {', '.join(distintas)}.",
            _instalar_versiones(carpeta),
        )


def versiones() -> dict[str, str]:
    """Versiones de Python y de los paquetes que afectan el resultado."""
    encontradas = {"python": platform.python_version()}
    for paquete in _PAQUETES:
        try:
            encontradas[paquete] = metadata.version(paquete)
        except metadata.PackageNotFoundError:
            continue
    return encontradas


def sha256(ruta: Path) -> str:
    """Huella SHA-256 de un archivo."""
    resumen = hashlib.sha256()
    with ruta.open("rb") as archivo:
        for bloque in iter(lambda: archivo.read(1 << 20), b""):
            resumen.update(bloque)
    return resumen.hexdigest()


def sha256_texto(texto: str) -> str:
    """Huella de un texto, igual en Windows y en Linux."""
    return hashlib.sha256(texto.replace("\r\n", "\n").encode("utf-8")).hexdigest()
