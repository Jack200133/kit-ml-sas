"""Leer y escribir los archivos del catálogo, los haya guardado quien los haya guardado.

Las fichas las editan personas, a veces con Bloc de notas o Excel: pueden llegar con marca BOM,
con la codificación de Windows o con ``;`` como separador. Se lee todo eso y se escribe siempre
igual: UTF-8, saltos de línea sencillos y de una sola vez.
"""

from __future__ import annotations

import csv
import io
import os
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..errores import ErrorMLSAS

_UTF16 = (b"\xff\xfe", b"\xfe\xff")  # así guarda Excel el «texto Unicode»
_ACENTOS = dict.fromkeys(range(0x0300, 0x0370))
# Una etiqueta la escribe cualquiera: los controles descomponen la pantalla y los invisibles
# esconden frases que una persona no ve y un agente sí lee.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_INVISIBLES = re.compile(
    "[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e0fff]"
)


def plano(valor: object) -> str:
    """Minúsculas y sin acentos: SAS guarda «TELEFONO» y la gente busca «teléfono»."""
    if valor is None:
        return ""
    return unicodedata.normalize("NFD", str(valor)).translate(_ACENTOS).lower()


def normal(valor: object) -> str:
    """Forma comparable de un título: ``"¿Dato físico?"`` queda como ``dato_fisico``."""
    return re.sub(r"[^a-z0-9]+", "_", plano(valor)).strip("_")


def una_linea(valor: object) -> str:
    """Sin saltos de línea, espacios repetidos, caracteres de control ni invisibles."""
    if valor is None:
        return ""
    return " ".join(sin_invisibles(str(valor)).split())


def sin_invisibles(texto: str) -> str:
    """Quita lo que una persona no vería; deja los saltos de línea y los tabuladores."""
    return _INVISIBLES.sub("", _CONTROL.sub(" ", texto))


def recortar(texto: str, largo: int) -> str:
    return texto if len(texto) <= largo else texto[: largo - 1].rstrip() + "…"


def contar(n: int, uno: str, varios: str = "") -> str:
    """``1 tabla``, ``1,200 tablas``."""
    return f"{n:,} {uno if n == 1 else varios or uno + 's'}"


def como_lista(valor: Any) -> list[Any]:
    """Un campo que puede venir vacío, solo o como lista."""
    if valor in (None, "", [], {}):
        return []
    return valor if isinstance(valor, list) else [valor]


# --- archivos -------------------------------------------------------------------------------


def leer_texto(ruta: Path) -> str:
    """Texto en UTF-8 o, si no lo es, en la codificación de Windows en español."""
    datos = ruta.read_bytes()
    try:
        texto = datos.decode("utf-16" if datos[:2] in _UTF16 else "utf-8-sig")
    except UnicodeDecodeError:
        texto = datos.decode("cp1252", errors="replace")
    return texto.replace("\r\n", "\n")


def escribir(ruta: Path, texto: str) -> bool:
    """Reemplaza el archivo completo. Devuelve ``False`` si ya estaba igual y no lo tocó."""
    datos = texto.encode("utf-8")
    temporal = ruta.with_name(f".{ruta.name}.{os.getpid()}.tmp")
    try:
        if ruta.is_file() and ruta.read_bytes() == datos:
            return False
        ruta.parent.mkdir(parents=True, exist_ok=True)
        temporal.write_bytes(datos)
        os.replace(temporal, ruta)
    except PermissionError as error:
        temporal.unlink(missing_ok=True)
        raise ErrorMLSAS(
            f"No pude escribir {ruta}.",
            "Ciérralo si lo tienes abierto (suele ser Excel) y repite el comando. Si está en una "
            "carpeta compartida, revisa que tengas permiso de escritura.",
        ) from error
    return True


def leer_csv(ruta: Path) -> list[dict[str, str]]:
    """Filas de un CSV del catálogo; lista vacía si no existe."""
    if not ruta.is_file():
        return []
    texto = leer_texto(ruta)
    titulos = texto.partition("\n")[0]
    separador = ";" if titulos.count(";") > titulos.count(",") else ","
    lector = csv.DictReader(io.StringIO(texto), delimiter=separador)
    return [{k: v or "" for k, v in fila.items() if k} for fila in lector]


def escribir_csv(ruta: Path, campos: Sequence[str], filas: Iterable[Mapping[str, Any]]) -> bool:
    """Escribe sólo ``campos``, una fila por línea, para que git muestre bien los cambios."""
    memoria = io.StringIO()
    escritor = csv.writer(memoria, lineterminator="\n")
    escritor.writerow(campos)
    escritor.writerows([una_linea(fila.get(c)) for c in campos] for fila in filas)
    return escribir(ruta, memoria.getvalue())
