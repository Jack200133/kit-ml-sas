"""Lo que el kit averigua solo. Vive en ``auto/`` y ninguna persona lo edita.

====================================  ==========================================================
``auto/tablas.csv``                   una línea por tabla: filas, orden, índices, última carga
``auto/librerias.csv``                cuándo se escaneó completa cada librería
``auto/<tabla>.columnas.csv``         una línea por columna: tipo, largo, formato, etiqueta
``auto/<tabla>.periodos.csv``         filas por corte
``auto/<tabla>.perfil.csv``           vacíos, valores y percentiles redondeados por columna
``auto/<tabla>.pruebas.csv``          si la clave se repite y si los cruces duplican filas
====================================  ==========================================================

Son archivos aparte de las fichas a propósito: así un escaneo no puede borrar lo que escribió
una persona. Se unen al leer (ver :mod:`mlsas.catalogo.almacen`).
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Collection
from pathlib import Path
from typing import Any

from ..errores import ErrorDatos
from . import ficha
from .nombres import es_familia, generalizar, nombre_archivo, separar
from .texto import escribir, escribir_csv, leer_csv, leer_texto, plano, una_linea

MAXIMO_FICHAS = 40  # con más tablas nuevas, las fichas en blanco estorban más de lo que ayudan
MAXIMO_ALTAS = 30  # por encima, cambios.md dice cuántas en vez de listarlas

TABLAS = (
    *("tabla", "motor", "miembro", "etiqueta", "filas", "modificada", "orden", "indices"),
    *("miembros", "escaneado", "cambio_estructura", "ausente"),
)
LIBRERIAS = ("libreria", "motor", "tablas", "escaneado")
CAMPOS = {
    "columnas": ("columna", "tipo", "largo", "formato", "etiqueta", "desde"),
    "periodos": ("periodo", "filas"),
    "perfil": ("columna", "corte", "vacios", "distintos", "valores", "p10", "p50", "p90"),
    "pruebas": ("prueba", "detalle", "corte", "resultado", "fecha"),
}
CAMBIOS = "# Cambios del catálogo"
_DEL_ESCANEO = ("escaneado", "cambio_estructura", "ausente")

_FECHA = re.compile(
    r"(?:DATE|[DMY]{2}[DMY]{2}YY|YYMMDD|DDMMYY|MMDDYY|YYMM|MMYY|MONYY|YYQ|YEAR|MONTH|NLDATE"
    r"|[EB]8601DA|IS8601DA|WORDDAT|WEEKDAT|JULIAN|JULDATE|YYMON)[A-Z]?"
)
_FECHA_HORA = re.compile(
    r"(?:DATETIME|DATEAMPM|DTDATE|DTMONYY|DTYEAR|NLDATM|[EB]8601D[TNZ]|IS8601D[TNZ]|MDYAMPM)[A-Z]*"
)


def tipo_logico(tipo: str, formato: str) -> str:
    """``char``, ``num``, ``fecha`` o ``fechahora``. SAS guarda las fechas como números."""
    if plano(tipo).startswith("c") or str(tipo) == "2":
        return "char"
    familia = re.sub(r"\d*\.\d*$", "", (formato or "").upper().strip())
    if _FECHA_HORA.fullmatch(familia):
        return "fechahora"
    return "fecha" if _FECHA.fullmatch(familia) else "num"


# --- lectura --------------------------------------------------------------------------------


def leer_tablas(carpeta: Path) -> dict[str, dict[str, str]]:
    return {fila["tabla"]: fila for fila in leer_csv(carpeta / "auto" / "tablas.csv")}


def leer_librerias(carpeta: Path) -> dict[str, dict[str, str]]:
    return {fila["libreria"]: fila for fila in leer_csv(carpeta / "auto" / "librerias.csv")}


def ruta(carpeta: Path, tabla: str, clase: str) -> Path:
    """``clase`` es una de las llaves de :data:`CAMPOS`."""
    return carpeta / "auto" / f"{nombre_archivo(tabla)}.{clase}.csv"


def leer(carpeta: Path, tabla: str, clase: str) -> list[dict[str, str]]:
    return leer_csv(ruta(carpeta, tabla, clase))


def guardar(carpeta: Path, tabla: str, clase: str, filas: list[dict[str, Any]]) -> bool:
    return escribir_csv(ruta(carpeta, tabla, clase), CAMPOS[clase], filas)


def con_miles(filas: str) -> str:
    """``210345678`` -> ``210,345,678``. Deja pasar ``<11``; ``?`` si SAS no lo sabe."""
    return f"{int(filas):,}" if filas.isdigit() else filas or "?"


def filas_por_corte(periodos: list[dict[str, str]]) -> str:
    """``2026-10: 1,010 · 2026-11: 430``."""
    return " · ".join(f"{x['periodo']}: {con_miles(x['filas'])}" for x in periodos)


def comparar(antes: list[dict[str, Any]], ahora: list[dict[str, Any]]) -> list[str]:
    """Diferencias de estructura entre dos escaneos de una tabla."""
    a = {c["columna"].upper(): c for c in antes}
    b = {c["columna"].upper(): c for c in ahora}
    cambios = [f"+ columna {n} ({c['tipo']} {c['largo']})" for n, c in b.items() if n not in a]
    cambios += [f"- columna {n}" for n in a if n not in b]
    for nombre in a.keys() & b.keys():
        for campo in ("tipo", "largo", "formato"):
            viejo, nuevo = (una_linea(x[nombre].get(campo)) for x in (a, b))
            if viejo != nuevo:
                cambios.append(f"~ columna {nombre}: {campo} {viejo or '-'} -> {nuevo or '-'}")
    return sorted(cambios)


# --- escritura ------------------------------------------------------------------------------


def calza(nombre: str, patron: str) -> bool:
    """¿El nombre cumple ``CLIENTES*``? También se acepta ``%``, como en PROC SQL."""
    return not patron or fnmatch.fnmatchcase(nombre.upper(), patron.upper().replace("%", "*"))


def aplicar(
    carpeta: Path,
    libreria: str,
    tablas: list[dict[str, Any]],
    ahora: str,
    *,
    con_ficha: Collection[str] = (),
    fichas: bool | None = None,
    patron: str = "",
    incompleta: bool = False,
    aunque_falten: bool = False,
) -> dict[str, Any]:
    """Guarda un escaneo ya agrupado por familias y crea las fichas que falten.

    No abre para escribir ninguna ficha que exista: ``open(..., "x")`` falla si el archivo ya
    está. ``con_ficha`` son las tablas documentadas en cualquier carpeta del catálogo, que no
    necesitan una en blanco. ``fichas`` en ``None`` las crea sólo si no son demasiadas.
    """
    todas = leer_tablas(carpeta)
    previas = {
        nombre
        for nombre, fila in todas.items()
        if separar(nombre)[0] == libreria
        and not fila.get("ausente")
        and calza(separar(nombre)[1], patron)
    }
    if not patron and not aunque_falten and len(tablas) < len(previas) / 2:
        raise ErrorDatos(
            f"El escaneo de {libreria} trae {len(tablas)} tablas y antes había {len(previas)}: "
            "no se guardó nada.",
            "Suele ser una sesión sin permiso o una librería mal asignada. Si de verdad se "
            "borraron, repite con --aunque-falten.",
        )

    sin_ficha = [t["tabla"] for t in tablas if t["tabla"] not in con_ficha]
    if fichas is None:
        fichas = len(sin_ficha) <= MAXIMO_FICHAS
    altas: list[str] = []
    creadas: list[str] = []
    cambios: dict[str, list[str]] = {}
    for escaneada in sorted(tablas, key=lambda t: t["tabla"]):
        nombre = escaneada["tabla"]
        columnas = [
            {**c, "tipo": tipo_logico(c["tipo"], c.get("formato", ""))}
            for c in escaneada["columnas"]
        ]
        tabla = {**escaneada, "columnas": columnas}
        if nombre not in todas:
            altas.append(nombre)
        distinto = _registrar(carpeta, todas, tabla, ahora)
        if distinto:
            cambios[nombre] = distinto
        if fichas and nombre not in con_ficha and _crear_ficha(carpeta, tabla, ahora):
            creadas.append(nombre)

    absorbidas, ausentes = _retirar(carpeta, todas, previas, tablas, ahora, incompleta)
    escribir_csv(
        carpeta / "auto" / "tablas.csv", TABLAS, (todas[nombre] for nombre in sorted(todas))
    )
    if not patron and not incompleta:
        librerias = leer_librerias(carpeta)
        librerias[libreria] = {
            "libreria": libreria,
            "motor": next((t["motor"] for t in tablas if t.get("motor")), ""),
            "tablas": str(len(tablas)),
            "escaneado": ahora,
        }
        escribir_csv(
            carpeta / "auto" / "librerias.csv",
            LIBRERIAS,
            (librerias[nombre] for nombre in sorted(librerias)),
        )
    resultado = {
        "libreria": libreria,
        "tablas": len(tablas),
        "altas": altas,
        "cambios": cambios,
        "ausentes": ausentes,
        "absorbidas": absorbidas,
        "fichas_creadas": creadas,
        "sin_ficha": 0 if fichas else len(sin_ficha),
    }
    _anotar_cambios(carpeta, resultado, ahora)
    return resultado


def _registrar(
    carpeta: Path, todas: dict[str, dict[str, str]], tabla: dict[str, Any], ahora: str
) -> list[str]:
    """Guarda lo que SAS dice de una tabla. Devuelve los cambios de estructura."""
    nombre, columnas = tabla["tabla"], tabla["columnas"]
    anterior = todas.get(nombre, {})
    antes = leer(carpeta, nombre, "columnas") if anterior else []
    # Sin columnas de un lado no hay cambio que contar: SAS no pudo abrir la tabla.
    distinto = comparar(antes, columnas) if antes and columnas else []
    fila = {campo: una_linea(tabla.get(campo)) for campo in TABLAS}
    igual = bool(anterior) and not anterior.get("ausente") and not distinto
    igual = igual and all(fila[c] == anterior.get(c, "") for c in TABLAS if c not in _DEL_ESCANEO)
    fila["escaneado"] = anterior["escaneado"] if igual else ahora
    fila["cambio_estructura"] = ahora if distinto else anterior.get("cambio_estructura", "")
    todas[nombre] = fila
    if columnas:
        guardar(carpeta, nombre, "columnas", columnas)
    if tabla.get("periodos"):
        guardar(carpeta, nombre, "periodos", tabla["periodos"])
    return distinto


def _crear_ficha(carpeta: Path, tabla: dict[str, Any], ahora: str) -> bool:
    destino = ficha.ruta(carpeta, tabla["tabla"])
    destino.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(destino, "x", encoding="utf-8", newline="\n") as archivo:
            archivo.write(ficha.en_blanco(tabla, ahora))
    except FileExistsError:
        return False
    return True


def _retirar(
    carpeta: Path,
    todas: dict[str, dict[str, str]],
    previas: set[str],
    tablas: list[dict[str, Any]],
    ahora: str,
    incompleta: bool,
) -> tuple[dict[str, str], list[str]]:
    """Tablas que no llegaron. No se borran: se marcan, salvo que ahora sean de una familia."""
    vistas = {t["tabla"] for t in tablas}
    familias = {generalizar(nombre): nombre for nombre in vistas if es_familia(nombre)}
    absorbidas: dict[str, str] = {}
    ausentes: list[str] = []
    for nombre in sorted(previas - vistas):
        familia = familias.get(generalizar(nombre))
        if familia:
            absorbidas[nombre] = familia
            del todas[nombre]
            for clase in CAMPOS:
                ruta(carpeta, nombre, clase).unlink(missing_ok=True)
        elif not incompleta:  # si el escaneo falló a medias, «no llegó» no es «no existe»
            ausentes.append(nombre)
            todas[nombre]["ausente"] = ahora[:10]
    return absorbidas, ausentes


def _anotar_cambios(carpeta: Path, resultado: dict[str, Any], ahora: str) -> None:
    """Agrega el escaneo de hoy al principio de ``cambios.md``."""
    altas = resultado["altas"]
    lineas = [f"* **Alta**: {nombre}" for nombre in altas]
    if len(altas) > MAXIMO_ALTAS:
        lineas = [f"* **Alta**: {len(altas)} tablas de {resultado['libreria']}"]
    lineas += [f"* **Cambio**: {t}: " + "; ".join(c) for t, c in resultado["cambios"].items()]
    lineas += [
        f"* **Familia**: {t} ahora es parte de {f}" for t, f in resultado["absorbidas"].items()
    ]
    lineas += [f"* **Ausente**: {t}: el escaneo no la encontró" for t in resultado["ausentes"]]
    if not lineas:
        return
    destino = carpeta / "cambios.md"
    texto = leer_texto(destino) if destino.is_file() else f"{CAMBIOS}\n"
    titulo, _, resto = texto.partition("\n")
    dia, resto = f"## {ahora[:10]}\n", resto.lstrip("\n")
    anteriores = resto[len(dia) :] if resto.startswith(dia) else f"\n{resto}" if resto else ""
    escribir(destino, f"{titulo}\n\n{dia}" + "\n".join(lineas) + f"\n{anteriores}")
