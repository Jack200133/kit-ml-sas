"""Listas de códigos: qué significa cada valor de una columna.

En SAS suelen ser formatos propios (``$SEGMEN.``: A es premium, B es masivo) guardados con PROC
FORMAT. Se traen sólo si alguien lo pide, porque un formato también puede convertir un código en
el nombre de una persona (``$VENDED.``): revisa la carpeta ``codigos/`` después de traerlas.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..errores import ErrorConfiguracion
from .sensibles import clasificar
from .texto import escribir_csv, leer_csv, normal

if TYPE_CHECKING:
    from ..sas.sesion import Sesion
    from .almacen import Catalogo

CAMPOS = ("desde", "hasta", "significado")
CORTA = 8  # hasta aquí la lista cabe en la línea de la columna
MAXIMO = 300  # una lista más larga suele ser un catálogo de clientes o de productos
_PROPIO = re.compile(r"\$?[A-Z_][A-Z0-9_]*[A-Z_]|\$?[A-Z_]")


def nombre_formato(formato: str) -> str:
    """Sin ancho ni decimales: ``$SEGMEN1.`` -> ``$SEGMEN``. Un formato no termina en dígito."""
    return re.sub(r"\d*\.?\d*$", "", formato.strip().upper())


def nombre_archivo(formato: str) -> str:
    """``$SEGMEN`` -> ``segmen``; el numérico del mismo nombre, ``segmen.num``."""
    limpio = nombre_formato(formato)
    return normal(limpio) if limpio.startswith("$") else f"{normal(limpio)}.num"


def ruta(carpeta: Path, formato: str) -> Path:
    return carpeta / "codigos" / f"{nombre_archivo(formato)}.csv"


def guardar(carpeta: Path, formato: str, filas: list[dict[str, str]]) -> bool:
    return escribir_csv(ruta(carpeta, formato), CAMPOS, filas)


# --- lectura --------------------------------------------------------------------------------


def de_formato(catalogo: Catalogo, formato: str) -> list[dict[str, str]]:
    """La lista del formato de una columna; vacía si no se ha traído."""
    archivo = catalogo.listas.get(nombre_archivo(formato)) if formato else None
    return leer_csv(archivo) if archivo else []


def resumen(catalogo: Catalogo, formato: str) -> str:
    """Los códigos, si son pocos; si no, el comando que los muestra."""
    lista = de_formato(catalogo, formato)
    if len(lista) <= CORTA:
        return ", ".join(map(linea, lista))
    return f"{len(lista)}, míralos con: mlsas catalogo codigos {nombre_archivo(formato)}"


def ver(catalogo: Catalogo, nombre: str) -> dict[str, Any]:
    """Una lista por su nombre (``segmen``, ``$SEGMEN.``) o lo que se sabe de una columna."""
    listas = catalogo.listas
    buscado = nombre.strip().lower().removesuffix(".csv")
    formas = (buscado, nombre_archivo(nombre), f"{normal(nombre_formato(nombre))}.num")
    encontrado = next((f for f in (*formas, normal(nombre)) if f in listas), "")
    if not encontrado and (columnas := _de_columna(catalogo, nombre)):
        return {"nombre": nombre.strip().upper(), "columnas": columnas}
    if not encontrado:
        hay = f"Hay: {', '.join(listas)}." if listas else "Todavía no hay ninguna."
        raise ErrorConfiguracion(
            f"No hay una lista de códigos ni una columna documentada que se llame {nombre}.",
            f"{hay} Las de SAS se traen con: mlsas catalogo escanear LIBRERIA --codigos",
        )
    archivo = listas[encontrado]
    return {
        "nombre": encontrado,
        "archivo": catalogo.mostrar(archivo),
        "codigos": leer_csv(archivo),
    }


def _de_columna(catalogo: Catalogo, nombre: str) -> list[dict[str, Any]]:
    """La columna de ese nombre en cada tabla que la explica: ``ESTADO`` no es igual en todas."""
    buscada = nombre.strip().upper()
    salida = []
    for tabla in catalogo.tablas:
        for columna in catalogo.columnas(tabla):
            if columna.nombre == buscada and (columna.documentada or columna.codigos):
                lista = de_formato(catalogo, columna.formato)
                salida.append({"tabla": tabla, "columna": columna.linea(), "codigos": lista})
    return salida


def como_texto(lista: dict[str, Any]) -> str:
    if "columnas" in lista:
        return "\n".join(f"{x['tabla']}: {x['columna']}" for x in lista["columnas"])
    lineas = [f"{lista['nombre']} ({len(lista['codigos'])} códigos) · {lista['archivo']}"]
    return "\n".join(lineas + [f"  {linea(codigo)}" for codigo in lista["codigos"]])


def linea(codigo: dict[str, str]) -> str:
    """``A = premium`` o ``0 a 99 = bajo``."""
    desde, hasta = codigo.get("desde", ""), codigo.get("hasta", "")
    rango = desde if hasta in ("", desde) else f"{desde} a {hasta}"
    return f"{rango or '(vacío)'} = {codigo.get('significado', '')}"


# --- SAS ------------------------------------------------------------------------------------


def usados(tablas: list[dict[str, Any]]) -> list[str]:
    """Formatos con pinta de propios que usan las columnas que no son personales."""
    formatos = {
        nombre_formato(c.get("formato", ""))
        for tabla in tablas
        for c in tabla["columnas"]
        if not clasificar(c["columna"], c.get("etiqueta", ""))
    }
    return sorted(f for f in formatos if _PROPIO.fullmatch(f) and not _DE_SAS.fullmatch(f))


_DE_SAS = re.compile(
    r"\$?(?:CHAR|ASCII|EBCDIC|HEX|UPCASE|QUOTE|VARYING|REVERS|MSGCASE|UTF\w*|UCS\w*|F|BINARY|OCTAL"
    r"|BEST[A-Z]?|COMMAX?|DOLLARX?|EURO?X?|NLM\w+|NLNUM\w*|NLBEST|NLPCT\w*|NUMX|PERCENT[A-Z]?"
    r"|PVALUE|Z|E|FRACT|ROMAN|WORDS|WORDF|NEGPAREN|SSN|ODDSR|S?IB[A-Z]*|PIB[A-Z]*|RB|PD|PK|ZD"
    r"|\w*DATE\w*|\w*DATM\w*|\w*TIME\w*|(?:DD|MM|YY)\w*(?:YY|MM|DD|N|Q|M|S)|MONYY|MONTH|MONNAME|YEAR"
    r"|YYQ\w*|QTR\w*|WEEK\w*|DOWNAME|DAY|JULDAY|JULIAN|WORDDAT\w|TOD|HHMM|HOUR|MMSS\w*"
    r"|[EB]8601\w*|IS8601\w*|NLD\w*|\w{2,3}DF\w+|YYMON|DTMONYY|DTYEAR|DTYYQC|DTWKDATX)"
)


def traer(sesion: Sesion, librerias: list[str], formatos: list[str]) -> dict[str, Any]:
    """Lee las listas con PROC FORMAT. Con SELECT y CNTLOUT= el catálogo se abre sólo para leer."""
    from .escaneo import texto

    encontrados = _donde_estan(sesion, librerias, set(formatos))
    salida: dict[str, list[dict[str, str]]] = {}
    for catalogo, nombres in encontrados.items():
        sesion.ejecutar(
            f"proc format library={catalogo}\n"
            "    cntlout=work._MLSAS_FMT(keep=fmtname type start end label hlo);\n"
            f"  select {' '.join(nombres)};\nrun;",
            f"las listas de códigos de {catalogo}",
        )
        df = sesion.leer("WORK", "_MLSAS_FMT").rename(columns=str.lower)
        grupos: dict[str, list[dict[str, str]]] = {}
        for fila in df.to_dict("records"):
            if texto(fila.get("type")).upper() not in ("C", "N"):
                continue  # P, I y J son plantillas e informats: no dicen qué significa un valor
            prefijo = "$" if texto(fila["type"]).upper() == "C" else ""
            nombre = prefijo + texto(fila["fmtname"]).upper().lstrip("$")
            grupos.setdefault(nombre, []).append(_codigo(fila, texto))
        for nombre, filas in grupos.items():
            if nombre in formatos and len(filas) <= MAXIMO:
                salida.setdefault(nombre, filas)
    sesion.enviar("proc sql noprint; drop table work._MLSAS_CAT, work._MLSAS_FMT; quit;")
    return salida


def _codigo(fila: dict[str, Any], texto: Any) -> dict[str, str]:
    """``hlo`` dice si el rango no tiene mínimo (L), no tiene máximo (H) o es «otros» (O)."""
    especial = texto(fila.get("hlo")).upper()
    desde = "otros" if "O" in especial else "mínimo" if "L" in especial else texto(fila["start"])
    hasta = "" if "O" in especial else "máximo" if "H" in especial else texto(fila["end"])
    return {
        "desde": desde,
        "hasta": "" if hasta == desde else hasta,
        "significado": texto(fila.get("label")),
    }


def _donde_estan(sesion: Sesion, librerias: list[str], formatos: set[str]) -> dict[str, list[str]]:
    """Catálogo de formatos -> formatos buscados que contiene. SAS los busca en ``fmtsearch``."""
    from .escaneo import texto

    sesion.ejecutar(
        "proc sql noprint;\n  create table work._MLSAS_CAT as\n    select setting"
        " from dictionary.options where optname = 'FMTSEARCH';\nquit;",
        "la opción fmtsearch",
    )
    filas = sesion.leer("WORK", "_MLSAS_CAT").to_dict("records")
    ruta_sas = " ".join(texto(valor) for fila in filas for valor in fila.values()).upper()
    lugares = ["WORK", "LIBRARY", *re.findall(r"[A-Z_][A-Z0-9_.]*", ruta_sas), *librerias]
    catalogos = list(dict.fromkeys(x if "." in x else f"{x}.FORMATS" for x in lugares))

    condiciones = " or ".join(
        "(libname = '{}' and memname = '{}')".format(*c.split(".", 1)) for c in catalogos
    )
    sesion.ejecutar(
        "proc sql noprint;\n  create table work._MLSAS_CAT as\n"
        "    select libname, memname, objname, objtype from dictionary.catalogs\n"
        f"    where {condiciones};\nquit;",
        "la lista de formatos",
    )
    salida: dict[str, list[str]] = {}
    pendientes = set(formatos)
    guardados = [
        {campo.lower(): texto(valor).upper() for campo, valor in fila.items()}
        for fila in sesion.leer("WORK", "_MLSAS_CAT").to_dict("records")
    ]
    for catalogo in catalogos:  # si un formato está en dos catálogos, SAS usa el primero
        for fila in guardados:
            if f"{fila['libname']}.{fila['memname']}" != catalogo:
                continue
            nombre = f"${fila['objname']}" if fila["objtype"] == "FORMATC" else fila["objname"]
            if fila["objtype"] in ("FORMAT", "FORMATC") and nombre in pendientes:
                pendientes.discard(nombre)
                salida.setdefault(catalogo, []).append(nombre)
    return salida
