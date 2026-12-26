"""Nombres de tablas: cómo se escriben, en qué archivo van y cuándo varias son la misma.

Muchas librerías guardan una tabla por mes: ``CLIENTES_202609``, ``CLIENTES_202610``... Son una
sola cosa con muchos cortes, así que comparten una ficha: ``CLIENTES_{AAAAMM}``.
"""

from __future__ import annotations

import re
from typing import Any

from ..errores import ErrorConfiguracion
from .texto import plano

_TABLA = re.compile(r"([A-Za-z_][A-Za-z0-9_]{0,7})\.([^\\/:*?\"<>|\r\n]{1,60})")
_FECHA = r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])?"
_MENSUAL = re.compile(rf"(.*[^0-9])({_FECHA})")
_VARIABLE = re.compile(rf"(?:{_FECHA}|\{{?(?:AAAA|YYYY)MM(?:DD)?\}}?|(?:&+\w+\.?)+)$")
# Windows no deja crear archivos que empiecen con estos nombres, tengan la extensión que tengan.
_RESERVADOS = {
    *("con", "prn", "aux", "nul"),
    *(f"{puerto}{n}" for puerto in ("com", "lpt") for n in range(1, 10)),
}


def separar(tabla: str) -> tuple[str, str]:
    """``"dwh.clientes"`` -> ``("DWH", "CLIENTES")``."""
    partes = _TABLA.fullmatch(str(tabla or "").strip())
    if not partes:
        raise ErrorConfiguracion(
            f"'{tabla}' no es un nombre de tabla.",
            "Escríbelo como LIBRERIA.TABLA, por ejemplo VENTAS.DETALLE.",
        )
    return partes[1].upper(), partes[2].upper()


def nombre_archivo(tabla: str) -> str:
    """Nombre de archivo sin extensión: ``dwh.clientes_aaaamm`` para ``DWH.CLIENTES_{AAAAMM}``."""
    libreria, nombre = (plano(parte) for parte in separar(tabla))
    if libreria in _RESERVADOS:
        libreria = f"_{libreria}"
    return f"{libreria}." + re.sub(r"[^a-z0-9_]+", "_", re.sub(r"[{}]", "", nombre))


def generalizar(nombre: str) -> str:
    """Cambia el mes del final por ``{}``: así ``X_202611``, ``X_AAAAMM`` y ``X_&MES`` coinciden."""
    return _VARIABLE.sub("{}", nombre.upper())


def es_familia(tabla: str) -> bool:
    return tabla.endswith("}")


def miembro(tabla: str, periodo: str) -> str:
    """La tabla de un mes: ``DWH.CLIENTES_{AAAAMM}`` y ``202611`` -> ``DWH.CLIENTES_202611``."""
    return re.sub(r"\{\w+\}$", periodo, tabla)


def agrupar(tablas: list[dict[str, Any]], minimo: int = 3) -> list[dict[str, Any]]:
    """Junta las tablas mensuales (o diarias) en una sola entrada por familia.

    La entrada lleva las columnas de la más reciente y, en ``desde``, el primer mes en que existe
    cada columna que no estuvo siempre. Con menos de ``minimo`` tablas no se agrupa: dos nombres
    parecidos pueden ser casualidad.
    """
    familias: dict[tuple[str, str, int], list[tuple[str, dict[str, Any]]]] = {}
    salida: list[dict[str, Any]] = []
    for tabla in tablas:
        libreria, nombre = separar(tabla["tabla"])
        partes = _MENSUAL.fullmatch(nombre)
        if partes and partes[1].strip("_"):
            familias.setdefault((libreria, partes[1], len(partes[2])), []).append(
                (partes[2], tabla)
            )
        else:
            salida.append(tabla)
    for (libreria, prefijo, largo), grupo in familias.items():
        if len(grupo) < minimo:
            salida += [tabla for _, tabla in grupo]
            continue
        grupo.sort(key=lambda par: par[0])
        nombre = f"{libreria}.{prefijo}{{{'AAAAMM' if largo == 6 else 'AAAAMMDD'}}}"
        salida.append(_familia(nombre, grupo))
    return salida


def _familia(nombre: str, grupo: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    periodos = [periodo for periodo, _ in grupo]
    presentes = [{c["columna"] for c in tabla["columnas"]} for _, tabla in grupo]
    columnas = []
    for columna in grupo[-1][1]["columnas"]:
        faltan = [i for i, nombres in enumerate(presentes) if columna["columna"] not in nombres]
        columnas.append({**columna, "desde": periodos[faltan[-1] + 1] if faltan else ""})
    return {
        **grupo[-1][1],
        "tabla": nombre,
        "columnas": columnas,
        "miembros": f"{periodos[0]}..{periodos[-1]} ({len(periodos)})",
        "periodos": [{"periodo": p, "filas": t.get("filas")} for p, t in grupo],
        "nombres": [t["tabla"] for _, t in grupo],
    }
