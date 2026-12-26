"""Revisa un programa SAS antes de enviarlo: sólo puede escribir donde se le permitió.

Es un cinturón de seguridad, no una cerradura. Lee el texto del programa, así que evita el
accidente (un agente o una persona que borra una tabla del negocio por error), pero no a
alguien que quiera saltárselo. La protección de verdad es que la cuenta de SAS tenga sólo
permiso de lectura sobre las librerías del negocio.

Regla general: ante la duda, bloquea. Un destino que depende de una macro sin resolver, un
``%INCLUDE`` o un ``CALL EXECUTE`` no se pueden revisar, y por eso no pasan.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from ..errores import ErrorGuardia

_NOMBRE = r"(?:[A-Za-z_&%][\w&.%]*|'[^']*'n|\"[^\"]*\"n)"
_DESTINO = rf"(?:{_NOMBRE}\s*\.\s*)?{_NOMBRE}"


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


def quitar_comentarios(codigo: str) -> str:
    """Reemplaza los comentarios por espacios, sin mover las líneas ni tocar los textos."""
    salida: list[str] = []
    i, n = 0, len(codigo)
    inicio_sentencia = True
    while i < n:
        c = codigo[i]
        if codigo.startswith("/*", i):
            fin = codigo.find("*/", i + 2)
            fin = n if fin < 0 else fin + 2
            salida.append(re.sub(r"[^\n]", " ", codigo[i:fin]))
            i = fin
            continue
        if c in "'\"":
            fin = codigo.find(c, i + 1)
            fin = n if fin < 0 else fin + 1
            salida.append(codigo[i:fin])
            i = fin
            inicio_sentencia = False
            continue
        if inicio_sentencia and (c == "*" or codigo.startswith("%*", i)):
            fin = codigo.find(";", i)
            fin = n if fin < 0 else fin + 1
            salida.append(re.sub(r"[^\n]", " ", codigo[i:fin]))
            i = fin
            continue
        if c == ";":
            inicio_sentencia = True
        elif not c.isspace():
            inicio_sentencia = False
        salida.append(c)
        i += 1
    return "".join(salida)


def sentencias(codigo: str) -> list[tuple[int, str]]:
    """Divide por ``;`` fuera de comillas. Devuelve ``(línea, sentencia)``."""
    limpio = quitar_comentarios(codigo)
    salida: list[tuple[int, str]] = []
    linea, inicio, actual = 1, 1, []
    comilla = ""
    for c in limpio:
        if not actual and not c.isspace():
            inicio = linea
        if comilla:
            if c == comilla:
                comilla = ""
        elif c in "'\"":
            comilla = c
        elif c == ";":
            texto = "".join(actual).strip()
            if texto:
                salida.append((inicio, texto))
            actual = []
            continue
        if actual or not c.isspace():
            actual.append(c)
        if c == "\n":
            linea += 1
    texto = "".join(actual).strip()
    if texto:
        salida.append((inicio, texto))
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
    return re.sub(r"'[^']*'(?!n)|\"[^\"]*\"(?!n)", "''", sentencia)


_PROHIBIDAS: tuple[tuple[str, str, str], ...] = (
    (r"^\s*(?:X|SYSTASK|WAITFOR)\b(?!\s*=)", "ejecuta comandos del sistema operativo", ""),
    (
        r"%SYSEXEC\b|\bCALL\s+SYSTEM\s*\(|\bSYSTEM\s*\(",
        "ejecuta comandos del sistema operativo",
        "",
    ),
    (
        r"^\s*%INC(?:LUDE)?\b",
        "incluye otro programa que no se puede revisar",
        "Copia ese código dentro del paso.",
    ),
    (
        r"\bCALL\s+EXECUTE\s*\(|\bDOSUBL\s*\(",
        "genera código que no se puede revisar",
        "Escribe las sentencias completas en el paso.",
    ),
    (
        r"^\s*FILENAME\b.*\b(?:PIPE|FTP|SFTP|URL|EMAIL|SOCKET|WEBDAV|S3|HADOOP|AZURE)\b",
        "abre un canal hacia fuera de SAS",
        "Baja los datos con: mlsas extraer.",
    ),
    (
        r"^\s*PROC\s+(?:EXPORT|HTTP|SOAP|PRINTTO|CPORT|CIMPORT|DOWNLOAD|UPLOAD|GROOVY|LUA|PYTHON|JAVAINFO|JSON)\b",
        "saca datos o ejecuta código fuera del control del kit",
        "Deja el resultado en una tabla; el kit la baja.",
    ),
    (
        r"^\s*(?:RSUBMIT|SIGNON|ENDSAS|%SYSRPUT|ABORT)\b",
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


class _Revisor:
    def __init__(self, escribibles: Iterable[str], valores: Mapping[str, str]):
        self.escribibles = {e.upper() for e in escribibles} | {"WORK"}
        self.valores = {k.upper(): str(v) for k, v in valores.items()}
        self.bloqueos: list[Bloqueo] = []
        self.procedimiento = ""
        self.linea = 0
        self.texto = ""

    def bloquear(self, motivo: str, que_hacer: str = "") -> None:
        texto = " ".join(self.texto.split())
        recorte = texto if len(texto) <= 160 else texto[:157] + "..."
        bloqueo = Bloqueo(self.linea, recorte, motivo, que_hacer)
        if bloqueo not in self.bloqueos:
            self.bloqueos.append(bloqueo)

    def destino(self, nombre: str, accion: str) -> None:
        """Exige que ``nombre`` esté en una librería donde se permite escribir."""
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
        asignacion = re.match(r"^\s*%LET\s+([A-Za-z_]\w*)\s*=(.*)$", original, re.I | re.S)
        if asignacion:
            self.valores[asignacion[1].upper()] = resolver_macros(
                asignacion[2].strip(), self.valores
            )
        for patron, motivo, que_hacer in _PROHIBIDAS_C:
            if patron.search(_sin_textos(original)) or (
                "FILENAME" in patron.pattern and patron.search(original)
            ):
                self.bloquear(motivo, que_hacer)
        if asignacion:
            return

        s = _sin_textos(resolver_macros(original, self.valores))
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
            if self.procedimiento == "DATASETS":
                for m in re.finditer(rf"\bOUT\s*=\s*({_NOMBRE})", s, re.I):
                    self.destino(f"{m[1]}.X", "copia tablas")

    def _proc(self, s: str) -> None:
        nombre = re.match(r"\s*PROC\s+([A-Za-z_]\w*)", s, re.I)
        self.procedimiento = nombre[1].upper() if nombre else ""
        proc = self.procedimiento
        self._salidas(s)
        datos = re.search(rf"\bDATA\s*=\s*({_DESTINO})", s, re.I)
        if proc == "SORT" and not re.search(r"\bOUT\s*=", s, re.I):
            if datos:
                self.destino(datos[1], "PROC SORT sin OUT= reescribe la tabla")
        elif proc == "DELETE" and datos:
            for tabla in re.findall(_DESTINO, s[datos.start(1) :]):
                self.destino(tabla, "borra una tabla")
        elif proc == "APPEND":
            base = re.search(rf"\b(?:BASE|OUT)\s*=\s*({_DESTINO})", s, re.I)
            if base:
                self.destino(base[1], "agrega filas")
        elif proc in ("DATASETS", "CATALOG", "FORMAT", "COPY", "MIGRATE", "FCMP"):
            libreria = re.search(
                rf"\b(?:LIB(?:RARY)?|DDNAME|DD|OUT|CATALOG|CAT|C|OUTLIB)\s*=\s*({_NOMBRE})", s, re.I
            )
            if libreria:
                self.destino(f"{libreria[1].split('.')[0]}.X", f"PROC {proc} modifica la librería")

    def _data(self, s: str) -> None:
        cuerpo = re.sub(r"^\s*DATA\b", "", s, flags=re.I).split("/")[0]
        while True:  # quita opciones entre paréntesis, también anidadas
            corto = re.sub(r"\([^()]*\)", " ", cuerpo)
            if corto == cuerpo:
                break
            cuerpo = corto
        for tabla in re.findall(_DESTINO, cuerpo):
            if tabla.upper() not in ("_NULL_", "_DATA_", "_LAST_"):
                self.destino(tabla, "un paso DATA escribe")

    def _libname(self, s: str) -> None:
        m = re.match(rf"\s*LIBNAME\s+({_NOMBRE}|_ALL_)", s, re.I)
        nombre = m[1].upper() if m else ""
        if "&" in nombre or "%" in nombre:
            self.bloquear("LIBNAME con un nombre sin resolver", "Escribe el nombre completo.")
        elif nombre in self.escribibles:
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

    def _salidas(self, s: str) -> None:
        for m in re.finditer(rf"\b(OUT\w*)\s*=\s*({_DESTINO})", s, re.I):
            if self.procedimiento in ("DATASETS", "COPY") and m[1].upper() == "OUT":
                continue  # ahí OUT= es una librería, no una tabla
            if m[1].upper() in ("OUTOBS", "OUTENCODING", "OUTREP"):
                continue
            self.destino(m[2], f"{m[1].upper()}= escribe")

    def _sql(self, s: str) -> None:
        for patron, accion in (
            (rf"\bCREATE\s+(?:TABLE|VIEW)\s+({_DESTINO})", "crea una tabla"),
            (rf"\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+\w+\s+ON\s+({_DESTINO})", "crea un índice"),
            (rf"\bDROP\s+(?:TABLE|VIEW)\s+((?:{_DESTINO}\s*,?\s*)+)", "borra una tabla"),
            (rf"\bDROP\s+INDEX\s+\w+\s+(?:FROM|ON)\s+({_DESTINO})", "borra un índice"),
            (rf"\bDELETE\s+(?:\*\s+)?FROM\s+({_DESTINO})", "borra filas"),
            (rf"\bINSERT\s+INTO\s+({_DESTINO})", "inserta filas"),
            (rf"^\s*UPDATE\s+({_DESTINO})\s+(?:AS\s+\w+\s+|\w+\s+)?SET\b", "actualiza filas"),
            (rf"\bALTER\s+TABLE\s+({_DESTINO})", "cambia una tabla"),
        ):
            for m in re.finditer(patron, s, re.I):
                for tabla in re.findall(_DESTINO, m[1]):
                    self.destino(tabla, accion)
        if re.match(r"\s*EXEC(?:UTE)?\s*\(", s, re.I) or re.search(r"\)\s*BY\s+\w+\s*$", s, re.I):
            self.bloquear(
                "envía una orden directa a la base de datos",
                "Usa SELECT ... FROM CONNECTION TO, que sólo lee.",
            )


def revisar(
    codigo: str, escribibles: Iterable[str] = (), valores: Mapping[str, str] | None = None
) -> list[Bloqueo]:
    """Sentencias que no se deben enviar. Lista vacía si el programa puede correr.

    ``valores`` son las variables macro que el kit define antes del programa.
    """
    revisor = _Revisor(escribibles, valores or {})
    for linea, sentencia in sentencias(codigo):
        revisor.revisar(linea, sentencia)
    return revisor.bloqueos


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
