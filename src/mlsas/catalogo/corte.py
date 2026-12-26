"""El corte de una tabla: qué días abarca y cómo se escribe el filtro para cada tipo de columna.

Cada tabla guarda la fecha a su manera (fecha de SAS, fecha con hora, 202611 como número o como
texto, o en el nombre de la tabla). Usar el filtro de otro tipo no da error: da cero filas.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from ..errores import ErrorConfiguracion
from ..periodos import Periodo, fecha_sas
from .nombres import miembro

_MESES = {"mes": 1, "trimestre": 3, "anio": 12}
_PERIODO = {"dia": "diaria", "semana": "semanal"}
_NOMBRE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")

# Con las variables macro que define «mlsas extraer» antes de cada programa.
_EN_PROGRAMAS = {
    "fecha_sas": "{c} between &DESDE and &HASTA",
    "fecha_hora_sas": "{c} >= &DESDE_DT and {c} < &HASTA_DT",
    "yyyymm_num": "{c} between &DESDE_AAAAMM and &HASTA_AAAAMM",
    "yyyymm_char": '{c} between "&DESDE_AAAAMM" and "&HASTA_AAAAMM"',
    "yyyymmdd_num": (
        "{c} between %sysfunc(putn(&DESDE, yymmddn8.)) and %sysfunc(putn(&HASTA, yymmddn8.))"
    ),
}


@dataclass(frozen=True)
class Rango:
    """Un corte, del primer día al último (ambos incluidos)."""

    desde: date
    hasta: date
    granularidad: str = "mes"
    inicio_semana: str = "lunes"

    @property
    def etiqueta(self) -> str:
        if self.granularidad == "mes":
            return f"{self.desde:%Y-%m}"
        if self.granularidad == "trimestre":
            return f"{self.desde.year}-T{(self.desde.month + 2) // 3}"
        if self.granularidad == "anio":
            return f"{self.desde.year}"
        return self.desde.isoformat()

    def mover(self, n: int) -> Rango:
        """El corte ``n`` posiciones después, o antes si es negativo."""
        if self.granularidad in _PERIODO:
            periodo = Periodo(self.desde, _PERIODO[self.granularidad], self.inicio_semana).mas(n)
            return Rango(periodo.inicio, periodo.fin, self.granularidad, self.inicio_semana)
        meses = _MESES[self.granularidad]
        primero = Periodo(self.desde, "mensual").mas(n * meses)
        return Rango(primero.inicio, primero.mas(meses - 1).fin, self.granularidad)


def interpretar(texto: str, granularidad: str = "mes", inicio_semana: str = "lunes") -> Rango:
    """Lee ``2026-11``, ``202611``, ``2026-11-30``, ``2026-T4`` o ``2026``."""
    texto = str(texto).strip().upper()
    if granularidad in _PERIODO:
        periodo = Periodo.desde_texto(texto, _PERIODO[granularidad], inicio_semana)
        return Rango(periodo.inicio, periodo.fin, granularidad, inicio_semana)
    meses = _MESES.get(granularidad, 1)
    if trimestre := re.fullmatch(r"(\d{4})-?[TQ]([1-4])", texto):
        texto = f"{trimestre[1]}{3 * int(trimestre[2]):02d}"
    elif granularidad == "anio" and re.fullmatch(r"\d{4}", texto):
        texto += "01"
    mes = Periodo.desde_texto(texto, "mensual")
    primero = mes.mas(-((mes.inicio.month - 1) % meses))
    clase = granularidad if granularidad in _MESES else "mes"
    return Rango(primero.inicio, primero.mas(meses - 1).fin, clase)


def nombre_sas(columna: str) -> str:
    """El nombre tal cual, o como ``'Mi columna'n`` si trae espacios o acentos."""
    if _NOMBRE.fullmatch(columna):
        return columna
    return "'" + columna.replace("'", "''") + "'n"


def condicion(columna: str, tipo: str, rango: Rango) -> str:
    """Filtro de PROC SQL que deja sólo ese corte. No usa funciones, para aprovechar índices."""
    c = nombre_sas(columna) if columna else ""
    if tipo == "fecha_sas":
        return f"{c} between {fecha_sas(rango.desde)} and {fecha_sas(rango.hasta)}"
    if tipo == "fecha_hora_sas":
        desde, despues = rango.desde, rango.hasta + timedelta(days=1)
        return f"{c} >= {_fecha_hora(desde)} and {c} < {_fecha_hora(despues)}"
    if tipo in ("yyyymm_num", "yyyymm_char", "yyyymmdd_num"):
        forma = "%Y%m%d" if tipo == "yyyymmdd_num" else "%Y%m"
        comilla = "'" if tipo == "yyyymm_char" else ""
        inicio, fin = (f"{comilla}{d:{forma}}{comilla}" for d in (rango.desde, rango.hasta))
        return f"{c} = {inicio}" if inicio == fin else f"{c} between {inicio} and {fin}"
    if tipo in ("nombre_tabla", "sin_corte"):
        return "1=1"
    raise ErrorConfiguracion(f"No conozco el tipo de corte '{tipo}'.", "Corrige la ficha.")


def _fecha_hora(dia: date) -> str:
    return fecha_sas(dia).replace("'d", ":00:00:00'dt")


def en_programas(tabla: str, columna: str, tipo: str) -> str:
    """El filtro que va en un programa del proyecto, con las variables que da el kit."""
    if tipo == "nombre_tabla":
        return f"una tabla por fecha: {miembro(tabla, '&CORTE')}"
    if tipo in _EN_PROGRAMAS and columna:
        return _EN_PROGRAMAS[tipo].format(c=nombre_sas(columna))
    return ""
