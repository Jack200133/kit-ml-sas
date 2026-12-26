"""El índice: qué tabla usar para qué, y una línea por tabla agrupada por tema.

``indice.md`` se genera; nadie lo edita. La guía del principio es el texto de ``guia.md`` y cada
línea sale de su ficha.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..config import Proyecto
from ..errores import ErrorConfiguracion
from . import carpetas
from .almacen import Catalogo
from .nombres import separar
from .texto import contar, escribir, leer_texto, plano, recortar

ARCHIVO = "indice.md"
MAXIMO_DETALLE = 130  # con más tablas, una línea por cada una ya no cabe en una lectura
MAXIMO_NOMBRES = 100  # tablas sin ficha que se nombran por librería
SIN_TEMA = "Sin tema"
_AVISO = (
    "<!-- Lo escribe «mlsas catalogo indice». No lo edites: la guía se cambia en guia.md y cada "
    "línea, en la ficha de su tabla. -->"
)


def escribir_archivo(p: Proyecto | None) -> tuple[Path, bool]:
    """Escribe el índice de la carpeta donde el kit escribe. Dice también si algo cambió."""
    carpeta = carpetas.de_escritura(p)
    ruta = carpeta / ARCHIVO
    return ruta, escribir(ruta, para_archivo(carpeta))


def para_archivo(carpeta: Path) -> str:
    """El contenido de ``indice.md``: sólo las tablas de esa carpeta, con enlaces."""
    cuerpo = componer(Catalogo([carpeta]), con_enlaces=True)
    encabezado = '---\ntitle: "Catálogo de tablas SAS"\nprivado: true\n---'
    return f"{encabezado}\n\n{_AVISO}\n\n{cuerpo}\n"


def ver(p: Proyecto | None, dominio: str = "") -> dict[str, Any]:
    """El índice de todas las carpetas juntas, para leerlo en pantalla."""
    catalogo = Catalogo.abrir(p)
    temas = _por_tema(catalogo)
    if dominio and plano(dominio) not in map(plano, temas):
        raise ErrorConfiguracion(
            f"No hay tablas del tema «{dominio}».", f"Temas: {', '.join(temas) or 'ninguno'}."
        )
    return {
        "temas": {tema: tablas for tema, tablas in temas.items()},
        "sin_ficha": _sin_ficha(catalogo),
        "texto": componer(catalogo, dominio),
    }


def componer(catalogo: Catalogo, dominio: str = "", con_enlaces: bool = False) -> str:
    """Texto del índice. Con ``dominio``, sólo las tablas de ese tema y siempre con detalle."""
    temas = _por_tema(catalogo)
    detalle = bool(dominio) or sum(map(len, temas.values())) <= MAXIMO_DETALLE
    bloques = [] if dominio else [guia(catalogo)]
    for tema, tablas in temas.items():
        if dominio and plano(tema) != plano(dominio):
            continue
        if detalle:
            lineas = "\n".join(_linea(catalogo, tabla, con_enlaces) for tabla in tablas)
            bloques.append(f"# {tema}\n\n{lineas}")
        else:
            bloques.append(f"# {tema} ({contar(len(tablas), 'tabla')})\n\n{', '.join(tablas)}")
    if not detalle:
        bloques.append(
            "Son demasiadas para describirlas todas aquí. El detalle de un tema se ve con "
            "«mlsas catalogo indice --dominio TEMA»."
        )
    if not dominio:
        bloques += [_ilegibles(catalogo), _texto_sin_ficha(catalogo)]
    return "\n\n".join(bloque for bloque in bloques if bloque) or "El catálogo está vacío."


def guia(catalogo: Catalogo) -> str:
    """El texto de ``guia.md`` sin sus instrucciones, que van en comentarios."""
    for carpeta in catalogo.carpetas:
        ruta = carpeta / "guia.md"
        if ruta.is_file():
            texto = re.sub(r"<!--.*?-->", "", leer_texto(ruta), flags=re.S)
            texto = re.sub(r"\A\s*---\n.*?\n---\n", "", texto, flags=re.S)
            texto = re.sub(r"\n{3,}", "\n\n", texto).strip()
            if re.search(r"^[^#\s]", texto, re.M):  # sólo títulos: todavía no han escrito nada
                return texto
    return ""


def _por_tema(catalogo: Catalogo) -> dict[str, list[str]]:
    temas: dict[str, tuple[str, list[str]]] = {}
    for tabla, ficha in sorted(catalogo.fichas.items()):
        tema = str(ficha.campo("dominio")) or SIN_TEMA
        temas.setdefault(plano(tema), (tema[:1].upper() + tema[1:], []))[1].append(tabla)
    ordenados = sorted(temas, key=lambda clave: (clave == plano(SIN_TEMA), clave))
    return {temas[clave][0]: temas[clave][1] for clave in ordenados}


def _linea(catalogo: Catalogo, tabla: str, con_enlaces: bool) -> str:
    ficha = catalogo.fichas[tabla]
    nombre = f"[{tabla}](tablas/{ficha.ruta.name})" if con_enlaces else tabla
    descripcion = recortar(catalogo.descripcion(tabla)[0].rstrip("."), 200) or "sin describir"
    partes = [f"* {nombre} - {descripcion}"]
    if ficha.estado == "stable":
        partes.append(f"Una fila es: {ficha.campo('grano')}")
        if columna := ficha.campo("corte.columna"):
            partes.append(f"Corte: {columna}")
    elif ficha.estado == "deprecated":
        partes.append(f"RETIRADA, usa {ficha.campo('superseded_by') or 'otra'}")
    else:
        partes.append("BORRADOR")
    return ". ".join(partes)


def _ilegibles(catalogo: Catalogo) -> str:
    if not catalogo.ilegibles:
        return ""
    lineas = "\n".join(f"* {ruta.name}" for ruta in catalogo.ilegibles)
    return f"# Fichas que no se pueden leer\n\nCorrígelas con «mlsas catalogo validar».\n\n{lineas}"


def _sin_ficha(catalogo: Catalogo) -> dict[str, list[str]]:
    salida: dict[str, list[str]] = {}
    for tabla, (_, fila) in sorted(catalogo.automaticas.items()):
        if tabla not in catalogo.fichas and not fila.get("ausente"):
            libreria, nombre = separar(tabla)
            salida.setdefault(libreria, []).append(nombre)
    return salida


def _texto_sin_ficha(catalogo: Catalogo) -> str:
    librerias = _sin_ficha(catalogo)
    if not librerias:
        return ""
    lineas = []
    for libreria, tablas in librerias.items():
        faltan = len(tablas) - MAXIMO_NOMBRES
        resto = f"... y {faltan:,} más" if faltan > 0 else ""
        lineas.append(f"{libreria}: {', '.join(tablas[:MAXIMO_NOMBRES])}{resto}")
    return (
        "# Sin ficha\n\nSólo se sabe lo que dice SAS. Búscalas con «mlsas catalogo buscar» y pide "
        "su ficha antes de usarlas.\n\n" + "\n\n".join(lineas)
    )
