"""Cómo mostrar un conteo o un monto sin señalar a nadie.

De un conteo de 1 a 10 se puede llegar a una persona, y el monto más alto de una tabla es el de
alguien. Por eso los grupos chicos se ocultan, los porcentajes van sin decimales y los montos se
dan como percentiles de dos cifras, nunca como mínimo o máximo.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping

UMBRAL = 11  # menor cantidad de casos que se puede mostrar
_MAXIMO_VALORES = 12


def redondear(valor: float | None, cifras: int = 2) -> str:
    """Dos cifras significativas: ``1234567`` -> ``1,200,000``."""
    if valor is None or valor != valor:
        return ""
    if valor == 0:
        return "0"
    posicion = cifras - 1 - math.floor(math.log10(abs(valor)))
    texto = f"{round(valor, posicion):,.{max(0, posicion)}f}"
    return texto.rstrip("0").rstrip(".") if "." in texto else texto


def conteo(casos: int) -> str:
    return "menos de 11" if 0 < casos < UMBRAL else f"{casos:,}"


def porcentaje(casos: int, total: int) -> str:
    """Porcentaje que no deja calcular un grupo de menos de 11."""
    if not total:
        return "sin filas"
    if casos == 0:
        return "0%"
    if casos == total:
        return "100%"
    if casos < UMBRAL:
        return "menos de 11 filas"
    if total - casos < UMBRAL:
        return "casi todas"
    parte = 100 * casos / total
    return "<1%" if parte < 1 else ">99%" if parte > 99 else f"{parte:.0f}%"


def reparto(grupos: Iterable[tuple[str, int]]) -> str:
    """``A (62%), B (30%), otros (8%)``: los valores frecuentes, de mayor a menor.

    Si lo que se oculta suma menos de 11, se podría calcular restando; entonces se oculta también
    el grupo visible más chico.
    """
    ordenados = sorted(grupos, key=lambda par: (-par[1], par[0]))
    total = sum(casos for _, casos in ordenados)
    visibles = [par for par in ordenados if par[1] >= UMBRAL][:_MAXIMO_VALORES]
    ocultos = total - sum(casos for _, casos in visibles)
    while visibles and 0 < ocultos < UMBRAL:
        ocultos += visibles.pop()[1]
    partes = [f"{valor or 'vacío'} ({porcentaje(casos, total)})" for valor, casos in visibles]
    if ocultos and visibles:
        partes.append(f"otros ({porcentaje(ocultos, total)})")
    return ", ".join(partes)


def montos(medida: Mapping[str, str]) -> str:
    """``la mitad bajo 4,300; 8 de cada 10 entre 720 y 8,100``, con lo que haya de percentiles."""
    p10, p50, p90 = (medida.get(p, "") for p in ("p10", "p50", "p90"))
    if not p50:
        return ""
    return f"la mitad bajo {p50}" + (f"; 8 de cada 10 entre {p10} y {p90}" if p10 else "")
