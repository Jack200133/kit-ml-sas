"""Lee la bitácora (log) de SAS y dice si el resultado se puede usar.

SAS termina «bien» en muchos casos en que el resultado está mal: un ``GROUP BY`` descartado,
un producto cartesiano o una variable mal escrita sólo dejan una NOTA. Aquí esas notas
detienen el paso, salvo que el programa las permita por escrito.

La misma bitácora suele mezclar inglés y español, por eso cada regla cubre los dos idiomas y
todo ``WARNING`` que ninguna regla conoce se informa igual.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

_PREFIJO = re.compile(
    r"^(?P<tipo>NOTE|NOTA|WARNING|ADVERTENCIA|AVISO|ERROR)(?P<codigo>\s+\d+-\d+)?\s*:\s*(?P<texto>.*)$"
)
_FILAS = re.compile(
    r"(?P<tabla>[A-Za-z_]\w*\.(?:'[^']+'n|\"[^\"]+\"n|[^\s,;]+))\D*?"
    r"(?P<filas>\d+)\s+(?:rows|observations|filas|observaciones)\s+(?:and|y)\s+"
    r"(?P<columnas>\d+)\s+(?:columns|variables|columnas)",
    re.IGNORECASE,
)

# (regla, gravedad, patrón, por qué importa)
_REGLAS: tuple[tuple[str, str, str, str], ...] = (
    (
        "group_by_descartado",
        "error",
        r"GROUP BY clause has been (?:discarded|transformed)|cl[aá]usula GROUP BY",
        "No hay ninguna función de resumen en el SELECT: las filas no se agruparon.",
    ),
    (
        "remezcla",
        "error",
        r"remerging summary statistics|volver a combinar|re-?fusi[oó]n",
        "Una columna del SELECT no está en el GROUP BY: quedó una fila por cada fila original.",
    ),
    (
        "cartesiano",
        "error",
        r"Cartesian product|producto cartesiano",
        "Un JOIN no tiene llave y multiplicó las filas.",
    ),
    (
        "paso_detenido",
        "error",
        r"option NOEXEC|stopped processing this step|dej[oó] de procesar",
        "SAS dejó de ejecutar después de un error.",
    ),
    (
        "tabla_incompleta",
        "error",
        r"may be incomplete|puede estar incompleto|was not replaced|no se ha reemplazado"
        r"|[Ii]nsufficient space|[Ee]spacio insuficiente|is damaged|est[aá] da[ñn]ado",
        "La tabla existe, pero está incompleta o es la de una corrida anterior.",
    ),
    (
        "merge_muchos_a_muchos",
        "error",
        r"more than one data set with repeats of BY values"
        r"|m[aá]s de un .* repeticiones de valores BY",
        "El MERGE tiene llaves repetidas en ambos lados.",
    ),
    (
        "macro_sin_resolver",
        "error",
        r"Apparent (?:invocation of macro|symbolic reference) \S+ not resolved"
        r"|[Rr]eferencia (?:simb[oó]lica )?aparente",
        "Falta una macro o variable macro, o hay un % entre comillas dobles (usa simples).",
    ),
    (
        "variable_sin_inicializar",
        "error",
        r"Variable \S+ is uninitialized|no est[aá] inicializada",
        "Nombre de variable mal escrito: SAS la creó vacía.",
    ),
    (
        "columna_repetida",
        "aviso",
        r"already exists on file|ya existe en el archivo",
        "Dos tablas traen la misma columna y SAS se quedó con la primera: lista las columnas.",
    ),
    (
        "operacion_invalida",
        "aviso",
        r"Division by zero|Divisi[oó]n (?:por|entre) cero|Invalid (?:\(or missing\) )?arguments? to"
        r"|[Mm]athematical operations could not|operaciones matem[aá]ticas",
        "Algunas cuentas no se pudieron hacer y quedaron vacías.",
    ),
    (
        "dato_invalido",
        "aviso",
        r"Invalid (?:numeric )?data|[Dd]atos (?:num[eé]ricos )?no v[aá]lidos",
        "Un texto no se pudo leer como número o fecha.",
    ),
    (
        "conversion",
        "aviso",
        r"values have been converted to|valores .{0,20}convertido",
        "SAS cambió el tipo de una columna por su cuenta; hazlo tú con PUT o INPUT.",
    ),
    (
        "duplicados_borrados",
        "aviso",
        r"duplicate key values were deleted|valores de clave duplicados",
        "NODUPKEY conserva una fila cualquiera de cada llave.",
    ),
    (
        "formato_faltante",
        "aviso",
        r"[Ff]ormat \S+ (?:was )?not found|could not be loaded|no se (?:ha )?encontr\w+ el formato",
        "Falta un formato y el valor mostrado puede no ser el correcto.",
    ),
)
_COMPILADAS = tuple(
    (regla, gravedad, re.compile(patron.replace(" ", r"\s+")), porque)
    for regla, gravedad, patron, porque in _REGLAS
)

_SECRETO = re.compile(r"\{(?:sas|ecd)\w*\}[0-9A-Za-z+/=]+", re.IGNORECASE)
_CLAVE = re.compile(
    r"(?i)\b(\w*(?:password|passwd|pwd|pw|token|secret)|proxypass|pass|authkey|api_?key)"
    r"(\s*=\s*)(\"[^\"]*\"|'[^']*'|[^\s;)]+)"
)
_REGISTRO = re.compile(r"^(?:RULE|REGLA):|^\d+\s+CHAR\s|^(?:ZONE|NUMR)\s|^\S+=|_ERROR_=|^\s+\S+=\S")
# «Invalid numeric data, NOMBRE='Ana'», «INPUT('123',8.)», «converting the varchar value 'Ana'»:
# el mensaje cita el dato de una fila.
_CITA_DATOS = re.compile(
    r"data|datos|argument|function|funci[oó]n|value|valor|convert|literal|duplicate|duplicad", re.I
)
_CITADO = re.compile(r"'[^']*'(?!n\b)|\"[^\"]*\"(?!n\b)")
_ARGUMENTOS = re.compile(r"((?:function|funci[oó]n)\s+\w+\s*)\(.*\)", re.I)
_NO_ES_FILA = re.compile(
    r"^(?:MPRINT|MLOGIC|SYMBOLGEN)\(|^\s*(?:real|cpu|user|system) (?:cpu )?time\b"
    r"|^\s+[\s_\d-]+$|^MLSAS_"
)


@dataclass(frozen=True)
class Riesgo:
    """Una nota de SAS que puede cambiar el resultado."""

    regla: str
    gravedad: str
    linea: str
    porque: str = ""


@dataclass(frozen=True)
class Bitacora:
    """Resumen de una bitácora."""

    errores: list[str] = field(default_factory=list)
    riesgos: list[Riesgo] = field(default_factory=list)
    tablas: dict[str, tuple[int, int]] = field(default_factory=dict)

    @property
    def bloqueos(self) -> list[Riesgo]:
        return [r for r in self.riesgos if r.gravedad == "error"]

    @property
    def avisos(self) -> list[Riesgo]:
        return [r for r in self.riesgos if r.gravedad != "error"]

    @property
    def sirve(self) -> bool:
        """``True`` si no hubo errores ni notas que cambien el resultado."""
        return not self.errores and not self.bloqueos

    def filas_de(self, tabla: str, libreria: str = "WORK") -> tuple[int, int] | None:
        """(filas, columnas) de una tabla creada en este envío, o ``None`` si no se creó."""
        nombre = tabla if "." in tabla else f"{libreria}.{tabla}"
        return self.tablas.get(nombre.upper())


def mensajes(texto: str) -> list[tuple[str, str]]:
    """Mensajes de SAS como ``(tipo, texto)``, uniendo los que ocupan varias líneas.

    Las líneas de código que SAS repite empiezan con un número, así que un ``%PUT ERROR:``
    escrito en el programa no cuenta como error hasta que se ejecuta.
    """
    salida: list[tuple[str, str]] = []
    abierto = False
    for linea in texto.splitlines():
        coincide = _PREFIJO.match(linea)
        if coincide:
            tipo = {"NOTA": "NOTE", "ADVERTENCIA": "WARNING", "AVISO": "WARNING"}.get(
                coincide["tipo"], coincide["tipo"]
            )
            codigo = (coincide["codigo"] or "").strip()
            cuerpo = coincide["texto"].strip()
            salida.append((tipo, f"[{codigo}] {cuerpo}" if codigo else cuerpo))
            abierto = True
        elif abierto and linea[:1] in (" ", "\t") and linea.strip():
            tipo, cuerpo = salida[-1]
            salida[-1] = (tipo, f"{cuerpo} {linea.strip()}")
        else:
            abierto = False
    return salida


def leer(texto: str, permitidos: Iterable[str] = ()) -> Bitacora:
    """Interpreta la bitácora de un envío.

    ``permitidos`` son fragmentos de mensajes que el programa acepta (por ejemplo, un producto
    cartesiano a propósito contra una tabla de un solo renglón).
    """
    aceptados = [p.strip().lower() for p in permitidos if p and p.strip()]
    errores: list[str] = []
    riesgos: list[Riesgo] = []
    tablas: dict[str, tuple[int, int]] = {}
    vistos: set[tuple[str, str]] = set()

    for tipo, cuerpo in mensajes(texto):
        if tipo == "ERROR":
            errores.append(limpiar(_sin_valores(cuerpo)))
            continue
        encontrada = _FILAS.search(cuerpo)
        if encontrada and tipo == "NOTE":
            # «There were N observations read from...» no crea nada: esa nota no calza aquí
            # porque el número va antes que el nombre de la tabla.
            tablas[encontrada["tabla"].upper()] = (
                int(encontrada["filas"]),
                int(encontrada["columnas"]),
            )
        conocida = False
        for regla, gravedad, patron, porque in _COMPILADAS:
            if not patron.search(cuerpo):
                continue
            conocida = True
            if any(a in cuerpo.lower() or a == regla for a in aceptados):
                break
            if (regla, cuerpo) not in vistos:
                vistos.add((regla, cuerpo))
                riesgos.append(Riesgo(regla, gravedad, limpiar(_sin_valores(cuerpo)), porque))
            break
        if tipo == "WARNING" and not conocida and not any(a in cuerpo.lower() for a in aceptados):
            if ("warning", cuerpo) not in vistos:
                vistos.add(("warning", cuerpo))
                riesgos.append(Riesgo("otro_aviso", "aviso", limpiar(_sin_valores(cuerpo))))
    return Bitacora(errores, riesgos, tablas)


def _sin_valores(cuerpo: str) -> str:
    """Tapa los datos que SAS o la base de origen citan dentro de un mensaje."""
    cuerpo = _ARGUMENTOS.sub(r"\1(<oculto>)", cuerpo)
    return _CITADO.sub("<oculto>", cuerpo) if _CITA_DATOS.search(cuerpo) else cuerpo


def para_guardar(texto: str, codigo: str) -> str:
    """La bitácora de ``codigo`` sin claves ni datos, lista para dejarla en el disco.

    Un ``PUT`` puede escribir cualquier cosa en la bitácora, así que se conserva sólo lo que se
    reconoce: el eco del programa, los mensajes de SAS y los tiempos.
    """
    propias = {" ".join(x.split()) for x in codigo.splitlines()}
    salida: list[str] = []
    mensaje = False
    for linea in texto.splitlines():
        eco = re.match(r"\d+\s*(?:[!+]\s*)?(.*)$", linea)
        if not linea.strip():
            mensaje = False
        elif m := _PREFIJO.match(linea):
            mensaje = True
            linea = linea[: m.start("texto")] + _sin_valores(m["texto"])
        elif eco and " ".join(eco[1].split()) in propias:
            mensaje = False
        elif mensaje and linea[0] in " \t":
            linea = _CITADO.sub("<oculto>", linea)
        elif not _NO_ES_FILA.search(linea):
            mensaje, linea = False, "<renglón oculto: puede traer datos>"
            if salida[-1:] == [linea]:
                continue
        salida.append(linea)
    return limpiar("\n".join(salida))


def sin_claves(texto: str) -> str:
    """Tapa las contraseñas de SAS, codificadas o escritas tal cual."""
    return _CLAVE.sub(r"\1\2<oculto>", _SECRETO.sub("<oculto>", texto))


def limpiar(texto: str) -> str:
    """Quita claves y también los registros de datos que SAS copia al encontrar un error.

    Cuando un paso DATA lee un valor inválido, SAS escribe la fila completa en la bitácora.
    Esa fila puede ser de una persona real, así que no se guarda ni se le muestra al agente.
    """
    texto = sin_claves(texto)
    lineas = texto.splitlines()
    if len(lineas) <= 1:
        return texto
    return "\n".join(linea for linea in lineas if not _REGISTRO.search(linea))
