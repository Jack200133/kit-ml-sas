"""Encontrar la tabla correcta por tema, sin saber cómo se llama.

Busca en nombres, títulos, sinónimos, descripciones, etiquetas y diccionarios importados. No
distingue acentos ni mayúsculas, porque SAS guarda «TELEFONO» y la gente escribe «teléfono».
"""

from __future__ import annotations

import re
from typing import Any

from ..config import Proyecto
from ..errores import ErrorConfiguracion
from .almacen import Catalogo
from .texto import contar, plano, recortar

MAXIMO = 12  # tablas que se muestran
_VACIAS = frozenset(
    "de la el los las un una unos unas y o en por para con del al que se su sus es son a cual "
    "cuales donde como cuando hay tiene cada tabla tablas columna columnas campo campos dato "
    "datos".split()
)
_RETIRADA = 0.3  # una tabla retirada sólo sale arriba si nada más responde


def palabras(texto: str) -> dict[str, str]:
    """Las que sirven para buscar: raíz sin plural y sin acentos -> como se escribió."""
    salida: dict[str, str] = {}
    for escrita in re.findall(r"\w+", texto.replace("_", " ")):
        palabra = plano(escrita)
        if palabra not in _VACIAS:
            raiz = re.sub(r"(?:es|s)$", "", palabra) if len(palabra) > 4 else palabra
            salida.setdefault(raiz, escrita)
    return salida


def _patron(palabra: str) -> re.Pattern[str]:
    """Una palabra corta sólo cuenta al empezar otra: «edad» no debe hallar «antigüedad»."""
    return re.compile(re.escape(palabra) if len(palabra) > 4 else rf"(?<![a-z]){palabra}")


def buscar(p: Proyecto | None, texto: str, maximo: int = MAXIMO) -> dict[str, Any]:
    """Tablas que hablan de ``texto``, de la que más a la que menos, con sus mejores columnas."""
    catalogo = Catalogo.abrir(p)
    if not catalogo.tablas:
        raise ErrorConfiguracion("Todavía no hay tablas en el catálogo.", catalogo.como_empezar())
    pedidas = palabras(texto)
    patrones = {raiz: _patron(raiz) for raiz in pedidas}
    if not patrones:
        raise ErrorConfiguracion(
            f"«{texto}» no dice qué buscar.", 'Escribe el tema: mlsas catalogo buscar "saldo"'
        )
    puntajes = []
    halladas: set[str] = set()
    for tabla in catalogo.tablas:
        puntos, columnas, presentes = _puntuar(catalogo, tabla, patrones)
        halladas |= presentes
        if puntos:
            puntajes.append((puntos, tabla, columnas))
    puntajes.sort(key=lambda x: (-x[0], x[1]))
    return {
        "texto": texto,
        "total": len(puntajes),
        "sin_encontrar": [escrita for raiz, escrita in pedidas.items() if raiz not in halladas],
        "tablas": [_resultado(catalogo, tabla, cols) for _, tabla, cols in puntajes[:maximo]],
    }


