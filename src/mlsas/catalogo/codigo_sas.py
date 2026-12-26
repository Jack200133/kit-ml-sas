"""Lee un programa SAS lo suficiente para saber qué tablas y columnas usa cada consulta.

No es un compilador. Entiende PROC SQL con subconsultas, pasos DATA y PROC con ``data=``. Lo que no
puede ver lo dice (SQL enviado directo a otra base) o lo deja pasar (macros que escriben código).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

from ..sas import guardia

_PIEZA = re.compile(
    r"(?P<literal>'(?:[^']|'')*'n\b|\"(?:[^\"]|\"\")*\"n\b)"
    r"|(?P<texto>'(?:[^']|'')*'(?:(?:dt|[dtxb])\b)?|\"(?:[^\"]|\"\")*\"(?:(?:dt|[dtxb])\b)?)"
    r"|(?P<macro>%\w+)"
    r"|(?P<formato>\$?[a-z_]\w*\.\d*(?![\w&\"'*]))"
    r"|(?P<nombre>(?!\d)(?:&+[a-z_]\w*\.?|\w)+)"
    r"|(?P<numero>\d+(?:\.\d+)?|\.\d+)"
    r"|(?P<signo><=|>=|<>|[\^~¬]=|\*\*|\|\||\S)",
    re.I,
)
_LEEN = ("SET", "MERGE", "UPDATE", "MODIFY")
_FILTRAN = ("WHERE", "IF", "ELSE", "WHEN")
_ELIGEN = ("KEEP", "VAR", "TABLES", "TABLE", "MODEL", "COLUMN", "COLUMNS")
_ORIGENES = ("DATA", "BASE", "COMPARE")  # opciones de un PROC que nombran la tabla que lee
_UNIONES = ("UNION", "EXCEPT", "INTERSECT")
_JOIN = ("JOIN", "LEFT", "RIGHT", "FULL", "INNER", "OUTER", "CROSS", "NATURAL")
_NO_ES_ALIAS = frozenset(
    {*_JOIN, *_UNIONES, "ON", "WHERE", "GROUP", "HAVING", "ORDER", "USING", "AS", "SET"}
)


@dataclass(frozen=True)
class Pieza:
    """Una palabra o un signo del programa. Los nombres van en mayúsculas."""

    texto: str
    linea: int
    clase: str  # "nombre", "texto", "numero", "formato", "macro" o "signo"


@dataclass
class Fuente:
    """Una tabla que se lee, con sus opciones: ``DWH.CLIENTES(keep=A B) as t``.

    ``tabla`` va vacía si lo que se lee es una subconsulta, y termina en ``:`` si el programa
    pide todas las que empiezan así (``set DWH.VENTAS_2026:``).
    """

    tabla: str
    linea: int
    alias: str = ""
    opciones: list[Pieza] = field(default_factory=list)

    def opcion(self, nombre: str) -> list[Pieza]:
        """El valor de ``keep=``, ``drop=`` o ``where=``, sin los paréntesis de fuera."""
        piezas = self.opciones
        for i in range(len(piezas) - 2):
            if piezas[i].texto != nombre or piezas[i + 1].texto != "=":
                continue
            i += 2
            if piezas[i].texto == "(":
                return piezas[i + 1 : _cierre(piezas, i)]
            iguales = (n for n in range(i, len(piezas)) if piezas[n].texto == "=")
            return piezas[i : next(iguales, len(piezas) + 1) - 1]
        return []


@dataclass
class Unidad:
    """Un SELECT, un paso DATA o un PROC: lo que lee, lo que menciona y con qué filtra."""

    clase: str  # "SQL", "DATA" o el nombre del PROC
    padre: Unidad | None = None  # el SELECT que contiene a éste y del que puede usar columnas
    fuentes: list[Fuente] = field(default_factory=list)
    piezas: list[Pieza] = field(default_factory=list)
    filtro: list[Pieza] = field(default_factory=list)
    grupo: list[Pieza] = field(default_factory=list)
    estrellas: list[Pieza] = field(default_factory=list)  # el alias de «t.*», o el «*» solo
    descartadas: set[str] = field(default_factory=set)  # columnas de la sentencia DROP
    elige_columnas: bool = False


@dataclass
class Programa:
    unidades: list[Unidad] = field(default_factory=list)
    directas: list[int] = field(default_factory=list)  # líneas con SQL enviado a otra base


def cortar(texto: str, linea: int = 1) -> list[Pieza]:
    """Divide una sentencia en piezas, cada una con su línea."""
    salida = []
    contada = 0
    for m in _PIEZA.finditer(texto):
        linea += texto.count("\n", contada, m.start())
        contada = m.start()
        clase, valor = str(m.lastgroup), m[0]
        if clase == "literal":  # 'Mi columna'n es un nombre como cualquier otro
            clase, valor = "nombre", valor[1:-2]
        salida.append(Pieza(valor if clase == "texto" else valor.upper(), linea, clase))
    return salida


def leer(codigo: str, valores: Mapping[str, str]) -> Programa:
    """Separa un programa en consultas y pasos. ``valores`` son las variables macro conocidas."""
    lector = _Lector(valores)
    for linea, sentencia in guardia.sentencias(codigo):
        lector.sentencia(linea, sentencia)
    return lector.programa


class _Lector:
    def __init__(self, valores: Mapping[str, str]) -> None:
        self.valores = {k.upper(): str(v) for k, v in valores.items()}
        self.programa = Programa()
        self.paso: Unidad | None = None
        self.en_sql = False

    def _nueva(self, clase: str, padre: Unidad | None = None) -> Unidad:
        unidad = Unidad(clase, padre)
        self.programa.unidades.append(unidad)
        return unidad

    def sentencia(self, linea: int, texto: str) -> None:
        if asignacion := re.match(r"%LET\s+(\w+)\s*=(.*)", texto, re.I | re.S):
            valor = guardia.resolver_macros(asignacion[2].strip(), self.valores)
            self.valores[asignacion[1].upper()] = valor
            return
        piezas = cortar(guardia.resolver_macros(texto, self.valores), linea)
        primera = piezas[0].texto if piezas else ""
        if primera == "PROC" and len(piezas) > 1:
            self.en_sql = piezas[1].texto == "SQL"
            self.paso = None if self.en_sql else self._nueva(piezas[1].texto)
            self._datos_del_proc(piezas)
        elif primera == "DATA":
            self.en_sql, self.paso = False, self._nueva("DATA")
        elif primera in ("RUN", "QUIT"):
            self.paso = None
            self.en_sql = self.en_sql and primera == "RUN"
        elif self.en_sql:
            inicio = next((i for i, x in enumerate(piezas) if x.texto == "SELECT"), None)
            if inicio is not None:
                self._select(piezas, inicio, None)
        elif self.paso:
            self._del_paso(self.paso, piezas)

    # --- pasos DATA y PROC ------------------------------------------------------------

    def _datos_del_proc(self, piezas: list[Pieza]) -> None:
        for i, pieza in enumerate(piezas[:-2]):
            if self.paso and pieza.texto in _ORIGENES and piezas[i + 1].texto == "=":
                self.paso.fuentes.append(_tabla(piezas, i + 2)[0])

    def _del_paso(self, paso: Unidad, piezas: list[Pieza]) -> None:
        primera = piezas[0].texto
        if primera in _LEEN and paso.clase == "DATA":
            i = 1
            while i < len(piezas):
                if piezas[i].clase != "nombre":
                    i += 1
                elif i + 1 < len(piezas) and piezas[i + 1].texto == "=":  # end=ultimo
                    i += 3
                else:
                    fuente, i = _tabla(piezas, i)
                    paso.fuentes.append(fuente)
            return
        if primera == "DROP":  # nombrar una columna para quitarla no es usarla
            paso.descartadas |= {x.texto for x in piezas[1:]}
            return
        if primera in _ELIGEN:
            paso.elige_columnas = True
        if primera in _FILTRAN:
            paso.filtro += piezas
        if primera in ("BY", "CLASS", "TABLES") and paso.clase != "DATA":
            paso.grupo += piezas
        paso.piezas += piezas
        for i, pieza in enumerate(piezas[:-2]):  # declare hash h(dataset: "DWH.PRODUCTOS")
            if pieza.texto == "DATASET" and piezas[i + 2].clase == "texto":
                adentro = cortar(piezas[i + 2].texto[1:-1], pieza.linea)
                if adentro and adentro[0].clase == "nombre":
                    paso.fuentes.append(_tabla(adentro, 0)[0])

    # --- PROC SQL ---------------------------------------------------------------------

    def _select(self, piezas: list[Pieza], i: int, padre: Unidad | None) -> int:
        """Lee un SELECT hasta el paréntesis que lo cierra y devuelve su posición."""
        unidad = self._nueva("SQL", padre)
        clausula, toca_tabla = "SELECT", False
        abiertos: list[bool] = []  # True: paréntesis de una expresión; False: agrupa tablas
        i += 1
        while i < len(piezas):
            pieza, sigue = piezas[i], piezas[i + 1].texto if i + 1 < len(piezas) else ""
            texto = pieza.texto
            i += 1
            if texto == "(" and sigue == "SELECT":
                i = self._select(piezas, i, None if toca_tabla else unidad) + 1
                if toca_tabla:
                    subconsulta = Fuente("", pieza.linea)
                    i = _poner_alias(subconsulta, piezas, i)
                    unidad.fuentes.append(subconsulta)
                toca_tabla = False
            elif texto == "(":
                abiertos.append(not toca_tabla)
            elif texto == ")":
                if not abiertos:
                    return i - 1
                abiertos.pop()
            elif any(abiertos):
                self._anotar(unidad, clausula, pieza)
            elif texto == "SELECT":  # después de UNION empieza otra consulta
                return self._select(piezas, i - 1, padre)
            elif texto == "FROM" and sigue == "CONNECTION":
                self.programa.directas.append(pieza.linea)
                abre = next((n for n in range(i, len(piezas)) if piezas[n].texto == "("), i)
                i, clausula = _cierre(piezas, abre) + 1, "FROM"
                unidad.fuentes.append(Fuente("", pieza.linea))
            elif texto in ("FROM", "JOIN") or (texto == "," and clausula in ("FROM", "ON")):
                clausula, toca_tabla = "FROM", True
            elif texto in ("ON", "WHERE", "HAVING", "INTO", *_UNIONES):
                clausula, toca_tabla = texto, False
            elif texto in ("GROUP", "ORDER") and sigue == "BY":
                clausula, i = texto, i + 1
            elif texto in _JOIN and clausula in ("FROM", "ON") and sigue in _JOIN:
                continue
            elif toca_tabla and pieza.clase == "nombre":
                fuente, i = _tabla(piezas, i - 1)
                i = _poner_alias(fuente, piezas, i)
                unidad.fuentes.append(fuente)
                toca_tabla = False
            elif texto == "*" and clausula == "SELECT" and _trae_todo(piezas, i - 1):
                unidad.estrellas.append(piezas[i - 3] if piezas[i - 2].texto == "." else pieza)
            else:
                self._anotar(unidad, clausula, pieza)
        return i

    @staticmethod
    def _anotar(unidad: Unidad, clausula: str, pieza: Pieza) -> None:
        if clausula != "INTO":  # ahí van variables macro, no columnas
            unidad.piezas.append(pieza)
        if clausula in ("ON", "WHERE", "HAVING"):
            unidad.filtro.append(pieza)
        elif clausula == "GROUP":
            unidad.grupo.append(pieza)


def _tabla(piezas: list[Pieza], i: int) -> tuple[Fuente, int]:
    """Lee ``LIB.TABLA(opciones)`` y devuelve la posición siguiente."""
    libreria, nombre, linea = "WORK", piezas[i].texto, piezas[i].linea
    i += 1
    if i + 1 < len(piezas) and piezas[i].texto == "." and piezas[i + 1].clase == "nombre":
        libreria, nombre, i = nombre.rstrip("."), piezas[i + 1].texto, i + 2
    fuente = Fuente(f"{libreria}.{nombre.rstrip('.')}", linea)
    if i < len(piezas) and piezas[i].texto == ":":
        fuente.tabla += ":"
        i += 1
    if i < len(piezas) and piezas[i].texto == "(":
        fin = _cierre(piezas, i)
        fuente.opciones, i = piezas[i + 1 : fin], fin + 1
    return fuente, i


def _poner_alias(fuente: Fuente, piezas: list[Pieza], i: int) -> int:
    if i < len(piezas) and piezas[i].texto == "AS":
        i += 1
    if i < len(piezas) and piezas[i].clase == "nombre" and piezas[i].texto not in _NO_ES_ALIAS:
        fuente.alias = piezas[i].texto
        i += 1
    return i


def _cierre(piezas: list[Pieza], i: int) -> int:
    """Posición del paréntesis que cierra el que abre en ``i``."""
    hondo = 0
    for n in range(i, len(piezas)):
        hondo += {"(": 1, ")": -1}.get(piezas[n].texto, 0)
        if hondo == 0:
            return n
    return len(piezas)


def _trae_todo(piezas: list[Pieza], i: int) -> bool:
    """¿Este ``*`` es «todas las columnas»? En ``PRECIO * CANTIDAD`` no lo es."""
    return piezas[i - 1].texto in ("SELECT", "DISTINCT", "ALL", ",", ".")


def columnas_usadas(piezas: list[Pieza]) -> Iterator[tuple[str, int]]:
    """Posición de los nombres que pueden ser columnas, con el alias que llevan delante.

    Deja fuera los alias nuevos: en ``sum(SALDO) as TOTAL ... order by TOTAL`` no sale TOTAL.
    """
    nuevos: set[str] = set()
    for i, pieza in enumerate(piezas):
        antes = piezas[i - 1].texto if i else ""
        sigue = piezas[i + 1].texto if i + 1 < len(piezas) else ""
        if pieza.clase != "nombre" or sigue == ".":
            continue
        if antes == "AS":
            nuevos.add(pieza.texto)
        elif antes == "." and i > 1:
            yield piezas[i - 2].texto, i
        elif antes != "CALCULATED" and pieza.texto not in nuevos:
            yield "", i
