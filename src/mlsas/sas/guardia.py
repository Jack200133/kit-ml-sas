"""Revisa un programa SAS antes de enviarlo: sólo puede escribir donde se le permitió.

Es un cinturón de seguridad, no una cerradura. Lee el texto del programa, así que evita el
accidente (un agente o una persona que borra una tabla del negocio por error), pero no a
alguien que quiera saltárselo. La protección de verdad es que la cuenta de SAS tenga sólo
permiso de lectura sobre las librerías del negocio.

Regla general: ante la duda, bloquea. Un destino que depende de una macro sin resolver, una macro
que no está en el programa, un ``%INCLUDE`` o un ``CALL EXECUTE`` no se pueden revisar, y por eso
no pasan.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from ..errores import ErrorGuardia
from . import bitacora

_NOMBRE = r"(?:[A-Za-z_&%][\w&.%]*|'[^']*'[nN]\b|\"[^\"]*\"[nN]\b)"
_DESTINO = rf"(?:{_NOMBRE}\s*\.\s*)?{_NOMBRE}"
# En SQL el nombre también puede ir entre comillas, que aquí ya llegan vacías: una ruta, o
# "LIBRERIA"."TABLA" en FEDSQL.
_DESTINO_SQL = rf"(?:''|{_NOMBRE})(?:\s*\.\s*(?:''|{_NOMBRE}))*"
_SI_EXISTE = r"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?"


@dataclass(frozen=True)
class Bloqueo:
    """Una sentencia que no se debe enviar."""

    linea: int
    sentencia: str
    motivo: str
    que_hacer: str = ""

    def __str__(self) -> str:
        texto = f"línea {self.linea}: {self.motivo}\n      {self.sentencia}"
        return f"{texto}\n      Qué hacer: {self.que_hacer}" if self.que_hacer else texto


# «fin:» y «%fin:» marcan a dónde salta un GOTO; lo que sigue es otra sentencia.
_ETIQUETA = re.compile(r"\s*%?[A-Za-z_]\w*\s*:(?!=)")
_LLAMADA_SOLA = re.compile(r"\s*(?:%\w+\s*(?:\(.*\))?|%?\w+\s*:)\s*", re.S)
_DATOS = re.compile(r"\s*(?:DATALINES|CARDS|LINES|PARMCARDS)(4?)\s*", re.I)


def _blancos(texto: str) -> str:
    return re.sub(r"[^\n]", " ", texto)


def _leer_comilla(codigo: str, i: int) -> int:
    """Dónde termina el texto que empieza en ``i``, o -1 si no se cierra."""
    return codigo.find(codigo[i], i + 1) + 1 or -1


def _es_comilla(codigo: str, i: int) -> bool:
    # %' y %" son comillas sueltas dentro de %STR(...): no abren un texto.
    return codigo[i] in "'\"" and codigo[i - 1 : i] != "%"


def quitar_comentarios(codigo: str) -> str:
    """Reemplaza los comentarios por espacios, sin mover las líneas ni tocar los textos.

    También vacía los renglones de datos de un ``DATALINES``: no son código, y un apóstrofo en
    un nombre haría que el programa que sigue pareciera un texto.
    """
    salida: list[str] = []
    i, n = 0, len(codigo)
    sentencia = 0  # posición en ``salida`` donde empieza la sentencia actual
    en_data = False
    while i < n:
        c = codigo[i]
        if codigo.startswith("/*", i):
            fin = codigo.find("*/", i + 2)
            fin = n if fin < 0 else fin + 2
            salida.append(_blancos(codigo[i:fin]))
            i = fin
            continue
        if _es_comilla(codigo, i):
            fin = _leer_comilla(codigo, i)
            fin = n if fin < 0 else fin
            salida.append(codigo[i:fin])
            i = fin
            continue
        if c == "*" or codigo.startswith("%*", i):
            antes = "".join(salida[sentencia:])
            # %MI_MACRO() no lleva punto y coma, y lo que sigue ya es otra sentencia.
            if not antes.strip() or _LLAMADA_SOLA.fullmatch(antes):
                fin = codigo.find(";", i)
                fin = n if fin < 0 else fin + 1
                salida.append(_blancos(codigo[i:fin]))
                i = fin
                continue
        salida.append(c)
        i += 1
        if c == ";":
            texto = "".join(salida[sentencia:-1])
            sentencia = len(salida)
            palabra = re.match(r"\s*(\w+)", texto)
            if palabra and palabra[1].upper() in ("DATA", "PROC", "RUN", "QUIT"):
                en_data = palabra[1].upper() == "DATA"
            datos = _DATOS.fullmatch(texto) if en_data else None
            if datos:
                fin = re.compile(r"^;;;;.*$" if datos[1] else r"^[^\n;]*;.*$", re.M).search(
                    codigo, codigo.find("\n", i) + 1 or n
                )
                hasta = fin.end() if fin else n
                salida.append(_blancos(codigo[i:hasta]))
                i, sentencia, en_data = hasta, len(salida), False
    return "".join(salida)


def comilla_abierta(limpio: str) -> int | None:
    """Posición de una comilla que no se cierra, en un programa ya sin comentarios."""
    i = 0
    while i < len(limpio):
        if _es_comilla(limpio, i):
            fin = _leer_comilla(limpio, i)
            if fin < 0:
                return i
            i = fin
        else:
            i += 1
    return None


def sentencias(codigo: str) -> list[tuple[int, str]]:
    """Divide por ``;`` fuera de comillas. Devuelve ``(línea, sentencia)``."""
    limpio = quitar_comentarios(codigo)
    salida: list[tuple[int, str]] = []
    linea = inicio = 1
    desde = i = 0

    def cerrar(hasta: int) -> None:
        nonlocal linea, inicio
        crudo = limpio[desde:hasta]
        texto = crudo.strip()
        inicio = linea + crudo[: len(crudo) - len(crudo.lstrip())].count("\n")
        linea += crudo.count("\n")
        if texto:
            salida.append((inicio, texto))

    while i < len(limpio):
        if _es_comilla(limpio, i):
            fin = _leer_comilla(limpio, i)
            i = len(limpio) if fin < 0 else fin
            continue
        if limpio[i] == ";":
            cerrar(i)
            desde = i + 1
        i += 1
    cerrar(len(limpio))
    return salida


def resolver_macros(texto: str, valores: Mapping[str, str]) -> str:
    """Sustituye ``&NOMBRE`` y ``&NOMBRE.`` por su valor conocido (varias pasadas)."""
    conocidos = {k.upper(): str(v) for k, v in valores.items()}

    def cambiar(m: re.Match[str]) -> str:
        return conocidos.get(m[1].upper(), m[0])

    for _ in range(5):
        nuevo = re.sub(r"&([A-Za-z_]\w*)\.?", cambiar, texto.replace("&&", "&"))
        if nuevo == texto:
            break
        texto = nuevo
    return texto


def _separar(destino: str) -> tuple[str, str]:
    partes = re.split(r"\s*\.\s*", destino.strip(), maxsplit=1)
    return ("WORK", partes[0]) if len(partes) == 1 else (partes[0], partes[1])


def _sin_textos(sentencia: str) -> str:
    """Vacía los textos entre comillas, menos los nombres tipo ``'Mi tabla'n``."""
    return re.sub(
        r"(?<!%)(?:'[^']*'|\"[^\"]*\")(n\b)?",
        lambda m: m[0] if m[1] else "''",
        sentencia,
        flags=re.I,
    )


def _sin_parentesis(texto: str) -> str:
    """Quita lo que va entre paréntesis, también anidado: son opciones de cada tabla."""
    while (corto := re.sub(r"\([^()]*\)", " ", texto)) != texto:
        texto = corto
    return texto


_PROHIBIDAS: tuple[tuple[str, str, str], ...] = (
    (
        r"^\s*(?:X\s*(?:$|''|\s[\w&%/])|(?:SYSTASK|WAITFOR)\b(?!\s*=)|DM\s*'')",
        "ejecuta comandos del sistema operativo",
        "",
    ),
    (
        r"%SYSEXEC\b|\bCALL\s+SYSTEM\s*\(|\bSYSTEM\s*\(",
        "ejecuta comandos del sistema operativo",
        "",
    ),
    (
        r"%INC(?:LUDE)?\b",
        "incluye otro programa que no se puede revisar",
        "Copia ese código dentro del paso.",
    ),
    (
        r"\bCALL\s+EXECUTE\s*\(|\b(?:DOSUBL?|RUN_MACRO|RUN_SASFILE)\s*\(|^\s*%UNQUOTE\s*\(",
        "genera código que no se puede revisar",
        "Escribe las sentencias completas en el paso.",
    ),
    (
        r"^\s*FILENAME\b.*\b(?:PIPE|FTP|SFTP|URL|EMAIL|SOCKET|WEBDAV|S3|HADOOP|AZURE)\b",
        "abre un canal hacia fuera de SAS",
        "Baja los datos con: mlsas extraer.",
    ),
    (
        r"^\s*PROC\s+(?:EXPORT|HTTP|SOAP|PRINTTO|CPORT|CIMPORT|DOWNLOAD|UPLOAD|GROOVY|LUA|PYTHON"
        r"|JAVAINFO|JSON|STREAM|HADOOP|SQOOP|S3|ARCHIVE|SCAPROC)\b",
        "saca datos o ejecuta código fuera del control del kit",
        "Deja el resultado en una tabla; el kit la baja.",
    ),
    (
        r"^\s*PROC\s+(?:IML|CAS|CASUTIL|REGISTRY|DBLOAD|ACCESS|METADATA|METALIB|AUTHLIB|DISPLAY"
        r"|BUILD|DOCUMENT)\b|^\s*PROC\s*[&%]",
        "usa un procedimiento que la guardia no sabe revisar",
        "Haz ese paso con PROC SQL o un paso DATA.",
    ),
    (
        r"\bLIBNAME\s*\(|^\s*OPTIONS\b.*\bUSER\s*=",
        "cambia la librería donde se escribe",
        "Escribe siempre en &LIB.",
    ),
    (
        r"\bCONNECTION\s+TO\s+\w+\s*\((?!\s*(?:%\w+\s*\(\s*)*[('\s]*(?:SELECT|WITH)\b)",
        "envía una orden directa a la base de datos",
        "Dentro de CONNECTION TO sólo se permite SELECT.",
    ),
    (r"^\s*LOCK\s+[A-Za-z&'\"]", "bloquea una tabla para los demás", ""),
    (
        r"^\s*(?:RSUBMIT|SIGNON|ENDSAS|%SYSRPUT|%?ABORT)\b",
        "controla la sesión o abre otra",
        "",
    ),
    (
        r"\b(?:FDELETE|DCREATE|FCOPY|FOPEN|MOPEN|DOPEN|DLGCDIR|RENAME)\s*\(",
        "toca archivos del servidor",
        "",
    ),
)
_PROHIBIDAS_C = tuple((re.compile(p, re.I | re.S), m, q) for p, m, q in _PROHIBIDAS)

# Lo que en SAS empieza con % y no es una macro escrita por alguien.
_DEL_LENGUAJE = frozenset(
    "ABORT BQUOTE BY COPY DISPLAY DO ELSE END EVAL GLOBAL GO GOTO IF INC INCLUDE INDEX INPUT "
    "LENGTH LET LOCAL MACRO MEND NRBQUOTE NRQUOTE NRSTR PUT QSCAN QSUBSTR QSYSFUNC QUOTE QUPCASE "
    "RETURN SCAN STR SUBSTR SUPERQ SYMDEL SYMEXIST SYMGLOBL SYMLOCAL SYSCALL SYSEVALF SYSEXEC "
    "SYSFUNC SYSGET SYSLPUT SYSMACDELETE SYSMACEXEC SYSMACEXIST SYSMEXECDEPTH SYSMEXECNAME SYSPROD "
    "SYSRPUT THEN TO UNQUOTE UNTIL UPCASE WHILE "
    # y las que SAS trae ya escritas
    "CMPRES COMPSTOR DATATYP LEFT LOWCASE QCMPRES QLEFT QLOWCASE QTRIM SYSRC TRIM VERIFY".split()
)
_LLAMADA = re.compile(r"\s*%(\w+)\s*")


def _fin_parentesis(texto: str, i: int) -> int:
    """Posición después del paréntesis que cierra al que abre en ``i``."""
    nivel = 0
    for k in range(i, len(texto)):
        nivel += {"(": 1, ")": -1}.get(texto[k], 0)
        if nivel == 0:
            return k + 1
    return len(texto)


def _sin_etiqueta(texto: str) -> str:
    return texto[m.end() :] if (m := _ETIQUETA.match(texto)) else texto


def _trozos(sentencia: str) -> list[str]:
    """Separa lo que SAS ejecuta aparte aunque no haya punto y coma en medio.

    ``%IF a %THEN x 'orden'``, ``%MI_MACRO(a) data LIB.T`` y ``%fin: data LIB.T`` esconden una
    sentencia completa.
    """
    trozos = re.split(r"%(?:THEN|ELSE)\b", sentencia, flags=re.I)
    if re.match(r"\s*(?:IF|ELSE|OTHERWISE)\b", sentencia, re.I):
        trozos = re.split(r"\b(?:THEN|ELSE|OTHERWISE)\b", sentencia, flags=re.I)
    salida = []
    for trozo in trozos:
        trozo = _sin_etiqueta(trozo)
        while (m := _LLAMADA.match(trozo)) and m[1].upper() not in _DEL_LENGUAJE:
            i = m.end()
            salida.append(trozo[: _fin_parentesis(trozo, i) if trozo[i : i + 1] == "(" else i])
            trozo = _sin_etiqueta(trozo[len(salida[-1]) :])
        if trozo.strip():
            salida.append(trozo)
    return salida


def _cambian_solas(codigo: str) -> set[str]:
    """Variables macro cuyo valor no se sabe leyendo: parámetros, ``INTO :X``, ``CALL SYMPUT``."""
    nombres: set[str] = set()
    for m in re.finditer(r"%MACRO\s+\w+\s*\(([^)]*)\)", codigo, re.I):
        nombres |= {x.split("=")[0].strip().upper() for x in m[1].split(",")}
    for m in re.finditer(r"\bINTO\s+(:.*?)(?:\bFROM\b|;|$)", codigo, re.I | re.S):
        nombres |= {x.upper() for x in re.findall(r":\s*(\w+)", m[1])}
    nombres |= {x.upper() for x in re.findall(r"\bSYMPUTX?\s*\(\s*['\"](\w+)", codigo, re.I)}
    nombres |= {x.upper() for x in re.findall(r"%DO\s+(\w+)\s*=", codigo, re.I)}
    return nombres - {""}


class _Revisor:
    def __init__(self, escribibles: Iterable[str], valores: Mapping[str, str], codigo: str):
        self.escribibles = {e.upper() for e in escribibles} | {"WORK"}
        self.valores = {k.upper(): str(v) for k, v in valores.items()}
        limpio = quitar_comentarios(codigo)
        self.dudosas = _cambian_solas(limpio)
        self.macros = {x.upper() for x in re.findall(r"%MACRO\s+(\w+)", limpio, re.I)}
        # Con %IF o dentro de una macro, el orden del texto no es el orden en que corre: vale
        # cualquiera de los valores que el programa le da a la variable.
        self.con_ramas = bool(re.search(r"%(?:MACRO|IF|DO|GOTO)\b", limpio, re.I))
        self.vistos = {k: {v} for k, v in self.valores.items()}
        for nombre in self.dudosas:
            self.valores.pop(nombre, None)
        if self.con_ramas:
            for m in re.finditer(r"%LET\s+(\w+)\s*=([^;]*)", limpio, re.I):
                self.vistos.setdefault(m[1].upper(), set()).add(m[2].strip())
        self.bloqueos: list[Bloqueo] = []
        self.destinos: list[tuple[str, str]] = []  # todos, también los que se permiten
        self.procedimiento = ""
        self.linea = 0
        self.texto = ""

    def bloquear(self, motivo: str, que_hacer: str = "") -> None:
        texto = bitacora.limpiar(" ".join(self.texto.split()))
        recorte = texto if len(texto) <= 160 else texto[:157] + "..."
        bloqueo = Bloqueo(self.linea, recorte, motivo, que_hacer)
        if bloqueo not in self.bloqueos:
            self.bloqueos.append(bloqueo)

    def destino(self, nombre: str, accion: str) -> None:
        """Exige que ``nombre`` esté en una librería donde se permite escribir."""
        self.destinos.append((accion, nombre))
        if nombre.startswith(("&", "%")) and "." not in nombre.rstrip("."):
            self.bloquear(
                f"{accion} en un destino que no se conoce hasta correr ({nombre})",
                f"Escribe también la librería: &LIB..{nombre}",
            )
            return
        libreria, _ = _separar(nombre)
        if "&" in libreria or "%" in libreria:
            self.bloquear(
                f"{accion} en una librería que depende de una macro sin resolver ({libreria})",
                "Define la macro con %LET en el mismo programa o en sas.parametros.",
            )
        elif libreria.upper() not in self.escribibles:
            permitidas = ", ".join(sorted(self.escribibles))
            self.bloquear(
                f"{accion} en {nombre.upper()}, fuera de las librerías de trabajo ({permitidas})",
                "Escribe en &LIB.; las librerías del negocio son sólo de lectura.",
            )

    # --- reglas por sentencia ---------------------------------------------------------

    def revisar(self, linea: int, original: str) -> None:
        self.linea, self.texto = linea, original
        for trozo in _trozos(original):
            self._trozo(trozo)

    def _trozo(self, original: str) -> None:
        for nombre in re.findall(r"%([A-Za-z_]\w*)", _sin_textos(original)):
            if nombre.upper() not in _DEL_LENGUAJE | self.macros:
                self.bloquear(
                    f"llama a la macro %{nombre}, que no está en el programa y no se puede revisar",
                    "Copia su definición (%MACRO ... %MEND) dentro del paso. Si es de Enterprise "
                    "Guide (%_eg_...), cámbiala por DROP TABLE.",
                )
        asignacion = re.match(r"^\s*%LET\s+([A-Za-z_]\w*)\s*=(.*)$", original, re.I | re.S)
        if asignacion and asignacion[1].upper() not in self.dudosas:
            self.valores[asignacion[1].upper()] = resolver_macros(
                asignacion[2].strip(), self.valores
            )
        if not asignacion and re.match(
            r"\s*(?:(?:&\w+\.*\s*)+$|&\w+\.*\s+(?:TABLE|VIEW|INTO)\b)",
            resolver_macros(original, self.valores),
            re.I,
        ):
            self.bloquear(
                "la sentencia sale de una variable macro y no se puede revisar",
                "Escribe la sentencia completa.",
            )
        for version in self._versiones(original):
            masa = _sin_textos(version)
            for patron, motivo, que_hacer in _PROHIBIDAS_C:
                if patron.search(masa) or ("FILENAME" in patron.pattern and patron.search(version)):
                    self.bloquear(motivo, que_hacer)
            if not asignacion:
                self._sentencia(masa, version)

    def _versiones(self, original: str) -> Iterable[str]:
        """El texto con las macros resueltas; varias veces si una puede valer cosas distintas."""
        base = resolver_macros(original, self.valores)
        yield base
        if not self.con_ramas or "&" not in original:
            return
        for nombre, valores in self.vistos.items():
            if len(valores) > 1 and nombre not in self.dudosas:
                for valor in valores:
                    otra = resolver_macros(original, {**self.valores, nombre: valor})
                    if otra != base:
                        yield otra

    def _sentencia(self, s: str, con_textos: str) -> None:
        palabra = (re.match(r"\s*%?([A-Za-z]\w*)", s) or [None, ""])[1].upper()
        if palabra == "PROC":
            self._proc(s)
        elif palabra == "DATA":
            self.procedimiento = "DATA"
            self._data(s)
        elif palabra in ("RUN", "QUIT"):
            self.procedimiento = ""
        elif palabra == "LIBNAME":
            self._libname(s)
        elif palabra == "ODS":
            self._ods(s)
        elif palabra == "FILE":
            if not re.match(r"\s*FILE\s+(?:PRINT|LOG)\b", s, re.I):
                self.bloquear(
                    "escribe un archivo en el servidor", "Deja el resultado en una tabla."
                )
        else:
            self._sql(s)
            self._salidas(s)
            self._hash(con_textos)
            if self.procedimiento == "DATASETS":
                self._datasets(palabra, s)
            if self.procedimiento in ("DATASETS", "CATALOG"):
                self._mueve(s)

    def _datasets(self, palabra: str, s: str) -> None:
        """En ``COPY``, OUT= es una librería; en ``APPEND`` y ``CONTENTS``, una tabla."""
        if palabra in ("CHANGE", "EXCHANGE", "RENAME", "LABEL", "MODIFY", "WHERE"):
            return  # ahí «base=» es el nombre de una tabla o de una columna
        for m in re.finditer(rf"\b(?:OUT(?:LIB|DD)?|BASE)\s*=\s*({_DESTINO})", s, re.I):
            if palabra == "APPEND":
                self.destino(m[1], "agrega filas")
            elif palabra == "CONTENTS":
                self.destino(m[1], "OUT= escribe")
            else:
                self.destino(f"{m[1].split('.')[0].strip()}._ALL_", "copia tablas")

    def _mueve(self, s: str) -> None:
        """``COPY ... MOVE`` borra las tablas del lugar de donde salen."""
        entrada = re.search(rf"\bIN(?:LIB|DD)?\s*=\s*({_NOMBRE})", s, re.I)
        if entrada and re.search(r"\bMOVE\b", s, re.I):
            self.destino(f"{entrada[1]}._ALL_", "MOVE borra las tablas originales")

    def _hash(self, texto: str) -> None:
        for m in re.finditer(r"\.\s*OUTPUT\s*\(([^)]*)", texto, re.I):
            tabla = re.search(r"\bDATASET\s*:\s*(['\"])\s*([^'\"(]*)", m[1], re.I)
            if tabla:
                self.destino(tabla[2].strip(), "un objeto hash escribe")
            else:
                self.bloquear(
                    "un objeto hash escribe en una tabla que no se conoce hasta correr",
                    "Escribe el nombre: h.output(dataset: 'TABLA').",
                )

    def _proc(self, s: str) -> None:
        nombre = re.match(r"\s*PROC\s+([A-Za-z_]\w*)", s, re.I)
        self.procedimiento = nombre[1].upper() if nombre else ""
        proc = self.procedimiento
        s = _sin_parentesis(s)
        self._salidas(s)
        self._mueve(s)
        datos = re.search(rf"\bDATA\s*=\s*({_DESTINO})", s, re.I)
        if proc == "SORT" and not re.search(r"\bOUT\s*=", s, re.I):
            if datos:
                self.destino(datos[1], "PROC SORT sin OUT= reescribe la tabla")
        elif proc == "DELETE" and datos:
            aparte = rf"\bLIB(?:RARY)?\s*=\s*({_NOMBRE})"
            libreria = re.search(aparte, s, re.I)
            # Se quita antes de leer las tablas: LIB= puede ir después de DATA=.
            lista = re.sub(aparte, " ", s, flags=re.I)
            inicio = re.search(r"\bDATA\s*=", lista, re.I).end()
            for tabla in re.findall(_DESTINO, lista[inicio:]):
                if libreria and "." not in tabla:
                    tabla = f"{libreria[1]}.{tabla}"
                self.destino(tabla, "borra una tabla")
        elif proc == "APPEND":
            base = re.search(rf"\b(?:BASE|OUT)\s*=\s*({_DESTINO})", s, re.I)
            if base:
                self.destino(base[1], "agrega filas")
        elif proc in ("DATASETS", "CATALOG", "FORMAT", "COPY", "MIGRATE", "FCMP"):
            for libreria in re.finditer(
                r"\b(?:LIB(?:RARY)?|DDNAME|DD|OUT(?:LIB|DD)?|CATALOG|CAT|C)\s*=\s*"
                rf"({_NOMBRE})",
                s,
                re.I,
            ):
                todas = f"{libreria[1].split('.')[0]}._ALL_"
                self.destino(todas, f"PROC {proc} modifica la librería")

    def _data(self, s: str) -> None:
        cuerpo = _sin_parentesis(re.sub(r"^\s*DATA\b", "", s, flags=re.I)).split("/")[0]
        if "''" in cuerpo:
            self._en_ruta()
        for tabla in re.findall(_DESTINO, cuerpo):
            if tabla.upper() not in ("_NULL_", "_DATA_", "_LAST_"):
                self.destino(tabla, "un paso DATA escribe")

    def _en_ruta(self) -> None:
        self.bloquear(
            "escribe en una ruta del servidor y no en una librería", "Escribe en &LIB..NOMBRE."
        )

    def _libname(self, s: str) -> None:
        m = re.match(rf"\s*LIBNAME\s+({_NOMBRE}|_ALL_)", s, re.I)
        nombre = m[1].upper() if m else ""
        if "&" in nombre or "%" in nombre:
            self.bloquear("LIBNAME con un nombre sin resolver", "Escribe el nombre completo.")
        elif nombre in self.escribibles | {"USER"}:  # con USER, «data X» deja de ir a WORK
            self.bloquear(
                f"redefine {nombre}, donde el kit sí puede escribir",
                "Usa otro nombre para la librería.",
            )

    def _ods(self, s: str) -> None:
        if re.search(r"\b(?:FILE|BODY|PATH|GPATH|PACKAGE)\s*=", s, re.I):
            self.bloquear(
                "ODS escribe un archivo en el servidor", "Deja el resultado en una tabla."
            )
        if re.match(r"\s*ODS\s+OUTPUT\b", s, re.I):
            for m in re.finditer(rf"=\s*({_DESTINO})", s):
                self.destino(m[1], "ODS OUTPUT escribe")
        if m := re.search(rf"\bDOCUMENT\b.*\bNAME\s*=\s*({_DESTINO})", s, re.I | re.S):
            self.destino(m[1], "ODS DOCUMENT escribe")

    def _salidas(self, s: str) -> None:
        if self.procedimiento in ("SQL", "DATA") or re.match(r"\s*(?:WHERE|LABEL)\b", s, re.I):
            return  # ahí OUT= no es una opción, sino una columna que se llama así
        s = _sin_parentesis(s)
        for m in re.finditer(
            rf"(?<![\w.&])((?:CNTL|DUP|UNI|UNIQUE)?OUT\w*)\s*=\s*(''|{_DESTINO})", s, re.I
        ):
            opcion = m[1].upper()
            if self.procedimiento in ("DATASETS", "COPY") and opcion in (
                "OUT",
                "OUTLIB",
                "OUTDD",
            ):
                continue  # ahí puede ser una librería: se revisa aparte
            if opcion in ("OUTOBS", "OUTENCODING", "OUTREP"):
                continue
            if m[2] == "''" or opcion == "OUTFILE":
                self._en_ruta()
            else:
                self.destino(m[2], f"{opcion}= escribe")
        if m := re.match(rf"\s*STORE\s+(?:OUT\s*=\s*)?({_DESTINO})", s, re.I):
            self.destino(m[1], "STORE escribe")
        if re.match(r"\s*CODE\b.*\bFILE\s*=", s, re.I | re.S):
            self._en_ruta()

    def _sql(self, s: str) -> None:
        uno, indice = f"({_DESTINO_SQL})", rf"INDEX\s+{_SI_EXISTE}{_NOMBRE}"
        for patron, accion in (
            # Entre CREATE y TABLE caben OR REPLACE, GLOBAL, TEMPORARY...
            (rf"CREATE\s+(?:\w+\s+){{0,4}}?(?:TABLE|VIEW)\s+{_SI_EXISTE}{uno}", "crea una tabla"),
            (rf"CREATE\s+(?:UNIQUE\s+)?{indice}\s+ON\s+{uno}", "crea un índice"),
            (
                rf"DROP\s+(?:TABLE|VIEW)\s+{_SI_EXISTE}((?:{_DESTINO_SQL}\s*,?\s*)+)",
                "borra una tabla",
            ),
            (rf"DROP\s+{indice}\s+(?:FROM|ON)\s+{uno}", "borra un índice"),
            (rf"DELETE\s+(?:\*\s+)?FROM\s+{uno}", "borra filas"),
            (rf"INSERT\s+INTO\s+{uno}", "inserta filas"),
            (rf"ALTER\s+(?:TABLE|VIEW)\s+{_SI_EXISTE}{uno}", "cambia una tabla"),
        ):
            for m in re.finditer(rf"\b{patron}", s, re.I):
                for tabla in re.findall(_DESTINO_SQL, m[1]):
                    self._destino_sql(tabla, accion)
        actualiza = re.match(rf"\s*UPDATE\s+{uno}", s, re.I)
        if actualiza and self.procedimiento != "DATA":  # en un paso DATA, UPDATE sólo lee
            self._destino_sql(actualiza[1], "actualiza filas")
        # «) BY x» es el final de un EXECUTE, y también de un ciclo: do i = 1 to dim(v) by 2
        ciclo = self.procedimiento == "DATA" or re.search(r"\bDO\b", s, re.I)
        if re.match(r"\s*EXEC(?:UTE)?\s*\(", s, re.I) or (
            not ciclo and re.search(r"\)\s*BY\s+\w+\s*$", s, re.I)
        ):
            self.bloquear(
                "envía una orden directa a la base de datos",
                "Usa SELECT ... FROM CONNECTION TO, que sólo lee.",
            )

    def _destino_sql(self, tabla: str, accion: str) -> None:
        if tabla.startswith("''"):
            self._en_ruta()
        else:
            self.destino(tabla, accion)


def revisar(
    codigo: str, escribibles: Iterable[str] = (), valores: Mapping[str, str] | None = None
) -> list[Bloqueo]:
    """Sentencias que no se deben enviar. Lista vacía si el programa puede correr.

    ``valores`` son las variables macro que el kit define antes del programa.
    """
    revisor = _recorrer(codigo, escribibles, valores or {})
    limpio = quitar_comentarios(codigo)
    abierta = comilla_abierta(limpio)
    if abierta is not None:
        revisor.linea = limpio.count("\n", 0, abierta) + 1
        revisor.texto = codigo.splitlines()[revisor.linea - 1]
        revisor.bloquear(
            "una comilla no se cierra: SAS toma como texto el resto del programa",
            "Busca la comilla que falta en esa línea o en la siguiente.",
        )
    return revisor.bloqueos


def _recorrer(codigo: str, escribibles: Iterable[str], valores: Mapping[str, str]) -> _Revisor:
    revisor = _Revisor(escribibles, valores, codigo)
    for linea, sentencia in sentencias(codigo):
        revisor.revisar(linea, sentencia)
    return revisor


def destinos(codigo: str) -> list[tuple[str, str]]:
    """Dónde escribe un programa, en orden: ``(acción, LIBRERIA.TABLA)``.

    La tabla es ``_ALL_`` cuando toca la librería completa. Lo que depende de una macro que el
    programa no define queda como está escrito: ``&LIB..TABLA``.
    """
    salida = []
    for accion, nombre in _recorrer(codigo, (), {}).destinos:
        nombre = re.sub(r"\s*\.\s*", ".", nombre.strip())
        nombre = re.sub(r"(['\"])(.*)\1n$", r"\2", nombre, flags=re.I | re.S).upper()
        if "." not in nombre and not nombre.startswith(("&", "%")):
            nombre = f"WORK.{nombre}"
        salida.append((accion, nombre))
    return salida


def exigir(
    codigo: str,
    escribibles: Iterable[str] = (),
    valores: Mapping[str, str] | None = None,
    nombre: str = "el programa",
) -> None:
    """Lanza :class:`ErrorGuardia` si ``codigo`` hace algo que no se permite."""
    bloqueos = revisar(codigo, escribibles, valores)
    if bloqueos:
        detalle = "\n".join(f"  - {b}" for b in bloqueos)
        raise ErrorGuardia(
            f"{nombre} no se envió a SAS. Motivos:\n{detalle}",
            "Corrige el programa. Si de verdad necesitas escribir en otra librería, agrégala a "
            "sas.librerias_escritura en proyecto.yaml (una persona debe aprobar ese cambio).",
        )
