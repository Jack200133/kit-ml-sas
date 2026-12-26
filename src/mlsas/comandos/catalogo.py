"""``mlsas catalogo ...``: documentación de las tablas SAS."""

from __future__ import annotations

import argparse
import os
import sys
from typing import TYPE_CHECKING, Any

from ..errores import SALIDA_ATENCION, SALIDA_CONFIGURACION, ErrorConfiguracion
from .comun import anotar, cargar, emitir, grupo, nuevo

if TYPE_CHECKING:
    from ..config import Proyecto


def agregar(sub: Any) -> None:
    hijos = grupo(sub, "catalogo", "Documentación de las tablas SAS")

    c = nuevo(hijos, "iniciar", _iniciar, "Crea la carpeta del catálogo, con su guía")
    c.add_argument("--carpeta", metavar="RUTA", help="fuera del proyecto, para compartirlo")

    c = nuevo(
        hijos,
        "escanear",
        _escanear,
        "Lee de SAS las tablas y columnas de una librería; no abre filas",
        "Lee de SAS las tablas y columnas de una librería. No abre filas y nunca cambia una ficha\n"
        "que ya existe.\n\nEjemplo: mlsas catalogo escanear VENTAS --tabla 'FACTURAS*'",
    )
    c.add_argument("libreria", help="librería, o LIBRERIA.TABLA")
    c.add_argument("--tabla", default="", metavar="PATRON", help="sólo estas: 'FACTURAS*'")
    c.add_argument("--codigos", action="store_true", help="trae también las listas de PROC FORMAT")
    c.add_argument(
        "--fichas",
        action=argparse.BooleanOptionalAction,
        help="crear una ficha en blanco por tabla (por defecto, si no son demasiadas)",
    )
    c.add_argument(
        "--aunque-falten",
        action="store_true",
        help="guardar aunque hayan desaparecido más de la mitad de las tablas",
    )

    c = nuevo(
        hijos,
        "importar",
        _importar,
        "Trae un diccionario que ya existe: Excel, CSV o Word",
        "Trae un diccionario que ya existe: Excel, CSV o Word.\n\n"
        "La primera vez enseña qué entendió de cada columna y no guarda nada. Si está bien,\n"
        'repite con --confirmar. Si no:  --mapeo "significado=Título en tu archivo"\n\n'
        "Las observaciones y comentarios también se guardan, como notas. Si una columna quedó\n"
        'sin usar y explica algo:  --mapeo "notas=Título en tu archivo"',
    )
    c.add_argument("archivo")
    c.add_argument(
        "--mapeo",
        action="append",
        default=[],
        metavar="DATO=TITULO",
        help="corrige una columna; se puede repetir",
    )
    c.add_argument(
        "--hoja", action="append", default=[], metavar="NOMBRE", help="usar sólo esta hoja"
    )
    c.add_argument("--nombre", default="", help="nombre con que se guarda (por defecto, el suyo)")
    c.add_argument("--confirmar", action="store_true", help="el mapeo está bien: guárdalo")

    c = nuevo(hijos, "indice", _indice, "Lista las tablas por tema y escribe indice.md")
    c.add_argument("--dominio", default="", metavar="TEMA", help="sólo las tablas de un tema")

    c = nuevo(hijos, "buscar", _buscar, "Encuentra tablas y columnas por tema")
    c.add_argument("texto", nargs="+")

    c = nuevo(hijos, "ver", _ver, "Todo lo que se sabe de una tabla y qué falta preguntar")
    c.add_argument("tabla")

    c = nuevo(hijos, "columnas", _columnas, "Columnas de una tabla")
    c.add_argument("tabla")
    c.add_argument("texto", nargs="*", help="sólo las que mencionan esto")
    c.add_argument("--todas", action="store_true", help="sin límite")

    c = nuevo(hijos, "codigos", _codigos, "Qué significa cada código de una lista")
    c.add_argument("nombre", help="nombre de la lista, o de una columna")

    c = nuevo(hijos, "validar", _validar, "Revisa las fichas: qué falta y qué se contradice")
    c.add_argument("tabla", nargs="?", default="")

    c = nuevo(
        hijos,
        "perfil",
        _perfil,
        "Mide una tabla en SAS: filas, clave repetida, columnas vacías; nunca muestra filas",
    )
    c.add_argument("tabla")
    c.add_argument("--corte", default="", help="2026-11, 2026-11-30... (por defecto, el último)")
    c.add_argument("--columnas", default="", metavar="A,B", help="medir sólo éstas")
    c.add_argument(
        "--clave", default="", metavar="A,B", help="clave a probar, si no la da la ficha"
    )
    c.add_argument("--columna-corte", default="", metavar="COLUMNA", help="la que dice la fecha")
    c.add_argument("--tipo-corte", default="", metavar="TIPO", help="fecha_sas, yyyymm_num...")
    c.add_argument("--cruces", action="store_true", help="probar también los cruces de la ficha")
    c.add_argument("--completa", action="store_true", help="medir toda la tabla, sin corte")

    c = nuevo(hijos, "fugas", _fugas, "Busca datos del catálogo en una carpeta que será pública")
    c.add_argument("carpeta")


