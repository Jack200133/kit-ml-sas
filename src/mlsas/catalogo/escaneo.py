"""Pregunta a SAS qué tablas y columnas tiene una librería. No abre ninguna fila.

En SAS se consultan las tablas ``dictionary.*`` con PROC SQL. Tres cuidados, porque una consulta
mal escrita ahí puede tardar una hora:

* Se filtra ``libname`` con un texto fijo en mayúsculas. Con ``upcase(libname)``, o sin filtro,
  SAS abre todas las tablas de todas las librerías asignadas.
* Cada tabla del diccionario se copia una sola vez a WORK y se lee de ahí.
* Una vista rota da ``ERROR`` pero no impide leer lo demás: lo que falte queda como «no se pudo
  leer», nunca como «ya no existe».
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ..config import Proyecto
from ..errores import ErrorConexion, ErrorConfiguracion, ErrorSAS, SASNoDisponible
from ..sas.sesion import Sesion, abrir
from . import automatico, carpetas, codigos
from .almacen import Catalogo
from .nombres import agrupar, es_familia, nombre_archivo, separar
from .texto import contar, una_linea

if TYPE_CHECKING:
    import pandas as pd

_LIBRERIA = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,7}")
_MUESTRA = 12  # nombres que se listan en pantalla
Avisar = Callable[[str], None]


def escanear(
    p: Proyecto | None,
    libreria: str,
    patron: str = "",
    *,
    sesion: Sesion | None = None,
    con_codigos: bool = False,
    fichas: bool | None = None,
    aunque_falten: bool = False,
    ahora: str = "",
    avisar: Avisar = lambda _: None,
) -> dict[str, Any]:
    """Actualiza ``auto/`` con lo que SAS dice hoy y crea las fichas en blanco que falten."""
    libreria, _, tabla = libreria.strip().upper().partition(".")
    patron = patron.strip().upper() or tabla
    if not _LIBRERIA.fullmatch(libreria):
        raise ErrorConfiguracion(
            f"'{libreria}' no es el nombre de una librería de SAS.",
            "Escribe sólo la librería, por ejemplo: mlsas catalogo escanear VENTAS",
        )
    carpeta = carpetas.de_escritura(p)
    ahora = ahora or datetime.now().astimezone().isoformat(timespec="seconds")
    with contextlib.nullcontext(sesion) if sesion else abrir(p) as abierta:
        exigir_libreria(abierta, libreria)
        avisar(f"Leyendo qué tablas hay en {libreria}...")
        lector = _simulada if abierta.metodo == "simulado" else _de_sas
        sueltas, avisos = lector(abierta, libreria, patron)
        tablas = [t for t in agrupar(sueltas) if _pedida(t, patron)]
        if patron and not tablas:
            raise ErrorConfiguracion(
                f"Ninguna tabla de {libreria} se llama como {patron}.",
                "Usa * para completar el nombre: --tabla 'CLIENTES*'",
            )
        listas = _codigos(abierta, tablas, con_codigos, avisos, avisar)

    catalogo = Catalogo.abrir(p)
    documentadas = {
        t["tabla"]
        for t in tablas
        if nombre_archivo(t["tabla"]) in catalogo.archivos or catalogo.ficha_de(t["tabla"])
    }
    resultado = automatico.aplicar(
        carpeta,
        libreria,
        tablas,
        ahora,
        con_ficha=documentadas,
        fichas=fichas,
        patron=patron,
        incompleta=bool(avisos),
        aunque_falten=aunque_falten,
    )
    for formato, filas in listas["traidas"].items():
        codigos.guardar(carpeta, formato, filas)
    return {
        **resultado,
        "patron": patron,
        "carpeta": carpeta.as_posix(),
        "familias": [t["tabla"] for t in tablas if es_familia(t["tabla"])],
        "codigos": sorted(listas["traidas"]),
        "codigos_disponibles": listas["disponibles"],
        "avisos": avisos,
    }


def como_texto(d: dict[str, Any]) -> str:
    hechos = [f"{contar(d['tablas'], 'tabla')} de {d['libreria']}. Quedó en {d['carpeta']}/auto"]
    for titulo, nombres in (
        ("Nuevas", d["altas"]),
        ("Agrupadas por fecha", d["familias"]),
        ("Ya no están en SAS", d["ausentes"]),
        ("Fichas en blanco", d["fichas_creadas"]),
        ("Listas de códigos", d["codigos"]),
    ):
        if nombres:
            resto = f" y {len(nombres) - _MUESTRA} más" if len(nombres) > _MUESTRA else ""
            hechos.append(f"{titulo} ({len(nombres)}): {', '.join(nombres[:_MUESTRA])}{resto}")
    cambios = list(d["cambios"].items())
    hechos += [f"Cambió {t}: {'; '.join(c)}" for t, c in cambios[:_MUESTRA]]
    if len(cambios) > _MUESTRA:
        hechos.append(f"Y cambiaron {len(cambios) - _MUESTRA} tablas más: están en cambios.md")
    if d["sin_ficha"]:
        hechos.append(
            f"No creé {contar(d['sin_ficha'], 'ficha')} en blanco: son demasiadas. Pide las de tu "
            "caso con --tabla NOMBRE, o todas con --fichas."
        )
    if d["codigos_disponibles"]:
        hechos.append(
            f"Columnas con códigos ({', '.join(d['codigos_disponibles'][:_MUESTRA])}): trae su "
            "significado con --codigos. Revisa después que no haya nombres de personas."
        )
    hechos += [f"OJO: {aviso}" for aviso in d["avisos"]]
    ejemplo = (d["fichas_creadas"] or d["altas"] or [f"{d['libreria']}.TABLA"])[0]
    hechos.append(f"Sigue con: mlsas catalogo ver {ejemplo}")
    return "\n".join(hechos)


def exigir_libreria(sesion: Sesion, libreria: str) -> None:
    """Falla con una explicación si la librería no está asignada en la sesión."""
    asignadas = sorted(nombre.upper() for nombre in sesion.librerias())
    if libreria not in asignadas:
        if sesion.metodo == "simulado":
            raise ErrorSAS(f"La librería {libreria} no está en la práctica.", sesion.que_hay())
        raise ErrorSAS(
            f"La librería {libreria} no está asignada en esta sesión de SAS.",
            f"Hay: {', '.join(asignadas) or 'ninguna'}. En Enterprise Guide a veces la asigna el "
            "proyecto o el programa de inicio: pide a quien administra SAS que quede asignada "
            "para tu usuario, o agrégala a la configuración de la conexión.",
        )


def _pedida(tabla: dict[str, Any], patron: str) -> bool:
    nombres = [tabla["tabla"], *tabla.get("nombres", ())]
    return any(automatico.calza(separar(nombre)[1], patron) for nombre in nombres)


def _codigos(
    sesion: Sesion, tablas: list[dict[str, Any]], traer: bool, avisos: list[str], avisar: Avisar
) -> dict[str, Any]:
    usados = codigos.usados(tablas)
    if not traer or not usados or sesion.metodo == "simulado":
        return {"traidas": {}, "disponibles": usados}
    avisar(f"Buscando {len(usados)} listas de códigos...")
    try:
        traidas = codigos.traer(sesion, sorted({separar(t["tabla"])[0] for t in tablas}), usados)
    except (ErrorConexion, SASNoDisponible):
        raise
    except ErrorSAS as error:
        avisos.append(f"No se pudieron leer las listas de códigos: {_primera(error)}")
        traidas = {}
    return {"traidas": traidas, "disponibles": [f for f in usados if f not in traidas]}


# --- sesión simulada ------------------------------------------------------------------------


def _simulada(sesion: Sesion, libreria: str, patron: str) -> tuple[list[dict[str, Any]], list[str]]:
    prefijo = _prefijo(patron)
    tablas = []
    for tabla in sesion.tablas(libreria):
        nombre = str(tabla["nombre"])
        if not nombre.upper().startswith(prefijo):
            continue
        tablas.append(
            {
                "tabla": f"{libreria}.{nombre.upper()}",
                "motor": "SIMULADO",
                "miembro": texto(tabla.get("tipo")),
                "etiqueta": texto(tabla.get("etiqueta")),
                "filas": conteo(tabla.get("filas")),
                "modificada": texto(tabla.get("modificada")),
                "columnas": [
                    {
                        "columna": str(c["nombre"]).upper(),
                        "tipo": texto(c.get("tipo")),
                        "largo": texto(c.get("largo")),
                        "formato": texto(c.get("formato")),
                        "etiqueta": texto(c.get("etiqueta")),
                    }
                    for c in sesion.columnas(libreria, nombre)
                ],
            }
        )
    return tablas, []


def _prefijo(patron: str) -> str:
    """Comienzo fijo del patrón, sin los dígitos del final: así la familia llega completa."""
    return re.sub(r"\d+$", "", re.split(r"[*?%\[{]", patron)[0])


# --- SAS ------------------------------------------------------------------------------------

_DICCIONARIO = {
    "_MLSAS_LIB": "select engine from dictionary.libnames where libname = '{lib}'",
    "_MLSAS_TAB": (
        "select memname, memtype, memlabel, modate, nobs, nlobs\n"
        "    from dictionary.tables where libname = '{lib}'{filtro}"
    ),
    "_MLSAS_COL": (
        "select memname, name, type, length, varnum, label, format, sortedby\n"
        "    from dictionary.columns where libname = '{lib}'{filtro}"
    ),
    "_MLSAS_IDX": "select * from dictionary.indexes where libname = '{lib}'{filtro}",
}


def programas(libreria: str, patron: str = "") -> dict[str, str]:
    """Los programas de SAS del escaneo, por la tabla de WORK que crea cada uno."""
    prefijo = re.sub(r"[^A-Z0-9_]", "", _prefijo(patron))
    filtro = ""
    if prefijo:  # la base de datos detrás de la librería puede guardar nombres en minúsculas
        filtro = f"\n      and (memname like '{prefijo}%' or memname like '{prefijo.lower()}%')"
    return {
        destino: (
            "options errors=0;\n"
            f"proc sql noprint;\n  create table work.{destino} as\n"
            f"    {select.format(lib=libreria, filtro=filtro)};\nquit;"
        )
        for destino, select in _DICCIONARIO.items()
    }


def _de_sas(sesion: Sesion, libreria: str, patron: str) -> tuple[list[dict[str, Any]], list[str]]:
    avisos: list[str] = []
    traidas: dict[str, pd.DataFrame | None] = {}
    for destino, programa in programas(libreria, patron).items():
        traidas[destino], problema = _traer(sesion, destino, programa)
        if not problema:
            continue
        if destino in ("_MLSAS_TAB", "_MLSAS_COL"):  # el motor y los índices son un extra
            avisos.append(f"SAS no pudo leer todo {libreria}: {problema}")
    sesion.enviar(f"proc sql noprint; drop table work.{', work.'.join(traidas)}; quit;")
    return _armar(libreria, traidas), avisos


def _traer(sesion: Sesion, destino: str, programa: str) -> tuple[pd.DataFrame | None, str]:
    """Trae la tabla aunque SAS haya reportado errores, si alcanzó a crearla."""
    problema = ""
    try:
        sesion.ejecutar(programa, "el escaneo del catálogo")
    except (ErrorConexion, SASNoDisponible):
        raise
    except ErrorSAS as error:
        problema = _primera(error)
        fallo = error
    try:
        df = sesion.leer("WORK", destino)
    except Exception:
        if not problema:
            raise
        if destino == "_MLSAS_TAB":  # sin la lista de tablas no hay nada que guardar
            raise fallo from None
        return None, problema
    return df.rename(columns=str.lower), problema


def _primera(error: ErrorSAS) -> str:
    """El primer ERROR de la bitácora: el renglón anterior sólo dice qué paso falló."""
    lineas = [linea.strip() for linea in error.mensaje.splitlines()]
    return lineas[1] if len(lineas) > 1 else lineas[0]


def _armar(libreria: str, traidas: dict[str, pd.DataFrame | None]) -> list[dict[str, Any]]:
    motor = next((texto(f.get("engine")) for f in _filas(traidas["_MLSAS_LIB"])), "")
    columnas: dict[str, list[dict[str, Any]]] = {}
    for fila in _filas(traidas["_MLSAS_COL"]):
        columnas.setdefault(texto(fila["memname"]), []).append(fila)
    indices: dict[str, list[dict[str, Any]]] = {}
    for fila in _filas(traidas["_MLSAS_IDX"]):
        indices.setdefault(texto(fila["memname"]), []).append(fila)

    tablas = []
    for fila in _filas(traidas["_MLSAS_TAB"]):
        nombre = texto(fila["memname"])
        propias = sorted(columnas.get(nombre, ()), key=lambda c: entero(c.get("varnum")) or 0)
        filas = conteo(fila.get("nlobs"))
        tablas.append(
            {
                "tabla": f"{libreria}.{nombre.upper()}",
                "motor": motor,
                "miembro": texto(fila.get("memtype")),
                "etiqueta": texto(fila.get("memlabel")),
                "filas": conteo(fila.get("nobs")) if filas is None else filas,
                "modificada": texto(fila.get("modate")),
                "orden": _orden(propias),
                "indices": _indices(indices.get(nombre, [])),
                "columnas": [
                    {
                        "columna": texto(c["name"]).upper(),
                        "tipo": texto(c.get("type")),
                        "largo": texto(c.get("length")),
                        "formato": texto(c.get("format")),
                        "etiqueta": texto(c.get("label")),
                    }
                    for c in propias
                ],
            }
        )
    return tablas


def _filas(df: pd.DataFrame | None) -> Iterator[dict[str, Any]]:
    return iter(() if df is None else df.to_dict("records"))


def _orden(columnas: list[dict[str, Any]]) -> str:
    """``sortedby`` trae la posición en el orden de la tabla; negativa si va de mayor a menor."""
    ordenadas = [(entero(c.get("sortedby")) or 0, texto(c["name"]).upper()) for c in columnas]
    ordenadas = sorted((par for par in ordenadas if par[0]), key=lambda par: abs(par[0]))
    return " ".join(f"{nombre}(desc)" if n < 0 else nombre for n, nombre in ordenadas)


def _indices(filas: list[dict[str, Any]]) -> str:
    grupos: dict[str, list[dict[str, Any]]] = {}
    for fila in sorted(filas, key=lambda f: entero(f.get("indxpos")) or 0):
        grupos.setdefault(texto(fila.get("indxname")).upper(), []).append(fila)
    partes = []
    for nombre, grupo in sorted(grupos.items()):
        columnas = " ".join(texto(f["name"]).upper() for f in grupo)
        unico = any(texto(f.get("unique")).lower().startswith("y") for f in grupo)
        partes.append(f"{nombre}({columnas})" + (" único" if unico else ""))
    return "; ".join(partes)


# --- valores que llegan de SAS --------------------------------------------------------------


def falta(valor: Any) -> bool:
    import pandas as pd

    return valor is None or bool(pd.isna(valor))


def texto(valor: Any) -> str:
    """Un valor de SAS como texto; vacío si es faltante."""
    if falta(valor):
        return ""
    if hasattr(valor, "isoformat"):
        return str(valor.isoformat())[:19]
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return una_linea(valor)


def entero(valor: Any) -> int | None:
    return None if texto(valor) in ("", ".") else int(float(valor))


def conteo(valor: Any) -> int | None:
    """``None`` si SAS no lo sabe: en vistas y bases de datos llega faltante o negativo."""
    numero = entero(valor)
    return None if numero is None or numero < 0 else numero
