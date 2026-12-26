"""Un SAS de mentira, sobre SQLite, para practicar sin servidor y para las pruebas.

Entiende ``PROC SQL`` y variables macro sencillas, y contesta con una bitácora igual a la de
SAS, incluidas las notas que delatan un resultado equivocado. Lo demás (pasos ``DATA``,
``PROC SORT``, macros con lógica) termina en un ``ERROR`` que lo dice: el programa puede estar
bien, pero hay que probarlo en SAS de verdad.

Diferencias con SAS que conviene conocer:

- Un número faltante no es menor que los demás. En SAS, ``SALDO < 100`` incluye las filas sin
  saldo y ``A ne B`` es verdadero cuando uno falta; aquí esas filas quedan fuera. Escribe
  ``and SALDO is not missing`` y el resultado será el mismo en los dos.
- Una llave vacía no cruza con otra llave vacía; en SAS sí.
- Los textos no se rellenan con espacios hasta el largo de la columna.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import textwrap
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from ..errores import ErrorSAS
from ..periodos import numero_sas
from . import guardia
from .sesion import Sesion, nombre_valido

if TYPE_CHECKING:
    import pandas as pd

    from ..config import Proyecto

_AVISO = "El programa puede ser correcto: pruébalo en SAS real."
_OTRA_BASE = (
    "Si ya tienes una, pon su ruta en SAS_SIMULADO, en .env. Si no, mlsas demo demanda practica "
    "crea un proyecto con la suya, en practica/.mlsas/simulado.sqlite."
)
_TOPE_SEGUNDOS = 120
_DIA = 86400


class _ErrorSQL(Exception):
    """Lo que en SAS saldría en la bitácora como ``ERROR:`` (o ``ERROR 22-322:``)."""

    def __init__(self, mensaje: str, codigo: str = "", posicion: int | None = None) -> None:
        super().__init__(mensaje)
        self.codigo = codigo
        self.posicion = posicion  # en la sentencia; sólo los errores de sintaxis la saben


# --- fechas y formatos ----------------------------------------------------------------------

_MESES = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_FORMATO = re.compile(r"(\$?(?:[A-Za-z_]\w*[A-Za-z_]|[A-Za-z_])?)(\d*)\.(\d*)")

# Formato -> lo que escribe según el ancho disponible, del más ancho al más angosto.
_FECHAS = {
    "DATE": ((11, "%d-%b-%Y"), (9, "%d%b%Y"), (7, "%d%b%y"), (5, "%d%b")),
    "YYMMDD": ((10, "%Y-%m-%d"), (8, "%y-%m-%d"), (6, "%y%m%d")),
    "YYMMDDN": ((8, "%Y%m%d"), (6, "%y%m%d")),
    "YYMMN": ((6, "%Y%m"), (4, "%y%m")),
    "YYMM": ((7, "%YM%m"), (5, "%yM%m")),
    "DDMMYY": ((10, "%d/%m/%Y"), (8, "%d/%m/%y"), (6, "%d%m%y")),
    "MMDDYY": ((10, "%m/%d/%Y"), (8, "%m/%d/%y"), (6, "%m%d%y")),
    "MONYY": ((7, "%b%Y"), (5, "%b%y")),
    "YEAR": ((4, "%Y"), (2, "%y")),
    "MONTH": ((1, "%n"),),
    "E8601DA": ((10, "%Y-%m-%d"),),
}
_FECHAS_HORA = {
    "DATETIME": ((19, "%d%b%Y:%H:%M:%S"), (16, "%d%b%y:%H:%M:%S"), (7, "%d%b%y")),
    "DTDATE": ((9, "%d%b%Y"), (7, "%d%b%y")),
    "E8601DT": ((19, "%Y-%m-%dT%H:%M:%S"),),
}
_NUMERICOS = {"", "F", "BEST", "COMMA", "Z"}
_ANCHOS = {
    "DATE": 7,
    "YYMMDD": 8,
    "YYMMDDN": 8,
    "YYMMN": 6,
    "YYMM": 7,
    "DDMMYY": 8,
    "MMDDYY": 8,
    "MONYY": 5,
    "YEAR": 4,
    "MONTH": 2,
    "E8601DA": 10,
    "DATETIME": 16,
    "DTDATE": 7,
    "E8601DT": 19,
    "BEST": 12,
    "COMMA": 6,
    "Z": 1,
    "F": 12,
    "": 12,
}
_ENTRADAS = _NUMERICOS | {
    "DATE",
    "YYMMDD",
    "YYMMDDN",
    "YYMMN",
    "DDMMYY",
    "MMDDYY",
    "MONYY",
    "E8601DA",
    "DATETIME",
}


@lru_cache(maxsize=100_000)
def _dia(numero: float) -> date:
    return date(1960, 1, 1) + timedelta(days=math.floor(numero))


@lru_cache(maxsize=1_000)
def _partir_formato(formato: str) -> tuple[str, int, int]:
    m = _FORMATO.fullmatch(formato.strip().upper())
    if not m:
        raise ValueError(formato)
    return m[1], int(m[2] or 0), int(m[3] or 0)


def _familia(formato: str) -> str:
    """``fecha``, ``fechahora`` o vacío: decide si la columna llega a pandas como fecha."""
    try:
        nombre = _partir_formato(formato)[0]
    except ValueError:
        return ""
    return "fecha" if nombre in _FECHAS else "fechahora" if nombre in _FECHAS_HORA else ""


def _escribir_fecha(d: date | datetime, patrones: tuple[tuple[int, str], ...], ancho: int) -> str:
    # Sin strftime("%b"): depende del idioma del equipo y SAS siempre escribe JAN, FEB...
    patron = next((p for w, p in patrones if ancho >= w), patrones[-1][1])
    piezas = {
        "d": f"{d.day:02d}",
        "m": f"{d.month:02d}",
        "n": str(d.month),
        "Y": f"{d.year:04d}",
        "y": f"{d.year % 100:02d}",
        "b": _MESES[d.month - 1],
    }
    if isinstance(d, datetime):
        piezas |= {"H": f"{d.hour:02d}", "M": f"{d.minute:02d}", "S": f"{d.second:02d}"}
    return re.sub(r"%(\w)", lambda m: piezas[m[1]], patron)


def _numero_texto(valor: float) -> str:
    """Como BEST12.: entero si se puede; si no, los decimales que quepan."""
    if valor == math.floor(valor) and abs(valor) < 1e15:
        return str(int(valor))
    return f"{valor:.10g}"


def _put(valor: Any, formato: str) -> str | None:
    nombre, ancho, decimales = _partir_formato(formato)
    if nombre.startswith("$"):
        texto = "" if valor is None else str(valor)
        return (texto[:ancho] if ancho else texto).rstrip() or None
    ancho = ancho or _ANCHOS.get(nombre, 12)
    if valor is None:
        return ".".rjust(ancho)
    if nombre in _FECHAS:
        texto = _escribir_fecha(_dia(valor), _FECHAS[nombre], ancho)
    elif nombre in _FECHAS_HORA:
        momento = datetime(1960, 1, 1) + timedelta(seconds=float(valor))
        texto = _escribir_fecha(momento, _FECHAS_HORA[nombre], ancho)
    elif nombre == "BEST":
        texto = _numero_texto(valor)
    elif nombre == "COMMA":
        texto = f"{valor:,.{decimales}f}"
    elif nombre == "Z":
        texto = f"{valor:0{ancho}.{decimales}f}"
    else:
        texto = f"{valor:.{decimales}f}"
    return texto.rjust(ancho) if len(texto) <= ancho else "*" * ancho


def _siglo(anio: int) -> int:
    return anio if anio >= 100 else anio + (2000 if anio < 40 else 1900)


def _input(texto: Any, formato: str) -> Any:
    nombre, ancho, decimales = _partir_formato(formato)
    t = "" if texto is None else str(texto)
    t = t[:ancho] if ancho else t
    if nombre.startswith("$"):
        return t.rstrip() or None
    t = t.strip()
    if t in ("", "."):
        return None
    if nombre in _NUMERICOS:
        t = t.replace(",", "") if nombre == "COMMA" else t
        valor = float(t)
        return valor / 10**decimales if decimales and "." not in t else valor
    if nombre in ("DATE", "MONYY", "DATETIME"):
        m = re.fullmatch(
            r"(\d{1,2})?[- /]?([A-Za-z]{3})[- /]?(\d{4}|\d{2})"
            r"(?:[: ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d*)?)?)?",
            t,
        )
        if not m or m[2].upper() not in _MESES:
            raise ValueError(t)
        dia = numero_sas(date(_siglo(int(m[3])), _MESES.index(m[2].upper()) + 1, int(m[1] or 1)))
        if nombre != "DATETIME":
            return dia
        return dia * _DIA + int(m[4] or 0) * 3600 + int(m[5] or 0) * 60 + int(m[6] or 0)
    orden = {"DDMMYY": "dma", "MMDDYY": "mda", "YYMMN": "am"}.get(nombre, "amd")
    partes = re.findall(r"\d+", t)
    if len(partes) == 1:
        largo_anio = len(partes[0]) - 2 * (len(orden) - 1)
        cortes, desde = [], 0
        for letra in orden:
            hasta = desde + (largo_anio if letra == "a" else 2)
            cortes.append(partes[0][desde:hasta])
            desde = hasta
        partes = cortes
    campos = dict(zip(orden, map(int, partes), strict=True))
    return numero_sas(date(_siglo(campos["a"]), campos["m"], campos.get("d", 1)))


# --- intervalos de INTNX e INTCK ------------------------------------------------------------

_MESES_POR = {"MONTH": 1, "QTR": 3, "SEMIYEAR": 6, "YEAR": 12}


@lru_cache(maxsize=1_000)
def _intervalo(texto: str) -> tuple[bool, str, int]:
    """``'dtweek.2'`` -> (con hora, unidad, primer día de la semana: 1 domingo, 2 lunes)."""
    patron = r"(DT)?(DAY|WEEK|MONTH|QTR|SEMIYEAR|YEAR)(?:\.([1-7]))?"
    m = re.fullmatch(patron, texto.strip().upper())
    if not m or (m[3] and m[2] != "WEEK"):
        raise ValueError(texto)
    return bool(m[1]), m[2], int(m[3] or 1)


def _indice(unidad: str, primero: int, dia: int) -> int:
    if unidad == "DAY":
        return dia
    if unidad == "WEEK":  # el día 0 de SAS (1 de enero de 1960) fue viernes
        return (dia + 6 - primero) // 7
    fecha = _dia(dia)
    return (fecha.year * 12 + fecha.month - 1) // _MESES_POR[unidad]


def _comienzo(unidad: str, primero: int, indice: int) -> int:
    if unidad == "DAY":
        return indice
    if unidad == "WEEK":
        return 7 * indice + primero - 6
    meses = indice * _MESES_POR[unidad]
    return numero_sas(date(meses // 12, meses % 12 + 1, 1))


@lru_cache(maxsize=200_000)
def _intnx(intervalo: Any, desde: Any, n: Any, alineacion: Any = "B") -> int | None:
    if intervalo is None or desde is None or n is None:
        return None
    con_hora, unidad, primero = _intervalo(intervalo)
    dia, resto = divmod(math.floor(desde), _DIA) if con_hora else (math.floor(desde), 0)
    indice = _indice(unidad, primero, dia) + int(n)
    inicio, fin = _comienzo(unidad, primero, indice), _comienzo(unidad, primero, indice + 1) - 1
    letra = (alineacion or "B").strip()[:1].upper()
    segundos = 0
    if letra == "B":
        nuevo = inicio
    elif letra == "E":
        nuevo, segundos = fin, _DIA - 1
    elif letra == "M":
        nuevo = (inicio + fin) // 2
    elif letra == "S":
        segundos = resto
        if unidad in _MESES_POR:
            fecha = _dia(dia)
            meses = fecha.year * 12 + fecha.month - 1 + int(n) * _MESES_POR[unidad]
            primer_dia = date(meses // 12, meses % 12 + 1, 1)
            ultimo = _comienzo("MONTH", 1, _indice("MONTH", 1, numero_sas(primer_dia)) + 1) - 1
            nuevo = min(numero_sas(primer_dia) + fecha.day - 1, ultimo)
        else:
            nuevo = dia + int(n) * (7 if unidad == "WEEK" else 1)
    else:
        raise ValueError(alineacion)
    return nuevo * _DIA + segundos if con_hora else nuevo


@lru_cache(maxsize=200_000)
def _intck(intervalo: Any, desde: Any, hasta: Any, metodo: Any = "D") -> int | None:
    if intervalo is None or desde is None or hasta is None:
        return None
    con_hora, unidad, primero = _intervalo(intervalo)
    a, b = (math.floor(x) // _DIA if con_hora else math.floor(x) for x in (desde, hasta))
    if (metodo or "D").strip()[:1].upper() != "C":
        return _indice(unidad, primero, b) - _indice(unidad, primero, a)
    if a > b:
        return -(_intck(intervalo, hasta, desde, "C") or 0)
    if unidad not in _MESES_POR:
        return (b - a) // (7 if unidad == "WEEK" else 1)
    x, y = _dia(a), _dia(b)
    meses = (y.year - x.year) * 12 + y.month - x.month - (y.day < x.day)
    return meses // _MESES_POR[unidad]


# --- funciones de SAS -----------------------------------------------------------------------


def _t(valor: Any) -> str:
    return "" if valor is None else valor if isinstance(valor, str) else _numero_texto(valor)


def _num(funcion: Callable[..., Any]) -> Callable[..., Any]:
    """Si falta un argumento el resultado también falta, como en SAS."""
    return lambda *a: None if None in a else funcion(*a)


def _txt(funcion: Callable[..., str]) -> Callable[..., Any]:
    """Un texto vacío es un valor faltante."""
    return lambda *a: funcion(*a).rstrip() or None


def _fila(funcion: Callable[[list[float]], Any]) -> Callable[..., Any]:
    """SUM(a, b, c) y parecidas: ignoran los faltantes de la fila."""

    def llamar(*a: Any) -> Any:
        hay = [x for x in a if x is not None]
        return funcion(hay) if hay else None

    return llamar


def _redondear(x: float, unidad: float = 1) -> float:
    veces = math.floor(abs(x) / abs(unidad) + 0.5 + 1e-12)
    return round(math.copysign(veces * abs(unidad), x), 12)


def _substr(texto: Any, desde: Any, largo: Any = None) -> str:
    t, i = _t(texto), int(desde)
    if i < 1:
        raise ValueError(desde)
    return t[i - 1 :] if largo is None else t[i - 1 : i - 1 + max(0, int(largo))]


def _compress(texto: Any, quitar: Any = None, modificadores: Any = None) -> str:
    grupos = {"d": str.isdigit, "a": str.isalpha, "s": str.isspace}
    opciones = _t(modificadores).lower()
    lista = _t(quitar) if quitar is not None or opciones else " "
    if "i" in opciones:
        lista = lista.lower() + lista.upper()
    elegido = [f for letra, f in grupos.items() if letra in opciones]

    def esta(c: str) -> bool:
        return c in lista or any(f(c) for f in elegido)

    return "".join(c for c in _t(texto) if esta(c) == ("k" in opciones))


def _scan(texto: Any, n: Any, separadores: Any = None) -> str:
    patron = f"[{re.escape(_t(separadores) or ' .<(+&!$*);^-/,%|')}]+"
    palabras = [x for x in re.split(patron, _t(texto)) if x]
    i = int(n) - 1 if n > 0 else int(n)
    return palabras[i] if -len(palabras) <= i < len(palabras) else ""


def _semana(numero: Any, tipo: Any = "U") -> int:
    fecha = _dia(numero)
    letra = (tipo or "U").strip().upper()
    return fecha.isocalendar()[1] if letra == "V" else int(fecha.strftime(f"%{letra}"))


def _mdy(m: float, d: float, a: float) -> int:
    return numero_sas(date(int(a), int(m), int(d)))


def _ahora() -> float:
    return (datetime.now() - datetime(1960, 1, 1)).total_seconds() // 1


# nombre -> (tipos de los argumentos, tipo del resultado, función). En los tipos: c texto,
# n número, x cualquiera; lo que va después de | es opcional y + repite el último.
_FUNCIONES: dict[str, tuple[str, str, Callable[..., Any]]] = {
    "ABS": ("n", "n", _num(abs)),
    "CEIL": ("n", "n", _num(lambda x: math.ceil(round(x, 12)))),
    "FLOOR": ("n", "n", _num(lambda x: math.floor(round(x, 12)))),
    "INT": ("n", "n", _num(lambda x: math.trunc(round(x, 12)))),
    "ROUND": ("n|n", "n", _num(_redondear)),
    "SQRT": ("n", "n", _num(math.sqrt)),
    "EXP": ("n", "n", _num(math.exp)),
    "LOG": ("n", "n", _num(math.log)),
    "LOG10": ("n", "n", _num(math.log10)),
    "MOD": ("nn", "n", _num(math.fmod)),
    "SIGN": ("n", "n", _num(lambda x: (x > 0) - (x < 0))),
    "YEAR": ("n", "n", _num(lambda d: _dia(d).year)),
    "QTR": ("n", "n", _num(lambda d: (_dia(d).month + 2) // 3)),
    "MONTH": ("n", "n", _num(lambda d: _dia(d).month)),
    "WEEK": ("n|c", "n", _num(_semana)),
    "DAY": ("n", "n", _num(lambda d: _dia(d).day)),
    "WEEKDAY": ("n", "n", _num(lambda d: (_dia(d).weekday() + 1) % 7 + 1)),
    "MDY": ("nnn", "n", _num(_mdy)),
    "DATEPART": ("n", "n", _num(lambda s: math.floor(s) // _DIA)),
    "TIMEPART": ("n", "n", _num(lambda s: s % _DIA)),
    "HOUR": ("n", "n", _num(lambda s: s % _DIA // 3600)),
    "DHMS": ("nnnn", "n", _num(lambda d, h, m, s: d * _DIA + h * 3600 + m * 60 + s)),
    "INTNX": ("cnn|c", "n", _intnx),
    "INTCK": ("cnn|c", "n", _intck),
    "TODAY": ("", "n", lambda: numero_sas(date.today())),
    "DATE": ("", "n", lambda: numero_sas(date.today())),
    "DATETIME": ("", "n", _ahora),
    "UPCASE": ("c", "c", _txt(lambda t: _t(t).upper())),
    "LOWCASE": ("c", "c", _txt(lambda t: _t(t).lower())),
    "PROPCASE": ("c", "c", _txt(lambda t: _t(t).title())),
    "STRIP": ("c", "c", _txt(lambda t: _t(t).strip())),
    "TRIM": ("c", "c", _txt(_t)),
    "TRIMN": ("c", "c", _txt(_t)),
    "LEFT": ("c", "c", _txt(lambda t: _t(t).lstrip())),
    "COMPRESS": ("c|cc", "c", _txt(_compress)),
    "SUBSTR": ("cn|n", "c", _txt(_substr)),
    "SUBSTRN": ("cn|n", "c", _txt(_substr)),
    "CATS": ("x+", "c", _txt(lambda *a: "".join(_t(x).strip() for x in a))),
    "CATT": ("x+", "c", _txt(lambda *a: "".join(_t(x).rstrip() for x in a))),
    "CATX": (
        "cx+",
        "c",
        _txt(lambda s, *a: (_t(s) or " ").join(x for x in (_t(v).strip() for v in a) if x)),
    ),
    "SCAN": ("cn|c", "c", _txt(_scan)),
    "TRANWRD": ("ccc", "c", _txt(lambda t, a, b: _t(t).replace(_t(a), _t(b)) if a else _t(t))),
    "INDEX": ("cc", "n", lambda t, x: _t(t).find(_t(x)) + 1 if x else 0),
    "FIND": ("cc", "n", lambda t, x: _t(t).find(_t(x)) + 1 if x else 0),
    "LENGTH": ("c", "n", lambda t: max(1, len(_t(t)))),
    "LENGTHN": ("c", "n", lambda t: len(_t(t))),
}
# Con dos o más argumentos trabajan por fila; con uno solo resumen la columna.
_POR_FILA: dict[str, Callable[..., Any]] = {
    "SUM": _fila(sum),
    "MEAN": _fila(lambda v: sum(v) / len(v)),
    "MIN": _fila(min),
    "MAX": _fila(max),
    "N": lambda *a: sum(x is not None for x in a),
    "NMISS": lambda *a: sum(x is None for x in a),
}
_VARIANZA = (
    "(max(0.0, sum(1.0 * {x} * {x}){v} - 1.0 * sum({x}){v} * sum({x}){v} / count({x}){v})"
    " / nullif(count({x}){v} - 1, 0))"
)
_RESUMEN = {
    "COUNT": "count({x}){v}",
    "N": "count({x}){v}",
    "FREQ": "count({x}){v}",
    "SUM": "sum({x}){v}",
    "AVG": "avg({x}){v}",
    "MEAN": "avg({x}){v}",
    "MIN": "min({x}){v}",
    "MAX": "max({x}){v}",
    "NMISS": "sum({x} is null){v}",
    "VAR": _VARIANZA,
    "STD": f"sqrt({_VARIANZA})",
    "STDDEV": f"sqrt({_VARIANZA})",
}
_SOLO_NUMEROS = {"SUM", "AVG", "MEAN", "VAR", "STD", "STDDEV"}


# --- el árbol de una expresión --------------------------------------------------------------


@dataclass(frozen=True)
class _Nodo:
    """Pedazo de una expresión. ``clase`` es ``num``, ``char`` o ``None`` si no se sabe."""

    tipo: str
    valor: Any = None
    hijos: tuple[_Nodo, ...] = ()
    clase: str | None = field(default=None, compare=False)


@dataclass
class _Columna:
    nombre: str
    clase: str = "num"
    largo: int = 8
    formato: str = ""
    etiqueta: str = ""


@dataclass
class _Tabla:
    columnas: list[_Columna]
    tipo: str = "DATA"
    etiqueta: str = ""
    modificada: str = ""


@dataclass
class _Fuente:
    """Una tabla dentro de un FROM."""

    id: str
    alias: str
    columnas: dict[str, _Columna]


@dataclass
class _Consulta:
    sql: str
    columnas: list[_Columna]
    repetidas: list[str] = field(default_factory=list)
    destinos: list[tuple[str, str | None, bool]] = field(default_factory=list)


class _Ambito:
    """Nombres que se pueden usar dentro de un SELECT: sus tablas y sus alias."""

    def __init__(self, padre: _Ambito | None = None) -> None:
        self.padre = padre
        self.fuentes: list[_Fuente] = []
        self.alias: dict[str, _Nodo] = {}
        self.usa_alias = ""  # "" no, "despues" de las columnas (GROUP BY), "antes" (ORDER BY)
        self.perdidas: list[str] = []


def _recorrer(n: _Nodo | None) -> Iterator[_Nodo]:
    if n is not None:
        yield n
        for hijo in n.hijos:
            yield from _recorrer(hijo)


def _hay(n: _Nodo | None, tipo: str) -> bool:
    return any(x.tipo == tipo for x in _recorrer(n))


def _terminos(n: _Nodo | None) -> Iterator[_Nodo]:
    """Condiciones unidas por AND."""
    if n is None:
        return
    if n.tipo == "logico" and n.valor == "and":
        for hijo in n.hijos:
            yield from _terminos(hijo)
    else:
        yield n


def _vacio(n: _Nodo) -> bool:
    return n.tipo == "num" and n.valor is None or n.tipo == "txt" and not n.valor.strip()


def _comillas(texto: str) -> str:
    return "'" + texto.replace("'", "''") + "'"


def _sql(n: _Nodo, ventana: str = "") -> str:
    """Traduce a SQLite. ``ventana`` convierte los resúmenes en valores repetidos por fila."""

    def crudo(hijo: _Nodo) -> str:  # dentro de una función un espacio sí cuenta
        return _comillas(hijo.valor) if hijo.tipo == "txt" else _sql(hijo, ventana)

    h = [_sql(x, ventana) for x in n.hijos]
    if n.tipo == "num":
        return "null" if n.valor is None else repr(n.valor)
    if n.tipo == "txt":
        return "null" if _vacio(n) else _comillas(n.valor.rstrip())
    if n.tipo == "col":
        return f'{n.valor[0]}."{n.valor[1]}"'
    if n.tipo == "arit":
        if n.valor in ("/", "**"):
            return f"sas_{'dividir' if n.valor == '/' else 'potencia'}({h[0]}, {h[1]})"
        return f"({h[0]} {n.valor} {h[1]})"
    if n.tipo == "menos":
        return f"(- {h[0]})"
    if n.tipo == "unir":
        partes = " || ".join(f"coalesce({crudo(x)}, '')" for x in n.hijos)
        return f"nullif(rtrim({partes}), '')"
    if n.tipo == "logico":
        return f"({h[0]} {n.valor} {h[1]})"
    if n.tipo == "no":
        return f"(not {h[0]})"
    if n.tipo == "cmp":
        return _comparacion_sql(n, h)
    if n.tipo == "lista":
        valores = [t for t, x in zip(h[1:], n.hijos[1:], strict=True) if not _vacio(x)]
        negado = "not " if n.valor else ""
        texto = f"{h[0]} {negado}in ({', '.join(valores)})"
        if len(valores) == len(h) - 1:
            return f"({texto})"
        return f"({texto} {'and' if n.valor else 'or'} {h[0]} is {negado}null)"
    if n.tipo == "en":
        return f"({h[0]} {'not ' if n.valor[0] else ''}in ({n.valor[1]}))"
    if n.tipo == "entre":
        return f"({h[0]} {'not ' if n.valor else ''}between {h[1]} and {h[2]})"
    if n.tipo == "como":
        return f"({'not ' if n.valor else ''}sas_como({h[0]}, {crudo(n.hijos[1])}))"
    if n.tipo == "contiene":
        return f"({'not ' if n.valor else ''}instr({h[0]}, {h[1]}) > 0)"
    if n.tipo == "nulo":
        return f"({h[0]} is {'not ' if n.valor else ''}null)"
    if n.tipo == "caso":
        partes = ["case"]
        resto = h
        if n.valor:
            partes.append(resto[0])
            resto = resto[1:]
        while len(resto) >= 2:
            partes.append(f"when {resto[0]} then {resto[1]}")
            resto = resto[2:]
        return " ".join([*partes, *(f"else {x}" for x in resto), "end"])
    if n.tipo == "consulta":
        return f"({n.valor})"
    if n.tipo == "existe":
        return f"exists ({n.valor})"
    if n.tipo == "agr":
        nombre, distinto = n.valor
        dentro = ("distinct " if distinto else "") + (h[0] if h else "*")
        return _RESUMEN[nombre].format(x=dentro, v=ventana)
    if n.valor == "COALESCE":
        return f"coalesce({', '.join(h)})" if len(h) > 1 else h[0]
    return f"sas_{n.valor.lower()}({', '.join(crudo(x) for x in n.hijos)})"


def _comparacion_sql(n: _Nodo, h: list[str]) -> str:
    a, b = n.hijos
    signo = n.valor
    if _vacio(a) and not _vacio(b):
        h, signo = h[::-1], {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(signo, signo)
        a, b = b, a
    if not _vacio(b):
        return f"({h[0]} {signo} {h[1]})"
    if _vacio(a):
        return "1" if "=" in signo else "0"
    # Contra un faltante sí se imita a SAS: «x > .» es la forma usual de pedir los que tienen dato.
    return {"=": f"({h[0]} is null)", "<=": f"({h[0]} is null)", "<": "0", ">=": "1"}.get(
        signo, f"({h[0]} is not null)"
    )


# --- el analizador de PROC SQL --------------------------------------------------------------


class _Token(NamedTuple):
    tipo: str  # nombre | numero | texto | simbolo | fin
    valor: str
    inicio: int
    sufijo: str = ""


_LEXICO = re.compile(
    r"""\s*(?:
      (?P<texto>'(?:[^']|'')*'|"(?:[^"]|"")*")(?P<sufijo>(?:dt|d|t|n)(?!\w))?
      |(?P<numero>\d+(?:\.\d*)?(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?)
      |(?P<nombre>[a-z_]\w*)
      |(?P<simbolo><>|\^=|~=|<=|>=|=:|\|\||!!|\*\*|[-+*/=<>(),.:^~&|?$])
    )""",
    re.X | re.I,
)
_SIGNOS = {
    "=": "=",
    "EQ": "=",
    "<>": "<>",
    "^=": "<>",
    "~=": "<>",
    "NE": "<>",
    "<": "<",
    "LT": "<",
    "<=": "<=",
    "LE": "<=",
    ">": ">",
    "GT": ">",
    ">=": ">=",
    "GE": ">=",
}
_NOMBRE_SIGNO = {
    "=": "equals (=)",
    "<>": "not equals (<>)",
    "<": "less than (<)",
    "<=": "less than or equal (<=)",
    ">": "greater than (>)",
    ">=": "greater than or equal (>=)",
}
_CORTAN = frozenset(
    "FROM WHERE GROUP HAVING ORDER ON AS LEFT RIGHT FULL INNER CROSS NATURAL JOIN UNION EXCEPT "
    "INTERSECT OUTER INTO SET VALUES WHEN THEN ELSE END AND OR IN BETWEEN LIKE IS CONTAINS "
    "FORMAT INFORMAT LABEL LENGTH TRANSCODE EQ NE LT LE GT GE BY".split()
)
_TRAS_POSICION = _CORTAN | {"", ",", ")", "ASC", "DESC"}


def _separar(texto: str) -> list[_Token]:
    salida, i = [], 0
    while texto[i:].strip():
        m = _LEXICO.match(texto, i)
        if not m:
            cerca = texto[i:].split()[0]
            if macro := re.match(r"%\w+", cerca):
                raise _ErrorSQL(f"El simulador no entiende {macro[0].upper()}. {_AVISO}")
            posicion = texto.index(cerca, i)
            raise _ErrorSQL(
                f"Error de sintaxis: no se reconoce {cerca[:20]!r}.", "22-322", posicion
            )
        i = m.end()
        tipo = m.lastgroup if m.lastgroup != "sufijo" else "texto"
        valor = m[tipo]
        if tipo == "texto":
            valor = valor[1:-1].replace(valor[0] * 2, valor[0])
            if (m["sufijo"] or "").lower() == "n":
                tipo = "nombre"
        salida.append(_Token(tipo, valor, m.start(tipo), (m["sufijo"] or "").lower()))
    salida.append(_Token("fin", "", len(texto)))
    return salida


class _Lector:
    """Lee una sentencia de PROC SQL y la traduce. Conoce las tablas de la sesión."""

    def __init__(self, sesion: SesionSimulada, texto: str) -> None:
        self.sesion = sesion
        self.texto = texto
        self.tokens = _separar(texto)
        self.i = 0
        self.notas: list[tuple[str, str]] = []
        self.cuantas = 0

    # --- lectura básica ---------------------------------------------------------------

    @property
    def actual(self) -> _Token:
        return self.tokens[self.i]

    def es(self, *palabras: str) -> bool:
        t = self.actual
        return t.tipo in ("nombre", "simbolo") and not t.sufijo and t.valor.upper() in palabras

    def acepta(self, *palabras: str) -> str:
        if not self.es(*palabras):
            return ""
        self.i += 1
        return self.tokens[self.i - 1].valor.upper()

    def exige(self, *palabras: str) -> str:
        return self.acepta(*palabras) or self._sintaxis(f"se esperaba {' o '.join(palabras)}")

    def _sintaxis(self, detalle: str) -> Any:
        donde = f"cerca de {self.actual.valor}" if self.actual.valor else "al final"
        raise _ErrorSQL(f"Error de sintaxis {donde}: {detalle}.", "22-322", self.actual.inicio)

    def _palabra(self, que: str) -> str:
        t = self.actual
        if t.tipo != "nombre":
            self._sintaxis(f"se esperaba {que}")
        self.i += 1
        return t.valor

    def terminar(self) -> None:
        if self.actual.tipo != "fin":
            self._sintaxis("sobra texto o falta un punto y coma antes")

    def nombre_tabla(self) -> tuple[str, str]:
        primero = self._palabra("el nombre de una tabla").upper()
        if not self.acepta("."):
            return "WORK", primero
        return primero, self._palabra("el nombre de la tabla").upper()

    # --- expresiones ------------------------------------------------------------------

    def expresion(self, a: _Ambito) -> _Nodo:
        n = self._conjuncion(a)
        while self.acepta("OR", "|"):
            n = _Nodo("logico", "or", (n, self._conjuncion(a)), "num")
        return n

    def _conjuncion(self, a: _Ambito) -> _Nodo:
        n = self._negacion(a)
        while self.acepta("AND", "&"):
            n = _Nodo("logico", "and", (n, self._negacion(a)), "num")
        return n

    def _negacion(self, a: _Ambito) -> _Nodo:
        if self.acepta("NOT", "^", "~"):
            return _Nodo("no", None, (self._negacion(a),), "num")
        return self._relacion(a)

    def _relacion(self, a: _Ambito) -> _Nodo:
        izquierda = self._concatenacion(a)
        n = izquierda
        while True:
            negado = self.es("NOT") and self.tokens[self.i + 1].valor.upper() in (
                "IN",
                "LIKE",
                "BETWEEN",
                "CONTAINS",
            )
            self.i += negado
            if signo := self.acepta(*_SIGNOS):
                derecha = self._concatenacion(a)
                nuevo = self._comparar(_SIGNOS[signo], izquierda, derecha)
                # «a < b < c» en SAS quiere decir «a < b y b < c»
                n = nuevo if n is izquierda else _Nodo("logico", "and", (n, nuevo), "num")
                izquierda = derecha
            elif self.acepta("=:"):
                raise _ErrorSQL(f"El simulador no entiende el operador =:. {_AVISO}")
            elif self.acepta("IN"):
                n = izquierda = self._pertenencia(a, izquierda, negado)
            elif self.acepta("BETWEEN"):
                desde = self._concatenacion(a)
                self.exige("AND")
                hasta = self._concatenacion(a)
                for otro in (desde, hasta):
                    self._mismo_tipo("BETWEEN", izquierda, otro)
                n = izquierda = _Nodo("entre", negado, (izquierda, desde, hasta), "num")
            elif self.acepta("LIKE"):
                n = izquierda = _Nodo("como", negado, (izquierda, self._concatenacion(a)), "num")
            elif self.acepta("CONTAINS", "?"):
                derecha = self._concatenacion(a)
                n = izquierda = _Nodo("contiene", negado, (izquierda, derecha), "num")
            elif self.acepta("IS"):
                negado = bool(self.acepta("NOT"))
                self.exige("NULL", "MISSING")
                n = izquierda = _Nodo("nulo", negado, (izquierda,), "num")
            else:
                return n

    def _pertenencia(self, a: _Ambito, izquierda: _Nodo, negado: bool) -> _Nodo:
        self.exige("(")
        if self.es("SELECT"):
            c = self.consulta(a)
            self.exige(")")
            return _Nodo("en", (negado, c.sql), (izquierda,), "num")
        valores = []
        while not self.acepta(")"):
            valores.append(self._concatenacion(a))
            self._mismo_tipo("IN", izquierda, valores[-1])
            self.acepta(",")
        return _Nodo("lista", negado, (izquierda, *valores), "num")

    def _mismo_tipo(self, que: str, x: _Nodo, y: _Nodo) -> None:
        if x.clase and y.clase and x.clase != y.clase:
            raise _ErrorSQL(
                f"Expression using {que} has components that are of different data types."
            )

    def _comparar(self, signo: str, x: _Nodo, y: _Nodo) -> _Nodo:
        self._mismo_tipo(_NOMBRE_SIGNO[signo], x, y)
        return _Nodo("cmp", signo, (x, y), "num")

    def _exige_numero(self, que: str, *nodos: _Nodo) -> None:
        if any(n.clase == "char" for n in nodos):
            raise _ErrorSQL(f"Expression using {que} requires numeric types.")

    def _concatenacion(self, a: _Ambito) -> _Nodo:
        n = self._suma(a)
        while self.acepta("||", "!!"):
            otro = self._suma(a)
            if "num" in (n.clase, otro.clase):
                raise _ErrorSQL("Expression using concatenation (||) requires character types.")
            n = _Nodo("unir", None, (*(n.hijos if n.tipo == "unir" else (n,)), otro), "char")
        return n

    def _suma(self, a: _Ambito) -> _Nodo:
        n = self._producto(a)
        while signo := self.acepta("+", "-"):
            otro = self._producto(a)
            self._exige_numero({"+": "addition (+)", "-": "subtraction (-)"}[signo], n, otro)
            n = _Nodo("arit", signo, (n, otro), "num")
        return n

    def _producto(self, a: _Ambito) -> _Nodo:
        n = self._potencia(a)
        while signo := self.acepta("*", "/"):
            otro = self._potencia(a)
            self._exige_numero({"*": "multiplication (*)", "/": "division (/)"}[signo], n, otro)
            n = _Nodo("arit", signo, (n, otro), "num")
        return n

    def _potencia(self, a: _Ambito) -> _Nodo:
        if self.acepta("-"):
            n = self._potencia(a)
            self._exige_numero("negation (-)", n)
            return _Nodo("menos", None, (n,), "num")
        if self.acepta("+"):
            return self._potencia(a)
        n = self._primario(a)
        if self.acepta("**"):
            return _Nodo("arit", "**", (n, self._potencia(a)), "num")
        return n

    def _primario(self, a: _Ambito) -> _Nodo:
        t = self.actual
        if t.tipo == "numero":
            self.i += 1
            entero = re.fullmatch(r"\d+", t.valor)
            return _Nodo("num", int(t.valor) if entero else float(t.valor), (), "num")
        if t.tipo == "texto":
            self.i += 1
            if t.sufijo:
                return _Nodo("num", self._literal(t), (), "num")
            return _Nodo("txt", t.valor, (), "char")
        if self.acepta("."):
            return _Nodo("num", None, (), "num")
        if self.acepta("("):
            if self.es("SELECT"):
                c = self.consulta(a)
                n = _Nodo("consulta", c.sql, (), c.columnas[0].clase)
            else:
                n = self.expresion(a)
            self.exige(")")
            return n
        if t.tipo != "nombre":
            self._sintaxis("se esperaba una columna, un valor o una función")
        if not t.sufijo:
            if self.acepta("CASE"):
                return self._caso(a)
            if self.es("CALCULATED"):
                self.i += 1
                nombre = self._palabra("el nombre de una columna calculada").upper()
                if nombre not in a.alias:
                    raise _ErrorSQL(
                        "The following columns were not found as CALCULATED references in the "
                        f"immediate query: {nombre}."
                    )
                return a.alias[nombre]
            if self.es("EXISTS") and self.tokens[self.i + 1].valor == "(":
                self.i += 2
                c = self.consulta(a)
                self.exige(")")
                return _Nodo("existe", c.sql, (), "num")
            if self.tokens[self.i + 1].valor == "(" and self.tokens[self.i + 1].tipo == "simbolo":
                self.i += 2
                return self._funcion(t.valor.upper(), a)
            if t.valor.upper() in _CORTAN:
                self._sintaxis("falta una columna o sobra una coma antes")
        self.i += 1
        if self.acepta("."):
            return self._columna(a, t.valor.upper(), self._palabra("una columna").upper())
        return self._columna(a, "", t.valor.upper())

    def _literal(self, t: _Token) -> float:
        texto = t.valor.strip()
        try:
            if t.sufijo == "t":
                h, m, s = (*map(float, texto.split(":")), 0.0)[:3]
                return h * 3600 + m * 60 + s
            if (t.sufijo == "dt") != (":" in texto):
                raise ValueError(texto)
            return _input(texto, "datetime40." if t.sufijo == "dt" else "date11.")
        except ValueError:
            raise _ErrorSQL(f"Invalid date/time/datetime constant '{t.valor}'{t.sufijo}.") from None

    def _caso(self, a: _Ambito) -> _Nodo:
        base = None if self.es("WHEN") else self.expresion(a)
        hijos: list[_Nodo] = [] if base is None else [base]
        clase: str | None = None
        ramas = 0

        def rama() -> None:
            nonlocal clase, ramas
            ramas += 1
            valor = self.expresion(a)
            if clase and valor.clase and valor.clase != clase:
                raise _ErrorSQL(
                    f"Result of WHEN clause {ramas} is not the same data type as the "
                    "preceding results."
                )
            clase = clase or valor.clase
            hijos.append(valor)

        while self.acepta("WHEN"):
            condicion = self.expresion(a)
            if base is not None:
                self._mismo_tipo(_NOMBRE_SIGNO["="], base, condicion)
            hijos.append(condicion)
            self.exige("THEN")
            rama()
        if not ramas:
            self._sintaxis("se esperaba WHEN")
        if self.acepta("ELSE"):
            rama()
        else:
            self.notas.append(
                (
                    "NOTE",
                    "A CASE expression has no ELSE clause. Cases not accounted for by the WHEN "
                    "clauses will result in a missing value for the CASE expression.",
                )
            )
        self.exige("END")
        return _Nodo("caso", base is not None, tuple(hijos), clase)

    def _funcion(self, nombre: str, a: _Ambito) -> _Nodo:
        if nombre in ("PUT", "INPUT"):
            valor = self.expresion(a)
            self.exige(",")
            while self.acepta("?"):  # «?» y «??» sólo callan avisos
                pass
            formato = self.formato(_ENTRADAS if nombre == "INPUT" else None)
            a_la_izquierda = bool(self.acepta("-")) and self.exige("L", "R", "C") == "L"
            self.exige(")")
            esperada = "char" if nombre == "INPUT" or formato.startswith("$") else "num"
            if valor.clase and valor.clase != esperada:
                tipo = {"char": "character", "num": "numeric"}[esperada]
                raise _ErrorSQL(
                    f"The {nombre} function requires a {tipo} argument with the format {formato}"
                )
            clase = "num" if nombre == "INPUT" and not formato.startswith("$") else "char"
            n = _Nodo("fn", nombre, (valor, _Nodo("txt", formato)), clase)
            return _Nodo("fn", "LEFT", (n,), "char") if a_la_izquierda else n
        distinto = bool(self.acepta("DISTINCT", "UNIQUE"))
        argumentos: list[_Nodo] = []
        if nombre in _RESUMEN and self.acepta("*"):
            self.exige(")")
            return _Nodo("agr", ("COUNT", False), (), "num")
        while not self.acepta(")"):
            vacio = self.es(",")  # compress(X, , 'kd')
            argumentos.append(_Nodo("txt", "", (), "char") if vacio else self.expresion(a))
            if not self.es(")"):
                self.exige(",")
        if nombre in _RESUMEN and (distinto or len(argumentos) == 1):
            return self._resumen(nombre, distinto, argumentos)
        if nombre == "MISSING" and len(argumentos) == 1:
            return _Nodo("nulo", False, tuple(argumentos), "num")
        if nombre in ("IFN", "IFC") and len(argumentos) == 3:
            clase = "num" if nombre == "IFN" else "char"
            return _Nodo("caso", False, tuple(argumentos), clase)
        if nombre in ("COALESCE", "COALESCEC") and argumentos:
            clases = {x.clase for x in argumentos if x.clase}
            if len(clases) > 1 or nombre == "COALESCEC" and "num" in clases:
                raise _ErrorSQL(
                    f"The {nombre} function requires its arguments to be of the same data type."
                )
            return _Nodo("fn", "COALESCE", tuple(argumentos), next(iter(clases), None))
        if nombre in _POR_FILA and len(argumentos) > 1:
            self._exige_numero(f"the {nombre} function", *argumentos)
            return _Nodo("fn", nombre, tuple(argumentos), "num")
        if nombre not in _FUNCIONES:
            extra = "SAS no la documenta y su orden no es seguro. " if nombre == "MONOTONIC" else ""
            raise _ErrorSQL(
                f"Function {nombre} could not be located. {extra}El simulador sólo conoce las "
                f"funciones más comunes. {_AVISO}"
            )
        firma, resultado, _ = _FUNCIONES[nombre]
        self._revisar_argumentos(nombre, firma, argumentos)
        return _Nodo("fn", nombre, tuple(argumentos), "num" if resultado == "n" else "char")

    def _resumen(self, nombre: str, distinto: bool, argumentos: list[_Nodo]) -> _Nodo:
        if len(argumentos) != 1:
            self._sintaxis(f"{nombre}(DISTINCT ...) lleva una sola expresión")
        x = argumentos[0]
        if _hay(x, "agr"):
            raise _ErrorSQL("Summary functions nested in this way are not supported.")
        if nombre in _SOLO_NUMEROS and x.clase == "char":
            raise _ErrorSQL(f"The {nombre} summary function requires a numeric argument.")
        clase = x.clase if nombre in ("MIN", "MAX") else "num"
        return _Nodo("agr", (nombre, distinto), (x,), clase)

    def _revisar_argumentos(self, nombre: str, firma: str, argumentos: list[_Nodo]) -> None:
        fijos, _, opcionales = firma.rstrip("+").partition("|")
        tipos = fijos + opcionales
        if firma.endswith("+"):
            tipos += tipos[-1] * max(0, len(argumentos) - len(tipos))
        if not len(fijos) <= len(argumentos) <= len(tipos):
            raise _ErrorSQL(f"Function {nombre} has a wrong number of arguments.")
        for i, (x, tipo) in enumerate(zip(argumentos, tipos, strict=False), start=1):
            if {"c": "num", "n": "char"}.get(tipo) == x.clase and x.clase:
                pide = "character" if tipo == "c" else "numeric"
                raise _ErrorSQL(f"Function {nombre} requires a {pide} expression as argument {i}.")
        if nombre in ("INTNX", "INTCK") and argumentos[0].tipo == "txt":
            try:
                _intervalo(argumentos[0].valor)
            except ValueError:
                raise _ErrorSQL(
                    f"El simulador no conoce el intervalo '{argumentos[0].valor}'. {_AVISO}"
                ) from None

    def formato(self, conocidos: Iterable[str] | None = None, revisar: bool = True) -> str:
        """Lee un formato (``date9.``, ``$20.``, ``8.2``) desde la posición actual."""
        m = _FORMATO.match(self.texto, self.actual.inicio)
        if not m:
            self._sintaxis("se esperaba un formato, con su punto al final (date9.)")
        while self.actual.inicio < m.end() and self.actual.tipo != "fin":
            self.i += 1
        nombre = m[1].upper()
        if conocidos is None:
            conocidos = {*_FECHAS, *_FECHAS_HORA, *_NUMERICOS}
        if revisar and nombre not in conocidos and nombre not in ("$", "$CHAR"):
            raise _ErrorSQL(f"El simulador no conoce el formato {m[0].upper()} {_AVISO}")
        return m[0].upper()

    def _columna(self, a: _Ambito, prefijo: str, nombre: str) -> _Nodo:
        if a.usa_alias == "antes" and not prefijo and nombre in a.alias:
            return a.alias[nombre]
        ambito: _Ambito | None = a
        while ambito is not None:
            fuentes = [f for f in ambito.fuentes if not prefijo or f.alias == prefijo]
            con = [f for f in fuentes if nombre in f.columnas]
            if len(con) > 1:
                raise _ErrorSQL(f"Ambiguous reference, column {nombre} is in more than one table.")
            if con:
                c = con[0].columnas[nombre]
                return _Nodo("col", (con[0].id, c.nombre), (), c.clase)
            if prefijo and fuentes:
                raise _ErrorSQL(
                    f"Column {nombre} could not be found in the table/view identified with the "
                    f"correlation name {prefijo}."
                )
            ambito = ambito.padre
        if prefijo:
            raise _ErrorSQL(f"Unresolved reference to table/correlation name {prefijo}.")
        if a.usa_alias and nombre in a.alias:
            return a.alias[nombre]
        a.perdidas.append(nombre)
        return _Nodo("num", None)

    # --- SELECT -----------------------------------------------------------------------

    def consulta(self, externo: _Ambito | None = None) -> _Consulta:
        """Un SELECT, solo o combinado con UNION, EXCEPT o INTERSECT."""
        seleccion = self._seleccion(externo)
        if not self.es("UNION", "EXCEPT", "INTERSECT", "OUTER"):
            if self.acepta("ORDER"):
                self._ordenar(seleccion)
            return seleccion.consulta(self)
        primera = seleccion.consulta(self)
        partes = [primera.sql]
        while operador := self.acepta("UNION", "EXCEPT", "INTERSECT", "OUTER"):
            todo = " all" if self.acepta("ALL") else ""
            raro = operador == "OUTER" or todo and operador != "UNION"
            if raro or self.es("CORR", "CORRESPONDING"):
                raise _ErrorSQL(
                    f"El simulador sólo combina con UNION, UNION ALL, EXCEPT e INTERSECT. {_AVISO}"
                )
            otra = self._seleccion(externo).consulta(self)
            if len(otra.columnas) != len(primera.columnas):
                raise _ErrorSQL(
                    f"El simulador exige el mismo número de columnas en cada parte de {operador}: "
                    f"hay {len(primera.columnas)} y {len(otra.columnas)}. {_AVISO}"
                )
            for i, (x, y) in enumerate(zip(primera.columnas, otra.columnas, strict=True), 1):
                if x.clase != y.clase:
                    raise _ErrorSQL(
                        f"Column {i} from the first contributor of {operador} is not the same "
                        "type as its counterpart from the second."
                    )
                x.largo = max(x.largo, y.largo)
            partes += [f"{operador.lower()}{todo}", otra.sql]
        sql = f"select * from ({' '.join(partes)})"
        if self.acepta("ORDER"):
            self.exige("BY")
            nombres = [c.nombre for c in primera.columnas]
            orden = []
            while True:
                t = self.actual
                self.i += 1
                posicion = (
                    int(t.valor) - 1
                    if t.tipo == "numero"
                    else next(
                        (i for i, x in enumerate(nombres) if x.upper() == t.valor.upper()), -1
                    )
                )
                if not 0 <= posicion < len(nombres):
                    self._sintaxis("ORDER BY debe usar una columna del resultado")
                orden.append(f'"{nombres[posicion]}"' + self._sentido())
                if not self.acepta(","):
                    break
            sql += f" order by {', '.join(orden)}"
        return _Consulta(sql, primera.columnas, primera.repetidas)

    def _seleccion(self, externo: _Ambito | None) -> _Seleccion:
        self.exige("SELECT")
        s = _Seleccion(_Ambito(externo), distinto=bool(self.acepta("DISTINCT", "UNIQUE")))
        self.acepta("ALL")
        # Primero el FROM: para entender las columnas hay que saber de qué tablas salen.
        inicio, nivel = self.i, 0
        while nivel or not self.es("FROM"):
            nivel += {"(": 1, ")": -1}.get(self.actual.valor, 0) * (self.actual.tipo == "simbolo")
            if self.actual.tipo == "fin" or nivel < 0:
                self._sintaxis("falta FROM")
            self.i += 1
        desde = self.i
        self.i += 1
        s.origen = self._desde(s)
        despues, self.i = self.i, inicio
        self._elementos(s)
        if self.i != desde:
            self._sintaxis("se esperaba una coma o FROM")
        self.i = despues
        if self.acepta("WHERE"):
            s.donde = self.expresion(s.ambito)
            if _hay(s.donde, "agr"):
                raise _ErrorSQL(
                    "Summary functions are restricted to the SELECT and HAVING clauses only."
                )
        s.ambito.usa_alias = "despues"
        if self.acepta("GROUP"):
            self.exige("BY")
            while True:
                s.grupo.append(self._posicion(s) or self.expresion(s.ambito))
                if not self.acepta(","):
                    break
        if self.acepta("HAVING"):
            s.teniendo = self.expresion(s.ambito)
        return s

    def _posicion(self, s: _Seleccion) -> _Nodo | None:
        """``group by 1`` y ``order by 2`` se refieren a columnas del SELECT."""
        t = self.actual
        if t.tipo != "numero" or self.tokens[self.i + 1].valor.upper() not in _TRAS_POSICION:
            return None
        if not t.valor.isdigit() or not 1 <= int(t.valor) <= len(s.elementos):
            self._sintaxis("no hay una columna con ese número")
        self.i += 1
        return s.elementos[int(t.valor) - 1][0]

    def _ordenar(self, s: _Seleccion) -> None:
        self.exige("BY")
        s.ambito.usa_alias = "antes"
        while True:
            nodo = self._posicion(s) or self.expresion(s.ambito)
            s.orden.append((nodo, self._sentido()))
            if not self.acepta(","):
                return

    def _sentido(self) -> str:
        return " desc" if self.acepta("DESC", "DESCENDING", "ASC") in ("DESC", "DESCENDING") else ""

    def _elementos(self, s: _Seleccion) -> None:
        a = s.ambito
        while True:
            if self.acepta("*"):
                s.agregar_todas(a.fuentes)
            elif (
                self.actual.tipo == "nombre"
                and self.tokens[self.i + 1].valor == "."
                and self.tokens[self.i + 2].valor == "*"
            ):
                prefijo = self.actual.valor.upper()
                elegidas = [f for f in a.fuentes if f.alias == prefijo]
                if not elegidas:
                    raise _ErrorSQL(f"Unresolved reference to table/correlation name {prefijo}.")
                self.i += 3
                s.agregar_todas(elegidas)
            else:
                nodo = self.expresion(a)
                s.agregar(nodo, self._atributos(s, nodo))
            if not self.acepta(","):
                break
        if self.acepta("INTO"):
            while True:
                self.exige(":")
                nombre = self._palabra("una variable macro").upper()
                separador, recortar = None, False
                while palabra := self.acepta("TRIMMED", "NOTRIM", "SEPARATED"):
                    recortar = recortar or palabra != "NOTRIM"
                    if palabra == "SEPARATED":
                        self.exige("BY")
                        separador = self.actual.valor
                        self.i += 1
                s.destinos.append((nombre, separador, recortar))
                if not self.acepta(","):
                    break

    def _atributos(self, s: _Seleccion, nodo: _Nodo) -> _Columna:
        """Alias, formato, etiqueta y largo que siguen a una expresión del SELECT."""
        c = _Columna("", nodo.clase or "num", 8 if nodo.clase != "char" else 0)
        if nodo.tipo == "col":  # una columna tal cual conserva su formato y su etiqueta
            fuente = next((f for f in s.ambito.fuentes if f.id == nodo.valor[0]), None)
            if fuente is not None:
                c = replace(fuente.columnas[nodo.valor[1].upper()])
        elif nodo.tipo == "txt":
            c.largo = max(1, len(nodo.valor))
        while True:
            if self.acepta("AS"):
                c.nombre = self._palabra("un alias")
            elif self.actual.tipo == "texto" and not self.actual.sufijo:
                c.etiqueta = self.actual.valor
                self.i += 1
            elif self.es("FORMAT", "INFORMAT", "LABEL", "LENGTH") and (
                self.tokens[self.i + 1].valor == "="
            ):
                atributo = self.actual.valor.upper()
                self.i += 2
                if atributo == "LABEL":
                    c.etiqueta = self.actual.valor
                    self.i += 1
                elif atributo == "LENGTH":
                    self.acepta("$")
                    c.largo = int(float(self.actual.valor)) if self.actual.tipo == "numero" else 8
                    self.i += 1
                else:
                    formato = self.formato(revisar=False)
                    c.formato = formato if atributo == "FORMAT" else c.formato
            else:
                break
        if c.nombre:
            s.ambito.alias[c.nombre.upper()] = nodo
        else:
            c.nombre = f"_TEM{'G' if _hay(nodo, 'agr') else 'A'}{len(s.elementos) + 1:03d}"
        if len(c.nombre) > 32 or not re.fullmatch(r"[A-Za-z_]\w*", c.nombre):
            raise _ErrorSQL(f"The name {c.nombre} is not a valid SAS name.")
        return c

    # --- FROM -------------------------------------------------------------------------

    def _desde(self, s: _Seleccion) -> str:
        texto = self._fuente(s.ambito)
        while True:
            if self.acepta(","):
                texto += f" join {self._fuente(s.ambito)}"
                continue
            tipo = self.acepta("LEFT", "RIGHT", "FULL", "INNER", "CROSS", "NATURAL")
            if tipo in ("LEFT", "RIGHT", "FULL"):
                self.acepta("OUTER")
            if not self.acepta("JOIN"):
                if tipo:
                    self._sintaxis("se esperaba JOIN")
                break
            if tipo == "NATURAL":
                raise _ErrorSQL(f"El simulador no entiende NATURAL JOIN. {_AVISO}")
            if tipo in ("RIGHT", "FULL") and sqlite3.sqlite_version_info < (3, 39):
                raise _ErrorSQL(f"El simulador de este equipo no entiende {tipo} JOIN. {_AVISO}")
            texto += f" {'' if tipo == 'INNER' else tipo.lower()} join {self._fuente(s.ambito)}"
            if tipo != "CROSS":
                self.exige("ON")
                condicion = self.expresion(s.ambito)
                s.uniones.append(condicion)
                texto += f" on {_sql(condicion)}"
        return texto

    def _fuente(self, a: _Ambito) -> str:
        self.cuantas += 1
        identidad = f"f{self.cuantas}"
        if self.acepta("("):
            c = self.consulta()
            self.exige(")")
            origen, alias, columnas = f"({c.sql})", "", c.columnas
        else:
            libreria, alias = self.nombre_tabla()
            columnas = self.sesion._ficha(libreria, alias).columnas
            origen = self.sesion._fisica(libreria, alias)
            if self.es("("):
                raise _ErrorSQL(
                    "El simulador no entiende opciones de tabla como KEEP= o WHERE= dentro de "
                    f"FROM. {_AVISO}"
                )
        if self.acepta("AS") or self.actual.tipo == "nombre" and not self.es(*_CORTAN):
            alias = self._palabra("un alias").upper()
        if alias and any(f.alias == alias for f in a.fuentes):
            raise _ErrorSQL(f"La tabla {alias} aparece dos veces en FROM: ponles alias distintos.")
        a.fuentes.append(_Fuente(identidad, alias, {c.nombre.upper(): c for c in columnas}))
        return f"{origen} as {identidad}"


@dataclass
class _Seleccion:
    """Un SELECT ya leído. ``consulta`` decide si agrupa, si remezcla y qué notas deja."""

    ambito: _Ambito
    distinto: bool = False
    origen: str = ""
    uniones: list[_Nodo] = field(default_factory=list)
    elementos: list[tuple[_Nodo, _Columna]] = field(default_factory=list)
    repetidas: list[str] = field(default_factory=list)
    donde: _Nodo | None = None
    grupo: list[_Nodo] = field(default_factory=list)
    teniendo: _Nodo | None = None
    orden: list[tuple[_Nodo, str]] = field(default_factory=list)
    destinos: list[tuple[str, str | None, bool]] = field(default_factory=list)

    def agregar(self, nodo: _Nodo, columna: _Columna) -> None:
        if any(c.nombre.upper() == columna.nombre.upper() for _, c in self.elementos):
            self.repetidas.append(columna.nombre)  # SAS conserva la primera
        else:
            self.elementos.append((nodo, columna))

    def agregar_todas(self, fuentes: list[_Fuente]) -> None:
        for f in fuentes:
            for c in f.columnas.values():
                self.agregar(_Nodo("col", (f.id, c.nombre), (), c.clase), replace(c))

    def _suelta(self, n: _Nodo | None, claves: list[_Nodo], propias: set[str]) -> bool:
        """¿Usa una columna que no está en el GROUP BY ni dentro de un resumen?"""
        if n is None or n.tipo == "agr" or n in claves:
            return False
        if n.tipo == "col":
            return n.valor[0] in propias
        return any(self._suelta(h, claves, propias) for h in n.hijos)

    def _cartesiano(self) -> bool:
        grupo = {f.id: f.id for f in self.ambito.fuentes}
        for condicion in (*self.uniones, self.donde):
            for t in _terminos(condicion):
                if t.tipo != "cmp" or t.valor != "=":
                    continue
                lados = [
                    {x.valor[0] for x in _recorrer(h) if x.tipo == "col"} & set(grupo)
                    for h in t.hijos
                ]
                if all(lados) and not lados[0] & lados[1]:
                    unidas = {grupo[x] for x in lados[0] | lados[1]}
                    grupo = {k: min(unidas) if v in unidas else v for k, v in grupo.items()}
        return len(set(grupo.values())) > 1

    def consulta(self, lector: _Lector) -> _Consulta:
        if self.ambito.perdidas:
            nombres = ", ".join(dict.fromkeys(self.ambito.perdidas))
            raise _ErrorSQL(
                f"The following columns were not found in the contributing tables: {nombres}."
            )
        nodos = [n for n, _ in self.elementos]
        propias = {f.id for f in self.ambito.fuentes}
        resume = any(_hay(n, "agr") for n in (*nodos, self.teniendo))
        grupo = self.grupo
        if grupo and not resume:
            lector.notas.append(
                (
                    "WARNING",
                    "A GROUP BY clause has been transformed into an ORDER BY clause because "
                    "neither the SELECT clause nor the optional HAVING clause of the associated "
                    "table-expression referenced a summary function.",
                )
            )
            self.orden = self.orden or [(n, "") for n in grupo]
            grupo = []
        remezcla = resume and any(self._suelta(n, grupo, propias) for n in (*nodos, self.teniendo))
        if remezcla:
            nota = "The query requires remerging summary statistics back with the original data."
            if lector.sesion._sin_remezcla:
                raise _ErrorSQL(
                    f"{nota} This is disallowed due to the NOREMERGE proc option or "
                    "NOSQLREMERGE system option."
                )
            if any(
                x.tipo == "agr" and x.valor[1]
                for n in (*nodos, self.teniendo)
                for x in _recorrer(n)
            ):
                raise _ErrorSQL(f"El simulador no remezcla con COUNT(DISTINCT ...). {_AVISO}")
            lector.notas.append(("NOTE", nota))
        if self._cartesiano():
            lector.notas.append(
                (
                    "NOTE",
                    "The execution of this query involves performing one or more Cartesian product "
                    "joins that can not be optimized.",
                )
            )
        return _Consulta(
            self._armar(grupo, remezcla),
            [c for _, c in self.elementos],
            self.repetidas,
            self.destinos,
        )

    def _armar(self, grupo: list[_Nodo], remezcla: bool) -> str:
        def clave(n: _Nodo, ventana: str = "") -> str:
            # Un entero suelto en GROUP BY u ORDER BY sería el número de una columna.
            return f"({_sql(n)} + 0)" if n.tipo == "num" else _sql(n, ventana)

        claves = ", ".join(clave(n) for n in grupo)
        ventana = f" over ({f'partition by {claves}' if claves else ''})" if remezcla else ""
        columnas = ", ".join(f'{_sql(n, ventana)} as "{c.nombre}"' for n, c in self.elementos)
        desde = f" from {self.origen}"
        if self.donde is not None:
            desde += f" where {_sql(self.donde)}"
        distinto = "distinct " if self.distinto else ""
        orden = [clave(n, ventana) for n, _ in self.orden]
        if remezcla or (self.teniendo is not None and not grupo):
            # Se calcula por fila y se filtra por fuera, igual que hace SAS al remezclar.
            extra = [f'{t} as "__orden{i}"' for i, t in enumerate(orden)]
            if self.teniendo is not None:
                extra.append(f'{_sql(self.teniendo, ventana)} as "__sigue"')
            nombres = ", ".join(f'"{c.nombre}"' for _, c in self.elementos)
            sql = f"select {distinto}{nombres} from (select {', '.join([columnas, *extra])}{desde})"
            sql += ' where "__sigue"' if self.teniendo is not None else ""
            orden = [f'"__orden{i}"' for i in range(len(orden))]
        else:
            sql = f"select {distinto}{columnas}{desde}"
            sql += f" group by {claves}" if claves else ""
            sql += f" having {_sql(self.teniendo)}" if self.teniendo is not None else ""
        if orden:
            sentidos = (s for _, s in self.orden)
            sql += " order by " + ", ".join(t + s for t, s in zip(orden, sentidos, strict=True))
        return sql


# --- la sesión ------------------------------------------------------------------------------

_DICCIONARIO = {
    ("DICTIONARY", "TABLES"): "libname memname memtype memlabel nobs nlobs nvar modate",
    ("DICTIONARY", "COLUMNS"): "libname memname memtype name type length varnum format label",
}
_DICCIONARIO |= {
    ("SASHELP", "VTABLE"): _DICCIONARIO["DICTIONARY", "TABLES"],
    ("SASHELP", "VCOLUMN"): _DICCIONARIO["DICTIONARY", "COLUMNS"],
}
_IGNORADAS = re.compile(r"(?:OPTIONS?|GOPTIONS|TITLE\d*|FOOTNOTE\d*|ODS|LIBNAME)\b", re.I)
_OPCIONES_SQL = {
    "NOPRINT",
    "PRINT",
    "REMERGE",
    "STIMER",
    "NOSTIMER",
    "THREADS",
    "NOTHREADS",
    "FEEDBACK",
    "NOFEEDBACK",
    "NUMBER",
    "NONUMBER",
    "EXEC",
    "ERRORSTOP",
    "NOERRORSTOP",
    "NOWARN",
    "NOREMERGE",
}


class SesionSimulada(Sesion):
    """Sesión sobre un archivo SQLite. Cada tabla se guarda con el nombre ``LIBRERIA.TABLA``."""

    metodo = "simulado"

    def __init__(self, ruta: Path | str, librerias: Iterable[str] = ()) -> None:
        self.ruta = ruta
        if str(ruta) != ":memory:":
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        try:
            self._con: sqlite3.Connection | None = sqlite3.connect(
                str(ruta), isolation_level=None, check_same_thread=False, timeout=30
            )
            # Sin esto, renombrar una tabla falla si alguna vista apunta a otra ya borrada.
            self._con.execute("pragma legacy_alter_table = on")
            self._con.execute("pragma synchronous = off")
            self._con.execute(
                "create table if not exists _mlsas (nombre text primary key, ficha text)"
            )
        except sqlite3.Error as error:
            raise ErrorSAS(
                f"No se pudo abrir la base simulada {ruta} ({error}).",
                "Bórrala y créala otra vez con: mlsas demo",
            ) from error
        self._invalidas: set[str] = set()
        self._registrar_funciones()
        self._version: Any = None
        self._tablas: dict[tuple[str, str], _Tabla] = {}
        self._librerias = {"WORK", *(nombre_valido(x) for x in librerias)}
        self._macros: dict[str, str] = {}
        self._linea = 1
        self._sin_remezcla = False
        self._reiniciar_paso()

    @classmethod
    def desde_entorno(cls, p: Proyecto | None = None) -> SesionSimulada:
        """Usa ``SAS_SIMULADO`` o, si no está, ``.mlsas/simulado.sqlite`` del proyecto."""
        indicada = (os.environ.get("SAS_SIMULADO") or "").strip()
        if not indicada and p is None:
            raise ErrorSAS(
                "La sesión simulada necesita un proyecto o la variable SAS_SIMULADO.",
                "Entra a la carpeta del proyecto, o crea uno con: mlsas demo demanda prueba",
            )
        ruta = Path(indicada).expanduser() if indicada else Path("simulado.sqlite")
        if not ruta.is_absolute() and p is not None:
            ruta = (p.raiz if indicada else p.estado) / ruta
        return cls(ruta, p.librerias_escribibles if p is not None else ())

    @property
    def _base(self) -> sqlite3.Connection:
        if self._con is None:
            raise ErrorSAS("La sesión ya se cerró.", "Abre otra sesión.")
        return self._con

    def cerrar(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None

    def _registrar_funciones(self) -> None:
        def dividir(a: Any, b: Any) -> Any:
            return None if a is None or b is None else a / b

        def como(valor: Any, patron: Any) -> int:
            return int(bool(_patron_like(_t(patron)).fullmatch(_t(valor))))

        propias = (
            {n: f for n, (_, _, f) in _FUNCIONES.items()}
            | _POR_FILA
            | {
                "PUT": _put,
                "INPUT": _input,
                "DIVIDIR": dividir,
                "COMO": como,
                "POTENCIA": _num(lambda a, b: float(a) ** b),
            }
        )

        def envolver(nombre: str, funcion: Callable[..., Any]) -> Callable[..., Any]:
            def llamar(*a: Any) -> Any:
                try:
                    return funcion(*a)
                except (ValueError, OverflowError, ZeroDivisionError):
                    self._invalidas.add(nombre)  # SAS deja un faltante y una nota
                    return None

            return llamar

        for nombre, funcion in propias.items():
            fija = nombre not in ("TODAY", "DATE", "DATETIME")
            self._con.create_function(  # type: ignore[union-attr]
                f"sas_{nombre.lower()}", -1, envolver(nombre, funcion), deterministic=fija
            )

    # --- catálogo de tablas -----------------------------------------------------------

    def _refrescar(self) -> None:
        """Vuelve a leer el catálogo si otro proceso cambió el archivo."""
        version = self._base.execute("pragma data_version").fetchone()[0]
        if version == self._version:
            return
        self._version = version
        self._tablas = {k: v for k, v in self._tablas.items() if k[0] == "WORK"}
        for nombre, ficha in self._base.execute("select nombre, ficha from _mlsas"):
            libreria, _, tabla = nombre.partition(".")
            self._librerias.add(libreria)
            if tabla:
                datos = json.loads(ficha)
                datos["columnas"] = [_Columna(**c) for c in datos["columnas"]]
                self._tablas[libreria, tabla] = _Tabla(**datos)

    def _ficha(self, libreria: str, tabla: str) -> _Tabla:
        if (libreria, tabla) in _DICCIONARIO:
            return self._diccionario(libreria, tabla)
        if libreria not in self._librerias:
            if self._sin_base():
                falta = f"No está la librería {libreria}: falta la base de práctica."
                raise _ErrorSQL(f"{falta} {_OTRA_BASE}")
            raise _ErrorSQL(f"Libref {libreria} is not assigned.")
        if (libreria, tabla) not in self._tablas:
            raise _ErrorSQL(f"File {libreria}.{tabla}.DATA does not exist.")
        return self._tablas[libreria, tabla]

    @staticmethod
    def _fisica(libreria: str, tabla: str) -> str:
        temporal = libreria == "WORK" or (libreria, tabla) in _DICCIONARIO
        return f'{"temp" if temporal else "main"}."{libreria}.{tabla}"'

    def _anotar(self, libreria: str, tabla: str, ficha: _Tabla | None) -> None:
        if ficha is None:
            self._tablas.pop((libreria, tabla), None)
        else:
            ficha.modificada = datetime.now().isoformat(timespec="seconds")
            self._tablas[libreria, tabla] = ficha
            self._librerias.add(libreria)
        if libreria == "WORK":
            return
        clave = f"{libreria}.{tabla}"
        if ficha is None:
            self._base.execute("delete from _mlsas where nombre = ?", (clave,))
        else:
            texto = json.dumps(asdict(ficha), ensure_ascii=False)
            self._base.execute("insert or replace into _mlsas values (?, ?)", (clave, texto))

    def _borrar(self, libreria: str, tabla: str) -> None:
        ficha = self._ficha(libreria, tabla)
        clase = "view" if ficha.tipo == "VIEW" else "table"
        self._base.execute(f"drop {clase} if exists {self._fisica(libreria, tabla)}")
        self._anotar(libreria, tabla, None)

    def _diccionario(self, libreria: str, tabla: str) -> _Tabla:
        """DICTIONARY.TABLES y DICTIONARY.COLUMNS se arman al momento de usarlas."""
        nombres = _DICCIONARIO[libreria, tabla].split()
        numericas = {"nobs", "nlobs", "nvar", "modate", "length", "varnum"}
        filas: list[tuple[Any, ...]] = []
        for (lib, nombre), f in sorted(self._tablas.items()):
            if "memlabel" in nombres:
                cuantas = self._contar(lib, nombre)
                momento = datetime.fromisoformat(f.modificada) - datetime(1960, 1, 1)
                filas.append(
                    (
                        lib,
                        nombre,
                        f.tipo,
                        f.etiqueta or None,
                        cuantas,
                        cuantas,
                        len(f.columnas),
                        momento.total_seconds(),
                    )
                )
            else:
                filas += [
                    (
                        lib,
                        nombre,
                        f.tipo,
                        c.nombre,
                        c.clase,
                        c.largo,
                        i,
                        c.formato or None,
                        c.etiqueta or None,
                    )
                    for i, c in enumerate(f.columnas, 1)
                ]
        fisica = self._fisica(libreria, tabla)
        self._base.execute(f"drop table if exists {fisica}")
        self._base.execute(f"create temp table {fisica.partition('.')[2]} ({', '.join(nombres)})")
        marcas = ", ".join("?" * len(nombres))
        self._base.executemany(f"insert into {fisica} values ({marcas})", filas)
        return _Tabla(
            [
                _Columna(
                    n,
                    "num" if n in numericas else "char",
                    8,
                    "DATETIME16." if n == "modate" else "",
                )
                for n in nombres
            ]
        )

    def _contar(self, libreria: str, tabla: str) -> int | None:
        if self._tablas[libreria, tabla].tipo == "VIEW":
            return None
        fisica = self._fisica(libreria, tabla)
        return self._base.execute(f"select count(*) from {fisica}").fetchone()[0]

    # --- envío de programas -----------------------------------------------------------

    def _reiniciar_paso(self) -> None:
        self._paso = ""  # "", "SQL" o "OTRO" (un paso que no se entiende: se salta completo)
        self._con_error = False
        self._sin_remezcla = False
        self._tope: int | None = None
        self._inicio = time.monotonic()

    def enviar(self, codigo: str) -> str:
        self._refrescar()
        self._salida: list[str] = []
        vacia = "" if self._tablas else " Todavía no tiene tablas."
        self._nota("NOTE", f"Sesión simulada del kit: sirve para practicar, no es SAS.{vacia}")
        originales = codigo.splitlines()
        escritas = 0
        en_macro = False
        for linea, sentencia in guardia.sentencias(codigo):
            hasta = max(escritas, linea + sentencia.count("\n"))
            for texto in originales[escritas:hasta]:
                self._salida.append(f"{self._linea:<11}{texto}")
                self._linea += 1
            escritas = hasta
            self._fin_eco = len(self._salida)
            if en_macro:
                en_macro = not re.match(r"%MEND\b", sentencia, re.I)
                continue
            en_macro = bool(re.match(r"%MACRO\b", sentencia, re.I))
            self._sentencia(self._resolver(sentencia))
        self._base.set_progress_handler(None, 0)
        return "\n".join(self._salida) + "\n"

    def _nota(self, tipo: str, texto: str, codigo: str = "") -> None:
        """Escribe un mensaje como SAS: con prefijo y partido en líneas con sangría."""
        prefijo = f"{tipo}{f' {codigo}' if codigo else ''}: "
        self._salida += textwrap.wrap(
            prefijo + texto,
            96,
            subsequent_indent=" " * len(prefijo),
            break_long_words=False,
            break_on_hyphens=False,
        )

    def _resolver(self, texto: str) -> str:
        """Sustituye ``&X`` fuera de las comillas simples, igual que SAS."""

        def cambiar(m: re.Match[str]) -> str:
            if m[1].upper() in self._macros:
                return self._macros[m[1].upper()]
            self._nota("WARNING", f"Apparent symbolic reference {m[1].upper()} not resolved.")
            return m[0]

        partes = re.split(r"('[^']*')", texto)
        for i in range(0, len(partes), 2):
            for _ in range(3):
                nueva = re.sub(r"&([A-Za-z_]\w*)\.?", cambiar, partes[i].replace("&&", "&"))
                if nueva == partes[i]:
                    break
                partes[i] = nueva
                if "&" not in nueva:
                    break
            for m in re.finditer(r'"[^"]*?%([A-Za-z_]\w*)[^"]*"', partes[i]):
                self._nota("WARNING", f"Apparent invocation of macro {m[1].upper()} not resolved.")
        return "".join(partes)

    def _sentencia(self, s: str) -> None:
        palabra = (re.match(r"%?\w+", s) or [""])[0].upper()
        if palabra == "%LET":
            m = re.match(r"%LET\s+(\w+)\s*=(.*)$", s, re.I | re.S)
            if m:
                self._macros[m[1].upper()] = m[2].strip()
            else:
                self._nota("ERROR", "Se esperaba %LET NOMBRE = valor;")
        elif palabra == "%PUT":
            self._salida.append(s[4:].strip())
        elif palabra.startswith("%") and palabra not in ("%GLOBAL", "%LOCAL"):
            self._no_entiende(f"la macro {palabra}")
        elif palabra in ("RUN", "QUIT"):
            if self._paso == "SQL" and palabra == "QUIT":
                self._cerrar_paso()
            elif self._paso == "OTRO":
                self._reiniciar_paso()
        elif palabra == "PROC" and re.match(r"PROC\s+SQL\b", s, re.I):
            self._cerrar_paso()
            self._abrir_sql(s)
        elif palabra in ("PROC", "DATA"):
            self._cerrar_paso()
            procedimiento = " ".join(s.split()[:2]).upper()
            self._no_entiende(procedimiento if palabra == "PROC" else "un paso DATA")
            self._paso = "OTRO"
        elif self._paso == "OTRO" or palabra.startswith("%") or _IGNORADAS.match(s):
            return
        elif self._paso == "SQL":
            self._ejecutar_sql(s, palabra)
        else:
            self._nota(
                "ERROR", "Statement is not valid or it is used out of proper order.", "180-322"
            )

    def _no_entiende(self, que: str) -> None:
        self._nota("ERROR", f"El simulador sólo entiende PROC SQL y encontró {que}. {_AVISO}")

    def _abrir_sql(self, s: str) -> None:
        self._paso = "SQL"
        for nombre, valor in re.findall(r"(\w+)(?:\s*=\s*(\w+))?", s)[2:]:
            opcion = nombre.upper()
            if opcion == "NOREMERGE":
                self._sin_remezcla = True
            elif opcion == "OUTOBS" and valor.isdigit():
                self._tope = int(valor)
            elif opcion not in _OPCIONES_SQL and opcion != "UNDO_POLICY":
                self._nota(
                    "ERROR", f"El simulador no entiende la opción {opcion} de PROC SQL. {_AVISO}"
                )

    def _cerrar_paso(self) -> None:
        if self._paso == "SQL":
            if self._con_error:
                self._nota("NOTE", "The SAS System stopped processing this step because of errors.")
            self._nota("NOTE", "PROCEDURE SQL used (Total process time):")
            segundos = time.monotonic() - self._inicio
            self._salida += [
                f"      real time           {segundos:.2f} seconds",
                f"      cpu time            {segundos:.2f} seconds",
                "",
            ]
        self._reiniciar_paso()

    def _ejecutar_sql(self, s: str, palabra: str) -> None:
        if self._con_error:
            return
        self._invalidas.clear()
        limite = time.monotonic() + _TOPE_SEGUNDOS
        self._base.set_progress_handler(lambda: int(time.monotonic() > limite), 200_000)
        acciones = {
            "CREATE": self._crear,
            "DROP": self._soltar,
            "DELETE": self._eliminar,
            "INSERT": self._insertar,
            "SELECT": self._seleccionar,
        }
        lector: _Lector | None = None
        catalogo = dict(self._tablas)
        try:
            if palabra not in acciones:
                raise _ErrorSQL(f"El simulador no entiende {palabra} dentro de PROC SQL. {_AVISO}")
            lector = _Lector(self, s)
            if palabra != "SELECT":
                lector.i = 1
            self._base.execute("begin")
            acciones[palabra](lector)
            self._base.execute("commit")
        except (_ErrorSQL, sqlite3.Error) as error:
            if self._base.in_transaction:
                self._base.execute("rollback")
            self._tablas = catalogo
            if lector is not None and isinstance(error, _ErrorSQL):
                self._notas_de(lector)
            texto = str(error)
            if isinstance(error, sqlite3.OperationalError) and "interrupted" in texto:
                texto = (
                    "La consulta pasó del límite de tiempo del simulador: revisa si a algún "
                    "JOIN le falta su condición."
                )
            elif isinstance(error, sqlite3.Error):
                texto = f"El simulador no pudo ejecutar la consulta ({texto}). {_AVISO}"
            if getattr(error, "posicion", None) is None:
                self._nota("ERROR", texto, getattr(error, "codigo", ""))
            else:
                self._subrayar(s, error)
            self._nota(
                "NOTE",
                "PROC SQL set option NOEXEC and will continue to check the syntax of statements.",
            )
            self._con_error = True

    def _subrayar(self, s: str, error: _ErrorSQL) -> None:
        """Pone el error bajo la línea donde está, como SAS, y no al final de la sentencia."""
        antes, resto = s[: error.posicion], s[error.posicion :]
        corte = self._fin_eco - resto.count("\n")
        cola = self._salida[corte:]
        del self._salida[corte:]
        palabra = (re.match(r"\w+|\S?", resto) or [""])[0] or " "
        # La sentencia ya trae las macros resueltas: la columna se busca en la línea original.
        columna = self._salida[-1].find(palabra, 11) if self._salida else -1
        if columna >= 11 and antes.strip():
            previas = antes.rsplit("\n", 1)[-1].count(palabra)
            for _ in range(previas):
                columna = max(columna, self._salida[-1].find(palabra, columna + 1))
            self._salida += [" " * columna + "-" * len(palabra), " " * columna + "22"]
        self._nota("ERROR", str(error), error.codigo)
        self._salida += cola

    def _notas_de(self, lector: _Lector) -> None:
        for tipo, texto in dict.fromkeys(lector.notas):
            self._nota(tipo, texto)
        lector.notas.clear()
        for nombre in sorted(self._invalidas):
            if nombre == "DIVIDIR":
                self._nota("NOTE", "Division by zero detected. Missing values were generated.")
            else:
                self._nota(
                    "NOTE",
                    f"Invalid argument to function {nombre}. Missing values may be generated.",
                )
        self._invalidas.clear()

    # --- sentencias de PROC SQL -------------------------------------------------------

    def _destino(self, lector: _Lector) -> tuple[str, str]:
        libreria, tabla = lector.nombre_tabla()
        if libreria not in self._librerias:
            raise _ErrorSQL(f"Libref {libreria} is not assigned.")
        if len(tabla) > 32:
            raise _ErrorSQL(f"The name {tabla} is not a valid SAS name.")
        return libreria, tabla

    def _crear(self, lector: _Lector) -> None:
        que = lector.acepta("TABLE", "VIEW")
        libreria, tabla = self._destino(lector) if que else ("", "")
        if not lector.acepta("AS"):
            raise _ErrorSQL(
                f"El simulador sólo entiende CREATE TABLE o VIEW con AS SELECT. {_AVISO}"
            )
        c = lector.consulta()
        lector.terminar()
        if self._fisica(libreria, tabla) in c.sql:
            self._nota(
                "WARNING",
                "This CREATE TABLE statement recursively references the target table. "
                "A consequence of this is a possible data integrity problem.",
            )
        esquema = "temp" if libreria == "WORK" else "main"
        if que == "VIEW":
            if (libreria, tabla) in self._tablas:
                self._borrar(libreria, tabla)
            self._base.execute(f"create view {self._fisica(libreria, tabla)} as {c.sql}")
            self._anotar(libreria, tabla, _Tabla(c.columnas, "VIEW"))
            self._notas_de(lector)
            self._nota("NOTE", f"SQL view {libreria}.{tabla} has been defined.")
            return
        sql, tope = c.sql, self._tope
        if tope is not None:
            sql = f"select * from ({sql}) limit {tope}"
        self._base.execute(f'drop table if exists {esquema}."__nueva"')
        self._base.execute(f'create table {esquema}."__nueva" as {sql}')
        if (libreria, tabla) in self._tablas:
            self._borrar(libreria, tabla)
        self._base.execute(f'alter table {esquema}."__nueva" rename to "{libreria}.{tabla}"')
        self._medir_textos(libreria, tabla, c.columnas)
        self._anotar(libreria, tabla, _Tabla(c.columnas))
        self._notas_de(lector)
        for nombre in dict.fromkeys(c.repetidas):
            self._nota("WARNING", f"Variable {nombre} already exists on file {libreria}.{tabla}.")
        filas = self._contar(libreria, tabla) or 0
        if tope is not None and filas == tope:
            self._nota("WARNING", f"Statement terminated early due to OUTOBS={tope} option.")
        self._macros["SQLOBS"] = str(filas)
        self._nota(
            "NOTE",
            f"Table {libreria}.{tabla} created, with {filas} rows and {len(c.columnas)} columns.",
        )
        self._salida.append("")

    def _medir_textos(self, libreria: str, tabla: str, columnas: list[_Columna]) -> None:
        textos = [c for c in columnas if c.clase == "char" and not c.largo]
        if textos:
            largos = ", ".join(f'max(length("{c.nombre}"))' for c in textos)
            medidas = self._base.execute(
                f"select {largos} from {self._fisica(libreria, tabla)}"
            ).fetchone()
            for c, largo in zip(textos, medidas, strict=True):
                c.largo = largo or 1

    def _soltar(self, lector: _Lector) -> None:
        que = lector.exige("TABLE", "VIEW")
        while True:
            libreria, tabla = lector.nombre_tabla()
            if (libreria, tabla) in self._tablas:
                self._borrar(libreria, tabla)
                nombre = "Table" if que == "TABLE" else "View"
                self._nota("NOTE", f"{nombre} {libreria}.{tabla} has been dropped.")
            else:
                clase = "DATA" if que == "TABLE" else "VIEW"
                self._nota("WARNING", f"File {libreria}.{tabla}.{clase} does not exist.")
                self._nota("WARNING", f"Table {libreria}.{tabla} has not been dropped.")
            if not lector.acepta(","):
                break
        lector.terminar()

    def _tabla_editable(self, lector: _Lector) -> tuple[str, str, _Tabla, _Ambito]:
        libreria, tabla = self._destino(lector)
        ficha = self._ficha(libreria, tabla)
        if ficha.tipo == "VIEW":
            raise _ErrorSQL(f"{libreria}.{tabla} es una vista: no se pueden cambiar sus filas.")
        ambito = _Ambito()
        ambito.fuentes.append(_Fuente("f0", tabla, {c.nombre.upper(): c for c in ficha.columnas}))
        if lector.acepta("AS") or lector.actual.tipo == "nombre" and not lector.es(*_CORTAN):
            ambito.fuentes[0].alias = lector._palabra("un alias").upper()
        return libreria, tabla, ficha, ambito

    def _condicion(self, lector: _Lector, a: _Ambito) -> str:
        texto = f" where {_sql(lector.expresion(a))}" if lector.acepta("WHERE") else ""
        lector.terminar()
        if a.perdidas:
            raise _ErrorSQL(
                "The following columns were not found in the contributing tables: "
                f"{', '.join(dict.fromkeys(a.perdidas))}."
            )
        return texto

    def _cerrar_cambio(
        self, lector: _Lector, libreria: str, tabla: str, filas: int, que: str
    ) -> None:
        self._anotar(libreria, tabla, replace(self._tablas[libreria, tabla]))
        self._notas_de(lector)
        self._macros["SQLOBS"] = str(filas)
        sujeto = "1 row was" if filas == 1 else f"{filas} rows were"
        self._nota("NOTE", f"{sujeto} {que} {libreria}.{tabla}.")

    def _eliminar(self, lector: _Lector) -> None:
        lector.exige("FROM")
        libreria, tabla, _, a = self._tabla_editable(lector)
        donde = self._condicion(lector, a)
        cursor = self._base.execute(f"delete from {self._fisica(libreria, tabla)} as f0{donde}")
        self._cerrar_cambio(lector, libreria, tabla, cursor.rowcount, "deleted from")

    def _insertar(self, lector: _Lector) -> None:
        lector.exige("INTO")
        libreria, tabla, ficha, a = self._tabla_editable(lector)
        propias = {c.nombre.upper(): c for c in ficha.columnas}
        destino = ficha.columnas
        if lector.acepta("("):
            destino = []
            while not lector.acepta(")"):
                nombre = lector._palabra("una columna").upper()
                if nombre not in propias:
                    raise _ErrorSQL(f"Column {nombre} is not in table {libreria}.{tabla}.")
                destino.append(propias[nombre])
                lector.acepta(",")
        a.fuentes.clear()
        if lector.es("SELECT"):
            c = lector.consulta()
            origen, clases = c.sql, [x.clase for x in c.columnas]
        else:
            filas, clases = [], []
            lector.exige("VALUES")
            while True:
                lector.exige("(")
                valores = []
                while not lector.acepta(")"):
                    valores.append(lector._concatenacion(a))
                    lector.acepta(",")
                clases = [n.clase or "" for n in valores]
                filas.append(f"select {', '.join(_sql(n) for n in valores)}")
                if not lector.acepta("VALUES"):
                    break
            origen = " union all ".join(filas)
        lector.terminar()
        if len(clases) != len(destino):
            raise _ErrorSQL(f"Attempt to insert {len(clases)} values into {len(destino)} columns.")
        for i, (clase, c) in enumerate(zip(clases, destino, strict=True), start=1):
            if clase and clase != c.clase:
                raise _ErrorSQL(f"Value {i} does not match the data type of column {c.nombre}.")
        nombres = ", ".join(f'"{c.nombre}"' for c in destino)
        cursor = self._base.execute(
            f"insert into {self._fisica(libreria, tabla)} ({nombres}) {origen}"
        )
        self._cerrar_cambio(lector, libreria, tabla, cursor.rowcount, "inserted into")

    def _seleccionar(self, lector: _Lector) -> None:
        c = lector.consulta()
        lector.terminar()
        # El resultado no se muestra (podrían ser filas de personas); sólo llena variables macro.
        filas = self._base.execute(c.sql).fetchall()
        self._macros["SQLOBS"] = str(len(filas))
        self._notas_de(lector)
        if not filas:
            self._nota("NOTE", "No rows were selected.")
        for i, (nombre, separador, recortar) in enumerate(c.destinos):
            if not filas:
                continue
            textos = [self._para_macro(c.columnas[i], f[i], recortar) for f in filas]
            self._macros[nombre] = textos[0] if separador is None else separador.join(textos)

    @staticmethod
    def _para_macro(columna: _Columna, valor: Any, recortar: bool) -> str:
        if columna.formato:
            texto = _put(valor, columna.formato) or ""
        else:
            texto = _t(valor) if columna.clase == "char" else _put(valor, "best8.") or ""
        return texto.strip() if recortar else texto

    # --- lectura y escritura desde Python ---------------------------------------------

    def _exigir_tabla(self, libreria: str, tabla: str) -> tuple[str, str, _Tabla]:
        libreria, tabla = nombre_valido(libreria), nombre_valido(tabla)
        self._refrescar()
        try:
            return libreria, tabla, self._ficha(libreria, tabla)
        except _ErrorSQL as error:
            raise ErrorSAS(
                f"No existe {libreria}.{tabla} en la sesión simulada.", self.que_hay()
            ) from error

    def leer(
        self, libreria: str, tabla: str, columnas: list[str] | None = None, donde: str = ""
    ) -> pd.DataFrame:
        import numpy as np
        import pandas as pd

        libreria, tabla, ficha = self._exigir_tabla(libreria, tabla)
        propias = {c.nombre.upper(): c for c in ficha.columnas}
        elegidas = ficha.columnas
        if columnas is not None:
            faltan = [c for c in columnas if c.upper() not in propias]
            if faltan:
                raise ErrorSAS(
                    f"{libreria}.{tabla} no tiene las columnas {', '.join(faltan)}.",
                    f"Mira cuáles hay con: mlsas sas columnas {libreria}.{tabla}",
                )
            elegidas = [propias[c.upper()] for c in columnas]
        nombres = ", ".join(f'"{c.nombre}"' for c in elegidas)
        sql = f"select {nombres} from {self._fisica(libreria, tabla)} as f0"
        try:
            if donde.strip():
                a = _Ambito()
                a.fuentes.append(_Fuente("f0", tabla, propias))
                lector = _Lector(self, f"WHERE {donde.strip().rstrip(';')}")
                sql += self._condicion(lector, a)
            filas = self._base.execute(sql).fetchall()
        except (_ErrorSQL, sqlite3.Error) as error:
            raise ErrorSAS(
                f"No se pudo leer {libreria}.{tabla}: {error}", "Revisa la condición del filtro."
            ) from error
        salida = {}
        for i, c in enumerate(elegidas):
            valores: Any = [f[i] for f in filas]
            if c.clase == "num":
                valores = np.array(valores, dtype=float)
                familia = _familia(c.formato)
                if familia:
                    segundos = valores * (_DIA if familia == "fecha" else 1)
                    vacios = np.isnan(segundos)
                    enteros = np.where(vacios, 0, segundos).astype("timedelta64[s]")
                    valores = np.datetime64("1960-01-01T00:00:00", "s") + enteros
                    valores[vacios] = np.datetime64("NaT", "s")
            salida[c.nombre] = pd.Series(
                valores,
                dtype=None if len(filas) else ("object" if c.clase == "char" else valores.dtype),
            )
        return pd.DataFrame(salida)

    def subir(
        self,
        df: pd.DataFrame,
        libreria: str,
        tabla: str,
        etiqueta: str = "",
        etiquetas: dict[str, str] | None = None,
        formatos: dict[str, str] | None = None,
    ) -> None:
        """Las fechas sin hora entran como fecha de SAS (DATE9.) y las demás como DATETIME20."""
        libreria, tabla = nombre_valido(libreria), nombre_valido(tabla)
        self._refrescar()
        columnas, valores = [], []
        for nombre in df.columns:
            nombre_valido(str(nombre))
            c, v = _columna_de(str(nombre), df[nombre])
            c.etiqueta = (etiquetas or {}).get(str(nombre), "")
            c.formato = (formatos or {}).get(str(nombre), c.formato)
            columnas.append(c)
            valores.append(v)
        if len({c.nombre.upper() for c in columnas}) != len(columnas):
            raise ErrorSAS(f"{libreria}.{tabla} tendría columnas con el mismo nombre.")
        fisica = self._fisica(libreria, tabla)
        tipo = {"num": "real", "char": "text"}
        tipos = ", ".join(f'"{c.nombre}" {tipo[c.clase]}' for c in columnas)
        catalogo = dict(self._tablas)
        self._base.execute("begin")
        try:
            if (libreria, tabla) in self._tablas:
                self._borrar(libreria, tabla)
            self._base.execute(f"create table {fisica} ({tipos})")
            marcas = ", ".join("?" * len(columnas))
            self._base.executemany(
                f"insert into {fisica} values ({marcas})", zip(*valores, strict=True)
            )
            self._anotar(libreria, tabla, _Tabla(columnas, "DATA", etiqueta))
            self._base.execute("commit")
        except sqlite3.Error as error:
            self._base.execute("rollback")
            self._tablas = catalogo
            raise ErrorSAS(f"No se pudo subir {libreria}.{tabla}: {error}") from error

    def _sin_base(self) -> bool:
        return all(libreria == "WORK" for libreria, _ in self._tablas)

    def que_hay(self) -> str:
        if self._sin_base():
            return f"Falta la base de práctica: {self.ruta} no tiene tablas. {_OTRA_BASE}"
        cuantas: dict[str, int] = {}
        for libreria, _ in self._tablas:
            cuantas[libreria] = cuantas.get(libreria, 0) + 1
        texto = ", ".join(f"{x} ({n} tablas)" for x, n in sorted(cuantas.items()))
        return f"Hay tablas en: {texto}. Míralas con: mlsas sas tablas LIBRERIA"

    def librerias(self) -> list[str]:
        self._refrescar()
        return sorted(self._librerias)

    def tablas(self, libreria: str) -> list[dict[str, Any]]:
        libreria = nombre_valido(libreria)
        self._refrescar()
        if libreria not in self._librerias:
            raise ErrorSAS(
                f"La librería {libreria} no existe en la sesión simulada.", self.que_hay()
            )
        return [
            {
                "nombre": t,
                "tipo": f.tipo,
                "filas": self._contar(lib, t),
                "etiqueta": f.etiqueta,
                "modificada": f.modificada,
            }
            for (lib, t), f in sorted(self._tablas.items())
            if lib == libreria
        ]

    def columnas(self, libreria: str, tabla: str) -> list[dict[str, Any]]:
        _, _, ficha = self._exigir_tabla(libreria, tabla)
        return [
            {
                "nombre": c.nombre,
                "tipo": c.clase,
                "largo": c.largo,
                "formato": c.formato,
                "etiqueta": c.etiqueta,
            }
            for c in ficha.columnas
        ]


@lru_cache(maxsize=1_000)
def _patron_like(patron: str) -> re.Pattern[str]:
    partes = {"%": ".*", "_": "."}
    return re.compile("".join(partes.get(c, re.escape(c)) for c in patron.rstrip()), re.S)


def _columna_de(nombre: str, serie: pd.Series) -> tuple[_Columna, list[Any]]:
    """Tipo de SAS y valores para SQLite de una columna de pandas."""
    import numbers

    import numpy as np
    import pandas as pd

    if isinstance(serie.dtype, pd.CategoricalDtype):
        serie = serie.astype(object)
    if serie.dtype == object:
        muestra = serie.dropna()
        if len(muestra) and all(isinstance(v, (date, datetime)) for v in muestra):
            serie = pd.to_datetime(serie)
        elif len(muestra) and all(isinstance(v, numbers.Real) for v in muestra):
            serie = pd.to_numeric(serie)
    formato = ""
    if pd.api.types.is_datetime64_any_dtype(serie):
        if serie.dt.tz is not None:
            serie = serie.dt.tz_localize(None)
        numeros = ((serie - pd.Timestamp("1960-01-01")) / pd.Timedelta(seconds=1)).to_numpy(float)
        conocidos = numeros[~np.isnan(numeros)]
        if (conocidos % _DIA == 0).all():
            numeros, formato = numeros / _DIA, "DATE9."
        else:
            formato = "DATETIME20."
    elif pd.api.types.is_numeric_dtype(serie):
        numeros = serie.to_numpy(dtype=float, na_value=np.nan)
    else:
        textos = [None if pd.isna(v) else str(v).rstrip() or None for v in serie]
        largo = max((len(t) for t in textos if t), default=1)
        return _Columna(nombre, "char", largo), textos
    return _Columna(nombre, "num", 8, formato), [
        v if math.isfinite(v) else None for v in numeros.tolist()
    ]
