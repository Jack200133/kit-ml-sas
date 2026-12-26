"""YAML sin sorpresas: todo valor se lee como texto.

El YAML normal convierte ``NO`` en falso, ``01`` en 1 y ``1:1`` en 61. En un catálogo de SAS eso
cambia códigos sin avisar. Aquí sólo ``null``, ``~`` y el vacío dejan de ser texto.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from ..errores import ErrorConfiguracion
from .texto import recortar, una_linea

_NULO = "tag:yaml.org,2002:null"


class ErrorYaml(ErrorConfiguracion):
    """El texto no es YAML; ``linea`` cuenta desde el principio del archivo."""

    def __init__(self, linea: int, mensaje: str, que_hacer: str) -> None:
        super().__init__(f"línea {linea}: {mensaje}", que_hacer)
        self.linea = linea


class _Repetida(yaml.constructor.ConstructorError):
    """La misma clave aparece dos veces. PyYAML lo acepta y se queda con la última."""


class _Lector(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    """Cargador seguro que no interpreta números, fechas ni ``sí``/``no``."""


_Lector.yaml_implicit_resolvers = {
    letra: nulos
    for letra, reglas in yaml.SafeLoader.yaml_implicit_resolvers.items()
    if (nulos := [regla for regla in reglas if regla[0] == _NULO])
}


def _mapa(lector: Any, nodo: Any, deep: bool = False) -> dict[Any, Any]:
    salida: dict[Any, Any] = {}
    for nodo_clave, nodo_valor in nodo.value:
        clave = lector.construct_object(nodo_clave, deep=True)
        if clave in salida:
            raise _Repetida(None, None, str(clave), nodo_clave.start_mark)
        salida[clave] = lector.construct_object(nodo_valor, deep=True)
    return salida


_Lector.add_constructor("tag:yaml.org,2002:map", _mapa)


def leer(texto: str, lineas_antes: int = 0) -> dict[str, Any]:
    """Lee un mapa YAML. ``lineas_antes`` son las que el archivo trae antes de ``texto``."""
    try:
        datos = yaml.load(texto, Loader=_Lector)
    except yaml.MarkedYAMLError as error:
        marca = error.problem_mark or error.context_mark
        indice = marca.line if marca else 0
        raise _explicar(error, texto, indice, indice + 1 + lineas_antes) from error
    except yaml.YAMLError as error:
        raise ErrorYaml(
            1 + lineas_antes, "hay un carácter que YAML no acepta", "Bórralo."
        ) from error
    if datos is None:
        return {}
    if not isinstance(datos, dict):
        raise ErrorYaml(
            1 + lineas_antes, "se esperaban campos «nombre: valor»", "Escribe un campo por línea."
        )
    return datos


def _explicar(error: yaml.MarkedYAMLError, texto: str, indice: int, linea: int) -> ErrorYaml:
    if isinstance(error, _Repetida):
        return ErrorYaml(linea, f"el campo '{error.problem}' está repetido", "Deja uno solo.")
    lineas = texto.splitlines()
    escrita = lineas[indice] if indice < len(lineas) else ""
    if "\t" in escrita[: len(escrita) - len(escrita.lstrip())]:
        return ErrorYaml(
            linea, "la sangría tiene un tabulador", "Reemplázalo por espacios: YAML no los acepta."
        )
    return ErrorYaml(
        linea,
        f"no se entiende «{recortar(una_linea(escrita), 60)}»",
        "Si el valor lleva comillas, dos puntos o #, ponlo entero entre comillas dobles. Revisa "
        "también la línea anterior: puede faltar cerrar una comilla, un corchete o una llave.",
    )


_SENCILLO = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_ESPECIALES = {"null", "true", "false", "yes", "no", "on", "off", "y", "n"}


def escalar(valor: Any) -> str:
    """Escribe un valor en una línea. Ante la duda, entre comillas dobles."""
    if valor is None:
        return "null"
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, (int, float)):
        return str(valor)
    if isinstance(valor, (list, tuple)):
        return "[" + ", ".join(escalar(v) for v in valor) + "]"
    if isinstance(valor, dict):
        return "{" + ", ".join(f"{k}: {escalar(v)}" for k, v in valor.items()) + "}"
    texto = una_linea(valor)
    if _SENCILLO.fullmatch(texto) and texto.lower() not in _ESPECIALES:
        return texto
    return '"' + texto.replace("\\", "\\\\").replace('"', '\\"') + '"'
