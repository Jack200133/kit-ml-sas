"""Abre la documentación que ya existe: Excel, CSV, Word, Markdown o texto.

Todo se reduce a dos cosas: hojas (tablas de celdas) y, si es un documento, su texto. Los PDF y
los formatos viejos de Office no se leen: se le pide a la persona que los guarde en uno nuevo.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import islice
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from ..errores import DependenciaFaltante, ErrorConfiguracion
from .texto import leer_texto, una_linea

Hoja = list[list[str]]

MAXIMO_MB = 30  # un diccionario no pesa tanto: seguramente trae datos
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_OTROS = {
    ".xls": "Ábrelo en Excel y guárdalo como .xlsx.",
    ".xlsb": "Ábrelo en Excel y guárdalo como .xlsx.",
    ".ods": "Guárdalo como .xlsx.",
    ".doc": "Ábrelo en Word y guárdalo como .docx.",
    ".rtf": "Ábrelo en Word y guárdalo como .docx.",
    ".odt": "Guárdalo como .docx.",
    ".pdf": "Ábrelo con Word (lo convierte solo), revisa las tablas y guárdalo como .docx.",
}


@dataclass
class Documento:
    """Un archivo abierto. ``texto`` va vacío si el archivo es sólo una tabla."""

    ruta: Path
    hojas: dict[str, Hoja] = field(default_factory=dict)
    texto: str = ""

    def agregar(self, nombre: str, filas: Hoja) -> None:
        """Guarda una hoja que tenga algo; si el nombre se repite, lo numera."""
        if not any(map(any, filas)):
            return
        base = nombre = una_linea(nombre) or f"Tabla {len(self.hojas) + 1}"
        n = 2
        while nombre in self.hojas:
            nombre, n = f"{base} ({n})", n + 1
        self.hojas[nombre] = filas


def abrir(ruta: Path) -> Documento:
    if not ruta.is_file():
        raise ErrorConfiguracion(f"No existe el archivo {ruta}.", "Revisa la ruta.")
    if ruta.stat().st_size > MAXIMO_MB * 1_000_000:
        raise ErrorConfiguracion(
            f"{ruta.name} pesa más de {MAXIMO_MB} MB: es mucho para un diccionario.",
            "Si trae datos además de la documentación, deja sólo la hoja que describe las tablas.",
        )
    tipo = ruta.suffix.lower()
    if tipo in (".xlsx", ".xlsm"):
        return _excel(ruta)
    if tipo == ".docx":
        return _word(ruta)
    if tipo in (".csv", ".tsv", ".txt", ".md"):
        return _texto(ruta)
    raise ErrorConfiguracion(
        f"No sé leer archivos {tipo or 'sin extensión'}.",
        _OTROS.get(tipo, "Se aceptan .xlsx, .csv, .docx, .md y .txt."),
    )


# --- Excel ----------------------------------------------------------------------------------


def _excel(ruta: Path) -> Documento:
    try:
        import openpyxl
    except ImportError as error:
        raise DependenciaFaltante(
            "openpyxl",
            "leer archivos de Excel",
            'Instálalo con: pip install "kit-ml-sas[excel]". O guarda la hoja como CSV.',
        ) from error
    try:
        libro = openpyxl.load_workbook(ruta, data_only=True)
    except Exception as error:  # openpyxl deja pasar errores de muchas clases
        raise ErrorConfiguracion(
            f"No se puede abrir {ruta.name}.",
            "Puede tener contraseña o estar dañado. Ábrelo en Excel, guárdalo como .xlsx sin "
            "contraseña y repite.",
        ) from error
    documento = Documento(ruta)
    for hoja in libro.worksheets:
        filas = [[_celda(valor) for valor in fila] for fila in hoja.iter_rows(values_only=True)]
        for rango in hoja.merged_cells.ranges:  # el valor combinado vale para todas sus filas
            for fila in filas[rango.min_row : rango.max_row]:
                fila[rango.min_col - 1] = filas[rango.min_row - 1][rango.min_col - 1]
        documento.agregar(hoja.title, filas)
    return documento


def _celda(valor: Any) -> str:
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    if isinstance(valor, (date, datetime)):
        valor = valor.isoformat()[:10]
    return una_linea(valor)


# --- texto ----------------------------------------------------------------------------------


def _texto(ruta: Path) -> Documento:
    texto = leer_texto(ruta)
    documento = Documento(ruta)
    if ruta.suffix.lower() != ".md" and (separador := _separador(texto)):
        lector = csv.reader(io.StringIO(texto), delimiter=separador)
        documento.agregar(ruta.stem, [[una_linea(celda) for celda in fila] for fila in lector])
        return documento
    documento.texto = texto
    titulo, filas = "", []
    for linea in [*texto.splitlines(), ""]:
        if linea.lstrip().startswith("|"):
            celdas = [una_linea(celda) for celda in linea.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-+:?", celda) for celda in celdas):
                filas.append(celdas)
        elif filas:
            documento.agregar(titulo, filas)
            filas = []
        if linea.strip() and not linea.lstrip().startswith("|"):
            titulo = linea.strip("#* \t")[:80]
    return documento


def _separador(texto: str) -> str:
    """El que parte casi todos los renglones; vacío si el archivo no es una tabla.

    Cuenta renglones y no líneas: Excel deja saltos dentro de una celda.
    """
    for separador in (";", "\t", "|", ","):
        renglones = csv.reader(io.StringIO(texto), delimiter=separador)
        try:
            filas = list(islice((fila for fila in renglones if any(fila)), 30))
        except csv.Error:
            continue
        if filas and sum(len(fila) > 1 for fila in filas) >= 0.8 * len(filas):
            return separador
    return ""


# --- Word -----------------------------------------------------------------------------------


def _word(ruta: Path) -> Documento:
    try:
        with zipfile.ZipFile(ruta) as archivo:
            raiz = ElementTree.fromstring(archivo.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise ErrorConfiguracion(
            f"No se puede abrir {ruta.name}.",
            "Puede tener contraseña o ser un .doc con otro nombre. Guárdalo en Word como .docx.",
        ) from error
    documento = Documento(ruta)
    lineas: list[str] = []
    titulo = ""
    for bloque in _bloques(raiz.find(f"{_W}body")):
        if bloque.tag == f"{_W}tbl":
            filas = _tabla_de_word(bloque)
            documento.agregar(titulo, filas)
            lineas += ["", *(f"| {' | '.join(fila)} |" for fila in filas), ""]
        elif texto := _parrafo(bloque):
            titulo = texto[:80]
            lineas.append(f"{_nivel(bloque)}{texto}\n")
    documento.texto = "\n".join(lineas).strip() + "\n"
    return documento


def _bloques(nodo: Any) -> Iterator[Any]:
    """Párrafos y tablas en orden, también los que están dentro de un control de contenido."""
    for hijo in nodo if nodo is not None else ():
        if hijo.tag in (f"{_W}p", f"{_W}tbl"):
            yield hijo
        elif hijo.tag == f"{_W}sdt":
            yield from _bloques(hijo.find(f"{_W}sdtContent"))


def _parrafo(nodo: Any) -> str:
    partes = []
    for hijo in nodo.iter():
        if hijo.tag == f"{_W}t":
            partes.append(hijo.text or "")
        elif hijo.tag in (f"{_W}tab", f"{_W}br", f"{_W}p"):
            partes.append(" ")
    return una_linea("".join(partes))


def _nivel(parrafo: Any) -> str:
    """``"## "`` para un título de nivel 2. Word en español los llama ``Ttulo2``."""
    estilo = parrafo.find(f"{_W}pPr/{_W}pStyle")
    nivel = (
        re.fullmatch(r"(?:Heading|T[ií]?tulo)([1-4])", estilo.get(f"{_W}val", ""))
        if (estilo is not None)
        else None
    )
    return "#" * int(nivel[1]) + " " if nivel else ""


def _tabla_de_word(tabla: Any) -> Hoja:
    filas: Hoja = []
    for fila in tabla.findall(f"{_W}tr"):
        celdas: list[str] = []
        for celda in fila.findall(f"{_W}tc"):
            texto = _parrafo(celda)
            combinada = celda.find(f"{_W}tcPr/{_W}vMerge")
            if combinada is not None and combinada.get(f"{_W}val") != "restart" and filas:
                arriba = filas[-1]
                texto = arriba[len(celdas)] if len(celdas) < len(arriba) else texto
            ancho = celda.find(f"{_W}tcPr/{_W}gridSpan")
            vacias = int(ancho.get(f"{_W}val", "1")) - 1 if ancho is not None else 0
            celdas += [texto, *[""] * vacias]
        filas.append(celdas)
    return filas
