"""Cómo se separa el pasado del futuro para medir sin engañarse.

Un modelo se evalúa siempre con períodos que no vio, en el mismo orden en que ocurriría en
producción. Los cortes de *validación* sirven para elegir; los de *prueba*, los más recientes,
se miran una sola vez y son los que se reportan.
"""

from __future__ import annotations

import zlib
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .config import Proyecto
from .errores import ErrorDatos
from .periodos import Periodo

if TYPE_CHECKING:
    import pandas as pd

_CUBETAS = 100
_COMPARACION = 8


@dataclass(frozen=True)
class Corte:
    """Una prueba en el tiempo: se entrena hasta ``origen`` y se evalúa en ``periodos``."""

    nombre: str
    uso: str  # validacion | prueba | comparacion | monitoreo
    origen: Periodo | None = None
    periodos: tuple[Periodo, ...] = ()
    cubetas: tuple[int, ...] = ()  # sólo por_entidad: grupos de casos que se evalúan
    reservadas: tuple[int, ...] = ()  # grupos que no se usan ni para entrenar
    hasta: Periodo | None = None  # sólo por_entidad: último período con el objetivo ya conocido

    @property
    def descripcion(self) -> str:
        if self.origen is None:
            return f"{len(self.cubetas)}% de los casos"
        ultimo = self.periodos[-1]
        hasta = f" a {ultimo}" if len(self.periodos) > 1 else ""
        return f"entrena hasta {self.origen}, evalúa {self.periodos[0]}{hasta}"


def cortes(p: Proyecto, ultimo: Periodo, medibles: Collection[Periodo] = ()) -> list[Corte]:
    """Cortes de validación y prueba, del más antiguo al más reciente.

    ``ultimo`` es el último período con el objetivo ya conocido, y ``medibles``, los que traen
    algo que medir. Un corte que sólo evalúa un domingo cerrado no dice nada: se toma otro.
    """
    v = p.validacion
    if v.esquema == "por_entidad":
        return _por_entidad(v.cortes, ultimo)
    lista = _en_el_tiempo(p, ultimo, v.cortes + v.prueba, medibles)
    salida = []
    for i, (origen, periodos) in enumerate(lista):
        es_prueba = i >= v.cortes
        numero = i - v.cortes + 1 if es_prueba else i + 1
        uso = "prueba" if es_prueba else "validacion"
        salida.append(Corte(f"{uso}_{numero}", uso, origen, periodos))
    return salida


def cortes_de_comparacion(
    p: Proyecto, primero: Periodo, ultimo: Periodo, medibles: Collection[Periodo] = ()
) -> list[Corte]:
    """Todos los cortes que la historia permite, hasta ocho, para comparar dos modelos.

    Con tres cortes no se distingue una mejora de 5% de la casualidad; con ocho, casi siempre.
    El más antiguo conserva al menos la mitad de la historia para entrenar.
    """
    minimos = cortes(p, ultimo, medibles)
    if p.validacion.esquema == "por_entidad":
        return minimos
    mitad = primero.distancia(ultimo) // 2
    lista = [
        (origen, periodos)
        for origen, periodos in _en_el_tiempo(p, ultimo, max(_COMPARACION, len(minimos)), medibles)
        if primero.distancia(origen) >= mitad
    ]
    if len(lista) <= len(minimos):
        return minimos
    return [
        Corte(f"corte_{i}", "comparacion", origen, periodos)
        for i, (origen, periodos) in enumerate(lista, 1)
    ]


def _en_el_tiempo(
    p: Proyecto, ultimo: Periodo, total: int, medibles: Collection[Periodo]
) -> list[tuple[Periodo, tuple[Periodo, ...]]]:
    """``total`` pares (origen, períodos evaluados), del más antiguo al más reciente."""
    v = p.validacion
    cuantos = v.horizonte if p.es_pronostico else 1
    # En el momento de predecir el corte s sólo se conocen los objetivos que ya maduraron.
    hueco = 1 if p.es_pronostico else max(1, p.datos.maduracion)
    primero = min(medibles, default=ultimo)
    lista: list[tuple[Periodo, tuple[Periodo, ...]]] = []
    hasta = ultimo
    while len(lista) < total:
        periodos = tuple(hasta.mas(-n) for n in reversed(range(cuantos)))
        # Antes del primero ya no hay datos: se completan igual, y ``exigir_historia`` lo dice.
        if not medibles or hasta < primero or any(x in medibles for x in periodos):
            lista.append((periodos[0].mas(-hueco), periodos))
        hasta = hasta.mas(-(v.paso or cuantos))
    lista.reverse()
    return lista


def _por_entidad(cortes_validacion: int, ultimo: Periodo) -> list[Corte]:
    prueba = tuple(range(80, _CUBETAS))
    ancho = 80 // max(2, cortes_validacion)
    salida = [
        Corte(
            f"validacion_{i + 1}",
            "validacion",
            cubetas=tuple(range(i * ancho, (i + 1) * ancho)),
            reservadas=prueba,
            hasta=ultimo,
        )
        for i in range(max(2, cortes_validacion))
    ]
    return [*salida, Corte("prueba_1", "prueba", cubetas=prueba, hasta=ultimo)]


def cubeta(df: pd.DataFrame, entidad: list[str]) -> pd.Series:
    """Grupo fijo (0 a 99) de cada caso. No depende del orden ni de la corrida."""
    import pandas as pd

    texto = df[entidad[0]].astype(str)
    for columna in entidad[1:]:
        texto = texto + "|" + df[columna].astype(str)
    codigos, unicos = pd.factorize(texto)
    grupos = [zlib.crc32(str(u).encode("utf-8")) % _CUBETAS for u in unicos]
    return pd.Series([grupos[c] for c in codigos], index=df.index)


def separar(p: Proyecto, df: pd.DataFrame, corte: Corte) -> tuple[pd.Series, pd.Series]:
    """Máscaras (entrenamiento, evaluación) para datos tabulares ya normalizados."""
    import pandas as pd

    fecha = df[p.datos.fecha]
    if corte.origen is None:
        grupo = cubeta(df, p.datos.entidad)
        evalua = grupo.isin(corte.cubetas)
        entrena = ~evalua & ~grupo.isin(corte.reservadas)
        if corte.hasta is not None:
            conocido = fecha <= pd.Timestamp(corte.hasta.inicio)
            entrena, evalua = entrena & conocido, evalua & conocido
        return entrena, evalua
    evalua = fecha.isin([pd.Timestamp(x.inicio) for x in corte.periodos])
    return fecha <= pd.Timestamp(corte.origen.inicio), evalua


def exigir_historia(p: Proyecto, disponibles: list[Periodo], pruebas: list[Corte]) -> None:
    """Revisa que haya historia para el corte más antiguo, y dice cuánta falta."""
    if not pruebas or pruebas[0].origen is None:
        return
    if not disponibles:
        raise ErrorDatos("No hay ningún período con el objetivo conocido.")
    primero, origen = min(disponibles), pruebas[0].origen
    minimo = 2 if not p.es_pronostico else max(4, p.validacion.horizonte + 2)
    tiene = primero.distancia(origen) + 1
    if tiene < minimo:
        raise ErrorDatos(
            f"El corte más antiguo entrena hasta {origen}, pero los datos empiezan en {primero}: "
            f"quedan {max(0, tiene)} períodos y hacen falta al menos {minimo}.",
            "Pide más historia (sas.historia) o baja validacion.cortes.",
        )