def _puntuar(
    catalogo: Catalogo, tabla: str, patrones: dict[str, re.Pattern[str]]
) -> tuple[float, list[str], set[str]]:
    """Puntos de una tabla, sus tres mejores columnas y las palabras que aparecieron."""
    ficha = catalogo.ficha_de(tabla)
    campos = [
        (6, plano(tabla)),
        (4, plano(catalogo.descripcion(tabla)[0])),
        (1, plano(" ".join(catalogo.notas(tabla).get("", [])))),
    ]
    if ficha:
        campos += [
            (6, plano(ficha.campo("title"))),
            (6, plano(" ".join(map(str, ficha.lista("sinonimos"))))),
            (3, plano(" ".join(map(str, [*ficha.lista("tags"), ficha.campo("dominio")])))),
            (1, plano(" ".join(ficha.secciones.values()))),
        ]
    puntos = 0.0
    presentes: set[str] = set()
    for palabra, patron in patrones.items():
        for peso, contenido in campos:
            if patron.search(contenido):
                puntos += peso
                presentes.add(palabra)
    columnas = []
    for nombre, significado in _textos_de_columnas(catalogo, tabla).items():
        valor = 0
        for palabra, patron in patrones.items():
            hallada = 3 * bool(patron.search(plano(nombre))) + 2 * bool(patron.search(significado))
            if hallada:
                valor += hallada
                presentes.add(palabra)
        if valor:
            columnas.append((valor, nombre))
    columnas.sort(key=lambda x: -x[0])
    puntos += sum(valor for valor, _ in columnas[:5])
    puntos *= len(presentes) / len(patrones)  # vale más hablar de todo que mucho de una cosa
    if ficha and ficha.estado == "deprecated":
        puntos *= _RETIRADA
    return puntos, [nombre for _, nombre in columnas[:3]], presentes


def _textos_de_columnas(catalogo: Catalogo, tabla: str) -> dict[str, str]:
    """Todo lo que se ha dicho de cada columna, sin armar la columna completa."""
    ficha = catalogo.ficha_de(tabla)
    partes = {c["columna"]: [c["etiqueta"]] for c in catalogo.leer(tabla, "columnas")}
    for nombre, nota in (ficha.notas if ficha else {}).items():
        partes.setdefault(nombre, []).append(nota)
    for nombre, filas in catalogo.diccionario(tabla).items():
        if nombre:
            partes.setdefault(nombre, []).extend(
                f"{f['significado']} {f.get('notas', '')}" for f in filas
            )
    return {nombre: plano(" ".join(textos)) for nombre, textos in partes.items()}


def _resultado(catalogo: Catalogo, tabla: str, columnas: list[str]) -> dict[str, Any]:
    ficha = catalogo.ficha_de(tabla)
    lineas = {c.nombre: c.linea() for c in catalogo.columnas(tabla)} if columnas else {}
    return {
        "tabla": tabla,
        "titulo": ficha.campo("title") if ficha else "",
        "descripcion": catalogo.descripcion(tabla)[0],
        "estado": ficha.estado if ficha else "sin ficha",
        "reemplazo": ficha.campo("superseded_by") if ficha else "",
        "columnas": [lineas[nombre] for nombre in columnas],
    }


def como_texto(d: dict[str, Any]) -> str:
    tablas = d["tablas"]
    if not tablas:
        return (
            f"Ninguna tabla habla de «{d['texto']}».\n"
            "Prueba con otra palabra o pregunta a quien conoce los datos. No adivines nombres de "
            "tablas ni de columnas."
        )
    titulo = f"{contar(d['total'], 'tabla')} sobre «{d['texto']}»"
    if d["total"] > len(tablas):
        titulo += f"; se muestran las {len(tablas)} mejores"
    if d["sin_encontrar"]:
        titulo += f". Ninguna menciona: {', '.join(d['sin_encontrar'])}"
    bloques = [titulo]
    for t in tablas:
        lineas = [f"{t['tabla']} [{estado(t)}]"]
        if resumen := " — ".join(x for x in (t["titulo"], t["descripcion"]) if x):
            lineas.append(f"  {recortar(resumen, 200)}")
        lineas += [f"  · {recortar(linea, 200)}" for linea in t["columnas"]]
        bloques.append("\n".join(lineas))
    bloques.append(f"Antes de usar una, lee su ficha: mlsas catalogo ver {tablas[0]['tabla']}")
    return "\n\n".join(bloques)


def estado(t: dict[str, Any]) -> str:
    """El estado de una ficha, en palabras."""
    if t["estado"] == "deprecated":
        return f"RETIRADA, usa {t['reemplazo'] or 'otra'}"
    return {"stable": "revisada", "draft": "borrador"}.get(t["estado"], t["estado"])