def _proyecto(args: argparse.Namespace) -> Proyecto | None:
    """El proyecto; ``None`` si no hay y el catálogo se encuentra por ``MLSAS_CATALOGO``."""
    from ..catalogo import carpetas

    try:
        p = cargar(args)
    except ErrorConfiguracion:
        if args.proyecto or not os.environ.get(carpetas.VARIABLE):
            raise
        p = None
    for ruta in carpetas.no_encontradas(p):
        print(f"AVISO: no encuentro la carpeta del catálogo {ruta}", file=sys.stderr)
    return p


def _iniciar(args: argparse.Namespace) -> int:
    from pathlib import Path

    from ..catalogo import carpetas

    if args.carpeta:
        carpeta = Path(args.carpeta).expanduser().absolute()
    else:
        carpeta = carpetas.de_escritura(_proyecto(args))
    creados = carpetas.crear(carpeta)
    texto = f"El catálogo está en {carpeta}" + ("" if creados else " (ya existía; no cambié nada)")
    if args.carpeta:
        texto += (
            "\nPara usarlo, agrega esa ruta en catalogo.carpetas de proyecto.yaml, o ponla en la "
            f"variable {carpetas.VARIABLE}."
        )
    texto += "\nSigue con: mlsas catalogo escanear LIBRERIA, o mlsas catalogo importar ARCHIVO"
    emitir(args, {"carpeta": carpeta, "creados": creados}, texto)
    return 0


def _escanear(args: argparse.Namespace) -> int:
    from ..catalogo import escaneo, indice

    p = _proyecto(args)
    r = escaneo.escanear(
        p,
        args.libreria,
        args.tabla,
        con_codigos=args.codigos,
        fichas=args.fichas,
        aunque_falten=args.aunque_falten,
        avisar=anotar(args),
    )
    indice.escribir_archivo(p)
    emitir(args, r, escaneo.como_texto(r))
    return SALIDA_ATENCION if r["avisos"] else 0


def _importar(args: argparse.Namespace) -> int:
    from ..catalogo import importar, indice

    mapeo: dict[str, list[str]] = {}
    for par in args.mapeo:
        dato, igual, titulo = par.partition("=")
        if not igual or not titulo.strip():
            raise ErrorConfiguracion(
                f"--mapeo {par} está incompleto.", 'Se escribe --mapeo "significado=Título".'
            )
        mapeo.setdefault(dato.strip(), []).append(titulo.strip())
    p = _proyecto(args)
    r = importar.importar(
        p,
        args.archivo,
        mapeo=mapeo,
        hojas=args.hoja,
        nombre=args.nombre,
        confirmar=args.confirmar,
    )
    if r["confirmado"]:
        indice.escribir_archivo(p)
    emitir(args, r, importar.como_texto(r))
    return SALIDA_ATENCION if "campos" in r and not r["confirmado"] else 0


def _indice(args: argparse.Namespace) -> int:
    from ..catalogo import indice

    p = _proyecto(args)
    r = indice.ver(p, args.dominio)
    texto = r["texto"]
    if not args.dominio:
        ruta, _ = indice.escribir_archivo(p)
        r["archivo"] = ruta
        texto += f"\n\nEscrito en {ruta}"
    emitir(args, r, texto)
    return 0


def _buscar(args: argparse.Namespace) -> int:
    from ..catalogo import busqueda

    r = busqueda.buscar(_proyecto(args), " ".join(args.texto))
    emitir(args, r, busqueda.como_texto(r))
    return 0


def _ver(args: argparse.Namespace) -> int:
    from ..catalogo import lectura

    r = lectura.ver(_proyecto(args), args.tabla)
    emitir(args, r, lectura.como_texto(r))
    return 0


def _columnas(args: argparse.Namespace) -> int:
    from ..catalogo import lectura

    r = lectura.columnas(_proyecto(args), args.tabla, " ".join(args.texto), args.todas)
    emitir(args, r, lectura.columnas_como_texto(r))
    return 0


def _codigos(args: argparse.Namespace) -> int:
    from ..catalogo import codigos
    from ..catalogo.almacen import Catalogo

    r = codigos.ver(Catalogo.abrir(_proyecto(args)), args.nombre)
    emitir(args, r, codigos.como_texto(r))
    return 0


def _validar(args: argparse.Namespace) -> int:
    from .. import salida
    from ..catalogo import validar

    r = validar.validar(_proyecto(args), args.tabla)
    emitir(args, r, validar.como_texto(r))
    return SALIDA_CONFIGURACION if salida.hay_errores(r["hallazgos"]) else 0


def _perfil(args: argparse.Namespace) -> int:
    from ..catalogo import perfil

    r = perfil.perfilar(
        _proyecto(args),
        args.tabla,
        args.corte,
        columnas=args.columnas.split(","),
        clave=args.clave.split(","),
        columna_corte=args.columna_corte,
        tipo_corte=args.tipo_corte,
        completa=args.completa,
        cruces=args.cruces,
        avisar=anotar(args),
    )
    emitir(args, r, perfil.como_texto(r))
    return 0


def _fugas(args: argparse.Namespace) -> int:
    from ..catalogo import fugas

    try:
        p = _proyecto(args)
    except ErrorConfiguracion:
        p = None  # se puede revisar una carpeta cualquiera; el resultado dice qué no se buscó
    r = fugas.buscar(p, args.carpeta)
    emitir(args, r, fugas.como_texto(r))
    return SALIDA_CONFIGURACION if r["hallados"] else 0
