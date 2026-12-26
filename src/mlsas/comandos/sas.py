"""``mlsas sas ...`` y ``mlsas egp``: mirar qué hay en SAS y revisar programas."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ..errores import SALIDA_CONFIGURACION
from .comun import anotar, cargar, emitir, grupo, nuevo


def agregar(sub: Any) -> None:
    hijos = grupo(sub, "sas", "Mira qué hay en SAS y revisa programas")
    nuevo(hijos, "probar", _probar, "Abre una sesión y comprueba las librerías del proyecto")
    nuevo(hijos, "librerias", _librerias, "Lista las librerías de la sesión")

    c = nuevo(hijos, "tablas", _tablas, "Lista las tablas de una librería")
    c.add_argument("libreria")
    c.add_argument("--contiene", metavar="TEXTO", help="sólo las que tengan ese texto")

    c = nuevo(hijos, "columnas", _columnas, "Lista las columnas de una tabla, sin leer sus datos")
    c.add_argument("tabla", metavar="LIBRERIA.TABLA")

    c = nuevo(
        hijos,
        "revisar",
        _revisar,
        "Revisa programas SAS sin enviarlos",
        "Busca lo que el kit no enviaría (escribir fuera de la librería de trabajo, claves,\n"
        "comandos del sistema) y errores comunes que SAS no marca. No se conecta.\n"
        "Código de salida 2: hay algo que corregir.",
    )
    c.add_argument("archivos", nargs="+", metavar="ARCHIVO", help="programas .sas o carpetas")

    c = nuevo(
        sub,
        "egp",
        _egp,
        "Saca los programas de un proyecto de Enterprise Guide",
        "Lee el .egp sin abrir SAS ni Enterprise Guide, y deja en sas/referencia/ un programa por\n"
        "tarea y un INDICE.md. Tapa los usuarios y claves que reconoce: revísalos antes de\n"
        "subirlos a git. Son para consultar: el kit no los corre.\n"
        "Señala lo que escribe fuera de WORK: ahí hay que decidir al reescribirlo.",
    )
    c.add_argument("archivo", metavar="ARCHIVO.egp")
    c.add_argument("--solo-ver", action="store_true", help="muestra las tareas sin escribir nada")


def _usos(p: Any) -> dict[str, str]:
    """Para qué usa el proyecto cada librería, según proyecto.yaml."""
    usos = {x.upper(): "lectura" for x in p.sas.librerias_lectura}
    usos |= {x: "escritura" for x in p.librerias_escribibles}
    return usos | {p.sas.libreria_trabajo.upper(): "trabajo"}


def _probar(args: argparse.Namespace) -> int:
    from ..sas import sesion

    p = cargar(args)
    with sesion.abrir(p) as s:
        metodo, hay = s.metodo, {x.upper() for x in s.librerias()} | {"WORK"}
        usos = {x: uso for x, uso in _usos(p).items() if x in hay}
        # Leer la lista de tablas comprueba el permiso; que la librería exista no lo garantiza.
        tablas = {x: len(s.tablas(x)) for x in usos}
        que_hacer = "revisa el nombre en proyecto.yaml, o pide que las asignen a tu usuario."
        if metodo == "simulado":
            que_hacer = s.que_hay()
    faltan = sorted(set(_usos(p)) - hay)
    texto = [f"La sesión abre bien (método: {metodo})."]
    if metodo == "simulado":
        texto = ["La sesión simulada abre bien. Son datos de práctica: no es SAS."]
    texto += [f"  {x} ({usos[x]}): {n:,} tablas" for x, n in sorted(tablas.items())]
    if faltan:
        texto += [f"No están en la sesión: {', '.join(faltan)}.", f"Qué hacer: {que_hacer}"]
    datos = {"metodo": metodo, "librerias": tablas, "faltan": faltan}
    emitir(args, datos, "\n".join(texto))
    return SALIDA_CONFIGURACION if faltan else 0


def _librerias(args: argparse.Namespace) -> int:
    from .. import salida
    from ..sas import sesion

    p = cargar(args)
    with sesion.abrir(p) as s:
        nombres = s.librerias()
    usos = _usos(p)
    filas = [{"nombre": x, "uso": usos.get(x.upper(), "")} for x in nombres]
    texto = salida.tabla(["librería", "en proyecto.yaml"], [[x["nombre"], x["uso"]] for x in filas])
    emitir(args, filas, texto)
    return 0


def _tablas(args: argparse.Namespace) -> int:
    from .. import salida
    from ..catalogo.texto import una_linea
    from ..sas import sesion

    p = cargar(args)
    with sesion.abrir(p) as s:
        tablas = [x | {"etiqueta": una_linea(x["etiqueta"])} for x in s.tablas(args.libreria)]
    resto = ("etiqueta", "modificada")
    if args.contiene:
        buscado = args.contiene.lower()
        tablas = [x for x in tablas if buscado in f"{x['nombre']} {x['etiqueta']}".lower()]
    filas = [
        [x["nombre"], x["tipo"], salida.numero(x["filas"]), *(x[c] or "" for c in resto)]
        for x in tablas
    ]
    encabezados = ["tabla", "tipo", "filas", "etiqueta", "modificada"]
    texto = salida.tabla(encabezados, filas) if filas else "No hay tablas que mostrar."
    emitir(args, tablas, texto)
    return 0


def _columnas(args: argparse.Namespace) -> int:
    from .. import salida
    from ..catalogo.texto import una_linea
    from ..errores import ErrorConfiguracion
    from ..sas import sesion

    libreria, _, tabla = args.tabla.partition(".")
    if not tabla:
        raise ErrorConfiguracion(
            f"'{args.tabla}' no dice en qué librería está la tabla.",
            "Escríbela completa, por ejemplo: mlsas sas columnas VENTAS.FACTURAS",
        )
    p = cargar(args)
    with sesion.abrir(p) as s:
        columnas = [x | {"etiqueta": una_linea(x["etiqueta"])} for x in s.columnas(libreria, tabla)]
    campos = ("nombre", "tipo", "largo", "formato", "etiqueta")
    filas = [["" if x[c] is None else x[c] for c in campos] for x in columnas]
    emitir(args, columnas, salida.tabla(campos, filas))
    return 0


def _revisar(args: argparse.Namespace) -> int:
    from .. import correr, extraccion, salida

    p = cargar(args)
    corte = correr.corte_actual(p)
    carpetas = {p.ruta(c.carpeta).resolve(): nombre for nombre, c in p.sas.conjuntos.items()}
    hallazgos: dict[str, list[salida.Hallazgo]] = {}
    for archivo in _programas(args.archivos):
        conjunto = carpetas.get(archivo.resolve().parent, p.sas.entrenamiento)
        codigo = extraccion.leer_codigo(archivo)
        valores = extraccion.macros(p, conjunto, corte)
        # Fuera de las carpetas del proyecto no se exige encabezado: el programa puede ser de EG.
        propio = archivo.resolve().parent in carpetas
        encabezado = extraccion.revisar_encabezado(archivo) if propio else []
        revisado = extraccion.revisar_codigo(p, codigo, archivo.name, valores)
        hallazgos[str(archivo)] = encabezado + revisado
    malo = any(salida.hay_errores(x) for x in hallazgos.values())
    partes = []
    for archivo, lista in hallazgos.items():
        partes += [str(h) for h in lista] or [f"[OK] {Path(archivo).name}: sin observaciones"]
    emitir(args, {"valido": not malo, "archivos": hallazgos}, "\n".join(partes))
    return SALIDA_CONFIGURACION if malo else 0


def _programas(rutas: list[str]) -> list[Path]:
    from ..errores import ErrorConfiguracion

    archivos: list[Path] = []
    for ruta in map(Path, rutas):
        if ruta.is_dir():
            archivos += sorted(x for x in ruta.rglob("*") if x.suffix.lower() == ".sas")
        elif ruta.is_file():
            archivos.append(ruta)
        else:
            raise ErrorConfiguracion(
                f"No existe {ruta}.",
                "Revisa el nombre. Los programas del proyecto están en sas/, por ejemplo: "
                "mlsas sas revisar sas/historia",
            )
    if not archivos:
        raise ErrorConfiguracion("No hay programas .sas en esa carpeta.")
    return archivos


def _egp(args: argparse.Namespace) -> int:
    import re

    from .. import salida
    from ..sas import egp

    archivo = Path(args.archivo).expanduser()
    tareas = egp.leer(archivo)
    filas = [
        [t.orden, t.nombre, egp.ESTADOS[t.estado], egp.varias(t.salidas), "sí" if t.manual else ""]
        for t in tareas
    ]
    partes = [salida.tabla(["#", "tarea", "estado", "crea", "manual"], filas)]
    if fuera := egp.escriben_fuera(tareas):
        partes.append(f"\nEscriben fuera de WORK:\n{fuera}")
    carpeta = None
    if not args.solo_ver:
        p = cargar(args)
        # Una carpeta por .egp: dos proyectos tienen tareas con el mismo número y nombre.
        nombre = re.sub(r"[^\w-]+", "_", archivo.stem).strip("_").lower() or "proyecto"
        carpeta = p.ruta("sas", "referencia", nombre)
        egp.guardar(tareas, carpeta, archivo.name, anotar(args))
        anotar(args)(f"{len(tareas)} programas en {carpeta}. Empieza por INDICE.md.")
        anotar(args)("Antes de subirlos a git, ábrelos: tapé las claves que reconocí, no todas.")
    datos = [
        {"orden": t.orden, "nombre": t.nombre, "tipo": t.tipo, "estado": t.estado,
         "crea": t.salidas, "fuera_de_work": t.fuera_de_work, "depende_de": t.depende_de,
         "manual": t.manual, "archivo": t.archivo}
        for t in tareas
    ]  # fmt: skip
    emitir(args, {"carpeta": carpeta, "tareas": datos}, "\n".join(partes))
    return 0
