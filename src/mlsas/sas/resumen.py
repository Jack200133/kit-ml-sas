"""Resumen de una columna de SAS que se le puede mostrar a cualquiera: agregados, nunca filas.

Los valores de un texto sólo salen si es una categoría, no un identificador. Los grupos de menos
de 11 casos se ocultan, y si lo oculto todavía se puede calcular restando se oculta también el
siguiente. No hay mínimos ni máximos, porque son el valor de una sola persona; los montos van con
dos cifras. De una fecha se dice el mes.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from ..catalogo.agregados import UMBRAL, conteo, porcentaje, redondear
from ..catalogo.consultas import a_fecha
from ..catalogo.corte import nombre_sas
from ..errores import ErrorSAS
from .directa import clase_de
from .sesion import Sesion, nombre_valido

if TYPE_CHECKING:
    import pandas as pd

MAXIMO_VALORES = 12
MAXIMO_DISTINTOS = 50  # con más, la columna no es una categoría
_DESTINO = "_MLSAS_RESUMEN"
_TIPO_FECHA = {"fecha": "fecha_sas", "fechahora": "fecha_hora_sas"}


def resumir(
    sesion: Sesion, libreria: str, tabla: str, columna: str, por: str | None = None
) -> dict[str, Any]:
    """Agregados de ``columna``, en total o para cada valor de ``por``. Todo listo para leer.

    A SAS sólo llegan nombres que SAS dio: el texto recibido se usa para buscarlos.
    """
    libreria, tabla = nombre_valido(libreria), nombre_valido(tabla)
    completa = f"{libreria}.{tabla}"
    hay = {c["nombre"].strip().upper(): c for c in sesion.columnas(libreria, tabla)}
    nombre, clase = _elegir(hay, columna, completa)
    salida = {"tabla": completa, "columna": nombre, "clase": clase}
    if por:
        grupo, clase_grupo = _elegir(hay, por, completa)
        if grupo == nombre:
            raise ErrorSAS(f"'por' debe ser una columna distinta de {nombre}.")
        if clase_grupo not in ("texto", "numero", "fecha"):
            raise ErrorSAS(f"{grupo} guarda horas y no sirve para agrupar.", "Elige otra columna.")
        return salida | _por_grupo(sesion, libreria, tabla, nombre, clase, grupo, clase_grupo)

    ((_, *fila),) = _agregados(sesion, completa, nombre, clase)
    percentiles = _percentiles(sesion, libreria, tabla, nombre) if clase == "numero" else {}
    salida |= _medidas(fila, clase, percentiles.get(""))
    if clase == "texto" and int(fila[2]) > MAXIMO_DISTINTOS:
        # En una tabla mensual, un cliente aparece más de 11 veces: contar filas no lo protege.
        salida["nota"] = (
            f"Tiene más de {MAXIMO_DISTINTOS} valores distintos: no se muestran, porque puede ser "
            "un identificador."
        )
    elif clase == "texto":
        salida |= _frecuentes(sesion, completa, nombre, int(fila[0]))
    return salida


def _elegir(hay: dict[str, dict[str, Any]], pedida: str, tabla: str) -> tuple[str, str]:
    columna = hay.get((pedida or "").strip().upper())
    if columna is None:
        raise ErrorSAS(f"{tabla} no tiene esa columna.", "Mira cuáles tiene con sas_columnas.")
    return columna["nombre"].strip(), clase_de(columna["tipo"], columna["formato"])


def _consultar(sesion: Sesion, select: str, maximo: int) -> list[tuple[Any, ...]]:
    sesion.ejecutar(
        f"proc sql noprint outobs={maximo};\ncreate table work.{_DESTINO} as\n{select};\nquit;",
        "el resumen",
    )
    return list(sesion.leer("WORK", _DESTINO).itertuples(index=False, name=None))


def _agregados(
    sesion: Sesion, tabla: str, columna: str, clase: str, por: str = ""
) -> list[tuple[Any, ...]]:
    """``(grupo, filas, llenas, distintos, ...)``; al final la media, o la primera y la última."""
    c, g = nombre_sas(columna), nombre_sas(por) if por else "''"
    partes = [g, "count(*)", f"count({c})", f"count(distinct {c})"]
    if clase == "numero":
        partes.append(f"avg({c})")
    elif clase in _TIPO_FECHA:
        partes += [f"min({c})", f"max({c})"]
    # Alias raros: si la tabla tuviera una columna «filas», GROUP BY no sabría cuál es cuál.
    lista = ", ".join(f"{parte} as _R{i}" for i, parte in enumerate(partes))
    agrupar = f"\ngroup by {g}" if por else ""
    return _consultar(sesion, f"select {lista}\nfrom {tabla}{agrupar}", MAXIMO_DISTINTOS + 1)


def _medidas(
    fila: Sequence[Any], clase: str, percentiles: Sequence[float] | None
) -> dict[str, str]:
    filas, llenas, distintos = map(int, fila[:3])
    salida = {"filas": conteo(filas), "vacios": porcentaje(filas - llenas, filas)}
    if llenas < UMBRAL:
        return salida
    salida["distintos"] = f"{distintos:,}" if distintos < 1000 else redondear(distintos)
    if clase == "numero":
        salida["media"] = redondear(fila[3])
        if percentiles and llenas >= 2 * UMBRAL:
            p10, p50, p90 = map(redondear, percentiles)
            salida["p50"] = p50
            if llenas >= 10 * UMBRAL:  # para que queden al menos 11 casos a cada lado
                salida |= {"p10": p10, "p90": p90}
    elif clase in _TIPO_FECHA:
        primera, ultima = (a_fecha(valor, _TIPO_FECHA[clase]) for valor in fila[3:5])
        if primera and ultima:
            salida |= {"desde": f"{primera:%Y-%m}", "hasta": f"{ultima:%Y-%m}"}
    return salida


def _mostrables(casos: Sequence[int], total: int) -> tuple[list[int], int]:
    """Qué grupos se pueden mostrar, del más grande al más chico, y cuántas filas se ocultan."""
    visibles = sorted((i for i, n in enumerate(casos) if n >= UMBRAL), key=lambda i: -casos[i])
    ocultas = total - sum(casos[i] for i in visibles)
    while visibles and 0 < ocultas < UMBRAL:
        ocultas += casos[visibles.pop()]
    return visibles, ocultas


def _frecuentes(sesion: Sesion, tabla: str, columna: str, total: int) -> dict[str, Any]:
    c = nombre_sas(columna)
    filas = _consultar(
        sesion,
        f"select {c} as _R0, count(*) as _R1\nfrom {tabla}\nwhere {c} is not null\n"
        f"group by {c}\norder by _R1 desc, _R0",
        MAXIMO_VALORES,
    )
    visibles, ocultas = _mostrables([int(n) for _, n in filas], total)
    return {
        "valores": [
            {"valor": str(filas[i][0]).strip(), "casos": conteo(int(filas[i][1]))} for i in visibles
        ],
        "resto": conteo(ocultas),  # incluye los vacíos
    }


def _por_grupo(
    sesion: Sesion, libreria: str, tabla: str, columna: str, clase: str, por: str, clase_por: str
) -> dict[str, Any]:
    filas = _agregados(sesion, f"{libreria}.{tabla}", columna, clase, por)
    if len(filas) > MAXIMO_DISTINTOS:
        raise ErrorSAS(
            f"{por} tiene más de {MAXIMO_DISTINTOS} valores distintos.",
            "Agrupa por una columna con menos valores.",
        )
    percentiles = {}
    if clase == "numero":
        percentiles = _percentiles(sesion, libreria, tabla, columna, por, clase_por)
    casos = [int(fila[1]) for fila in filas]
    visibles, ocultas = _mostrables(casos, sum(casos))
    grupos = []
    for i in sorted(visibles):  # en el orden de la columna: así se ve una tendencia
        valor = _valor(filas[i][0], clase_por)
        medidas = _medidas(filas[i][1:], clase, percentiles.get(valor))
        grupos.append({"valor": valor or "(vacío)"} | medidas)
    return {
        "por": por,
        "filas": conteo(sum(casos)),
        "grupos": grupos,
        "grupos_ocultos": len(filas) - len(visibles),
        "resto": conteo(ocultas),
    }


def _valor(valor: Any, clase: str) -> str:
    """El valor de un grupo como texto, igual venga de SQL o de PROC MEANS (que pierde la fecha)."""
    if valor is None or valor != valor:
        return ""
    if clase == "fecha":
        return str(a_fecha(valor, "fecha_sas") or "")
    if clase == "numero":
        return str(int(valor)) if float(valor).is_integer() else str(float(valor))
    return str(valor).strip()


def _percentiles(
    sesion: Sesion, libreria: str, tabla: str, columna: str, por: str = "", clase_por: str = ""
) -> dict[str, tuple[float, ...]]:
    """``{grupo: (p10, p50, p90)}``; sin ``por``, el único grupo es el texto vacío."""
    if sesion.metodo == "simulado":  # no tiene PROC MEANS
        df = sesion.leer(libreria, tabla, [columna, por] if por else [columna])
        return _cuantiles(df, clase_por)
    c, g = nombre_sas(columna), nombre_sas(por) if por else ""
    # Sin formatos: CLASS agruparía por el valor con formato, y el SELECT agrupa por el valor.
    sesion.ejecutar(
        f"options errors=0;\nproc means data={libreria}.{tabla} noprint nway missing qmethod=p2;\n"
        + (f"  class {g};\n" if por else "")
        + f"  format _all_;\n  var {c};\n"
        f"  output out=work.{_DESTINO}(drop=_type_ _freq_) p10=_R1 p50=_R2 p90=_R3;\nrun;",
        "los percentiles",
    )
    filas = sesion.leer("WORK", _DESTINO).itertuples(index=False, name=None)
    return {_valor(fila[0], clase_por) if por else "": fila[-3:] for fila in filas}


def _cuantiles(df: pd.DataFrame, clase_por: str) -> dict[str, tuple[float, ...]]:
    cortes = [0.1, 0.5, 0.9]
    if len(df.columns) == 1:
        return {"": tuple(df.iloc[:, 0].quantile(cortes))}
    return {
        _valor(valor, clase_por): tuple(grupo.quantile(cortes))
        for valor, grupo in df.iloc[:, 0].groupby(df.iloc[:, 1], dropna=False)
    }
