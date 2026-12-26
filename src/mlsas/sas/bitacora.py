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
# Hasta el espacio o el cierre, sin llevarse la comilla de afuera: noprompt="uid=a;pwd=b"
_VALOR = r"(?:(?:\"[^\"]*\")+|(?:'[^']*')+|[^\s;)]+?(?=['\"]?(?:[\s;)]|$)))"
_NOMBRE_CLAVE = (
    r"(?:\w*(?:password|passwd|pwd|psw|pw|token|secret)\d*|(?:\w*_|meta|proxy)?pass\d*|authkey"
    r"|encryptkey|api_?key|\w*contrase[^\s=:;,'\"()]*)"
)
_CLAVE = re.compile(rf"(?i)\b({_NOMBRE_CLAVE})(\s*=\s*){_VALOR}")
# Una cadena de conexión: la clave llega hasta el punto y coma, aunque traiga espacios o signos.
_CADENA = re.compile(r"\"[^\"]*\"|'[^']*'")
_CLAVE_EN_CADENA = re.compile(rf"(?i)\b({_NOMBRE_CLAVE}\s*=\s*)[^\s;][^;\n]*(?=.)", re.S)
# Las contraseñas de tabla son nombres de SAS: «read=1» es una columna.
_CLAVE_TABLA = re.compile(
    r"(?i)(?<![\w.&])((?:read|write|alter)\s*=\s*)(?:'[^']+'|\"[^\"]+\"|[a-z_&][\w&]*\b(?!\.\w))"
)
_PWENCODE = re.compile(rf"(?i)(\bproc\s+pwencode\b[^;]*?\bin\s*=\s*){_VALOR}")
# En una macro el nombre puede seguir: clave_ora, pwd_dwh.
_NOMBRE_MACRO = rf"(?:{_NOMBRE_CLAVE}(?:_\w+)?|\w*clave\w*)"
VALOR_MACRO = r"(?:%\w+\((?:[^()]|\([^()]*\))*\)|\"[^\"]*\"|'[^']*'|[^;])+"
_CLAVE_MACRO = re.compile(
    rf"(?i)(%let\s+(?P<let>{_NOMBRE_MACRO})\s*=\s*)(?P<a>{VALOR_MACRO})"
    rf"|(\bsymputx?\s*\(\s*['\"](?P<symput>{_NOMBRE_MACRO})\s*['\"]\s*,\s*)(?P<b>{_VALOR})"
    rf"|(\bmacro\s+variable\s+(?P<ver>{_NOMBRE_MACRO})\s+resolves\s+to\s+)(?P<c>.+)"
    rf"|(\bparameter\s+(?P<par>{_NOMBRE_MACRO})\s+has\s+value\s+)(?P<d>.+)"
    r"|(%(?!(?:if|let|put|(?:nr)?str|sysfunc|sysevalf|eval)\b)\w+(?:\s+\w+)?\s*\("
    r"(?:[^;]*?[,\s])??(?P<arg>\w*clave\w*)\s*=\s*)(?P<e>'[^']*'|\"[^\"]*\"|[^\s,;)]+)"
)
# «clave» también es la llave de una tabla: %let clave=id_cliente se deja.
_SOLO_NOMBRES = re.compile(r"[^\W\d]*(?:[\s.,&'\"()][^\W\d]*)*")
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
    texto = _SECRETO.sub("<oculto>", texto)
    texto = _CADENA.sub(lambda m: _CLAVE_EN_CADENA.sub(r"\1<oculto>", m[0]), texto)
    texto = _CLAVE_MACRO.sub(_tapar_macro, texto)
    texto = _CLAVE.sub(r"\1\2<oculto>", _PWENCODE.sub(r"\1<oculto>", texto))
    return _CLAVE_TABLA.sub(r"\1<oculto>", texto)


def _tapar_macro(m: re.Match[str]) -> str:
    nombre = m["let"] or m["symput"] or m["ver"] or m["par"] or m["arg"]
    valor = m["a"] or m["b"] or m["c"] or m["d"] or m["e"]
    if "clave" in nombre.lower() and _SOLO_NOMBRES.fullmatch(valor):
        return m[0]
    return m[0][: -len(valor)] + "<oculto>"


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
