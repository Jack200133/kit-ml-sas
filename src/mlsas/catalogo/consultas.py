"""Las consultas del perfil. Todas devuelven agregados; ninguna devuelve filas de la tabla.

Usan sólo lo que SAS le pasa a una base de datos (``count``, ``sum``, ``max``, ``between``). Con
``nmiss``, ``put`` o ``month`` SAS se traería la tabla entera para contar.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any

from .corte import Rango, condicion, nombre_sas

_ORIGEN = date(1960, 1, 1)  # día 0 de SAS


def ultimo_corte(tabla: str, columna: str, tipo: str, hasta: Rango) -> str:
    """El corte más nuevo que no esté en el futuro: ``31DEC9999`` suele significar «vigente»."""
    antes = condicion(columna, tipo, Rango(date(1990, 1, 1), hasta.hasta, hasta.granularidad))
    return f"select max({nombre_sas(columna)}) as ultimo\n  from {tabla}\n  where {antes}"


def filas_por_corte(tabla: str, columna: str, tipo: str, rangos: Sequence[Rango]) -> str:
    """Una columna por corte. Lee la tabla una vez, no una por corte."""
    sumas = ",\n       ".join(
        f"sum(case when {condicion(columna, tipo, rango)} then 1 else 0 end) as v{i}"
        for i, rango in enumerate(rangos)
    )
    todos = Rango(rangos[0].desde, rangos[-1].hasta, rangos[0].granularidad)
    return f"select {sumas}\n  from {tabla}\n  where {condicion(columna, tipo, todos)}"


def agregados(tabla: str, donde: str, expresiones: Sequence[str]) -> str:
    lista = ",\n       ".join(f"{e} as v{i}" for i, e in enumerate(expresiones))
    return f"select {lista}\n  from {tabla}\n  where {donde}"


def clave_repetida(tabla: str, donde: str, clave: Sequence[str]) -> str:
    """Tres ceros significan que la clave no se repite."""
    columnas = ", ".join(map(nombre_sas, clave))
    return (
        "select count(*) as v0, coalesce(sum(filas), 0) as v1, coalesce(max(filas), 0) as v2\n"
        f"  from (select {columnas}, count(*) as filas\n"
        f"          from {tabla}\n          where {donde}\n"
        f"          group by {columnas}\n          having count(*) > 1) as g"
    )


def clave_incompleta(tabla: str, donde: str, clave: Sequence[str]) -> str:
    vacias = " or ".join(f"{nombre_sas(c)} is null" for c in clave)
    return agregados(tabla, f"({donde}) and ({vacias})", ["count(*)"])


def cobertura(
    izquierda: tuple[str, str],
    derecha: tuple[str, str],
    pares: Sequence[tuple[str, str]],
) -> str:
    """¿El cruce pierde o multiplica filas? Cada lado es ``(tabla, condición)``.

    La llave vacía se descarta del lado derecho: SAS sí cruza un faltante con otro faltante.
    """
    propias = [nombre_sas(a) for a, _ in pares]
    ajenas = [nombre_sas(b) for _, b in pares]
    completas = " and ".join(f"{b} is not null" for b in ajenas)
    unidas = " and ".join(f"i.{a} = d.{b}" for a, b in zip(propias, ajenas, strict=True))
    return (
        "select count(*) as v0, count(d.filas) as v1, coalesce(max(d.filas), 0) as v2,\n"
        "       coalesce(sum(d.filas), 0) as v3\n"
        f"  from (select {', '.join(propias)} from {izquierda[0]} where {izquierda[1]}) as i\n"
        f"  left join (select {', '.join(ajenas)}, count(*) as filas\n"
        f"               from {derecha[0]}\n"
        f"               where ({derecha[1]}) and {completas}\n"
        f"               group by {', '.join(ajenas)}) as d\n"
        f"    on {unidas}"
    )


def valores(tabla: str, donde: str, columna: str) -> str:
    c = nombre_sas(columna)
    return (
        f"select {c} as valor, count(*) as filas\n  from {tabla}\n  where {donde}\n  group by {c}"
    )


def percentiles(tabla: str, donde: str, columnas: Sequence[str], destino: str) -> str:
    """PROC MEANS con ``qmethod=p2``: memoria fija. Sirve para 10, 50 y 90, no para 1 o 99."""
    nombres = [nombre_sas(c) for c in columnas]
    salidas = "\n      ".join(
        f"p{n}=" + " ".join(f"p{n}_{i}" for i in range(len(nombres))) for n in (10, 50, 90)
    )
    return (
        "options errors=0;\n"
        f"proc means data={tabla}(where=({donde})) noprint qmethod=p2;\n"
        f"  var {' '.join(nombres)};\n"
        f"  output out={destino}(drop=_type_ _freq_)\n      {salidas};\nrun;"
    )


def a_fecha(valor: Any, tipo: str) -> date | None:
    """La fecha de un corte, venga como fecha, como número de SAS o como 202611."""
    if valor is None or valor != valor or str(valor).strip() in ("", "."):
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    texto = str(valor).strip()
    if "-" in texto[1:]:
        return date.fromisoformat(texto[:10])
    numero = int(float(texto))
    if tipo == "fecha_sas":
        return _ORIGEN + timedelta(days=numero)
    if tipo == "fecha_hora_sas":
        return _ORIGEN + timedelta(seconds=numero)
    return (
        date(numero // 10000, numero // 100 % 100, numero % 100)
        if numero > 9999999
        else date(numero // 100, numero % 100, 1)
    )
