"""Notas que un agente saca de un manual, con su cita, para que una persona las acepte.

Un agente puede leer un manual de 200 páginas y proponer qué anotar, pero también puede inventar.
Por eso no escribe en las fichas: deja propuestas en ``importado/propuestas/*.yaml``, cada una con
la frase exacta que la respalda, y aquí se comprueba que esa frase esté de verdad en el texto::

    propuestas:
      - tabla: DWH.CLIENTES_MES
        campo: "columna:ESTADO"
        texto: "X = anulado; los anulados siguen en la tabla"
        cita: "Los registros anulados permanecen en la tabla por auditoría"
        fuente: importado/fuentes/manual.md
        estado: pendiente          # o aceptada, o rechazada: lo cambia una persona
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..errores import ErrorMLSAS
from ..salida import Hallazgo
from . import yaml_texto
from .almacen import Catalogo
from .texto import como_lista, contar, leer_texto, plano, una_linea

MINIMO_CITA = 15  # letras: una cita más corta aparece por casualidad en cualquier manual


def revisar(catalogo: Catalogo) -> list[Hallazgo]:
    """Citas que no están en su fuente y cuántas propuestas esperan respuesta."""
    hallazgos = []
    for carpeta in catalogo.carpetas:
        for ruta in sorted((carpeta / "importado" / "propuestas").glob("*.y*ml")):
            donde = catalogo.mostrar(ruta)
            try:
                datos = yaml_texto.leer(leer_texto(ruta))
            except ErrorMLSAS as error:
                hallazgos.append(Hallazgo("error", donde, error.mensaje, error.que_hacer))
                continue
            pendientes = 0
            for n, propuesta in enumerate(como_lista(datos.get("propuestas")), 1):
                problema = _problema(carpeta, propuesta)
                if problema:
                    hallazgos.append(
                        Hallazgo("error", donde, f"propuesta {n}: {problema}", "Bórrala.")
                    )
                elif plano(propuesta.get("estado")) in ("", "pendiente"):
                    pendientes += 1
            if pendientes:
                hallazgos.append(
                    Hallazgo(
                        "aviso",
                        donde,
                        f"{contar(pendientes, 'propuesta')} por decidir",
                        "Pasa a la ficha las que aceptes y cambia su estado a aceptada o "
                        "rechazada.",
                    )
                )
    return hallazgos


def _problema(carpeta: Path, propuesta: Any) -> str:
    if not isinstance(propuesta, dict):
        return "no tiene campos"
    faltan = [c for c in ("tabla", "campo", "texto", "cita", "fuente") if not propuesta.get(c)]
    if faltan:
        return f"le falta {', '.join(faltan)}"
    fuentes = (carpeta / "importado" / "fuentes").resolve()
    fuente = (carpeta / una_linea(propuesta["fuente"])).resolve()
    if not fuente.is_relative_to(fuentes) or not fuente.is_file():
        return "su fuente no es un archivo de importado/fuentes/"
    cita = _comparable(propuesta["cita"])
    if len(cita) < MINIMO_CITA:
        return "la cita es muy corta para comprobarla"
    if cita not in _comparable(leer_texto(fuente)):
        return "la cita no aparece en la fuente"
    return ""


def _comparable(texto: object) -> str:
    """Sin acentos, signos ni saltos de línea: el manual y la cita se cortan distinto."""
    return re.sub(r"[^a-z0-9]+", " ", plano(texto)).strip()
