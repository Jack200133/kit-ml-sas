"""``mlsas entrenar``, ``modelos``, ``comparar``, ``registrar``, ``proponer`` y ``promover``."""

from __future__ import annotations

import argparse
from typing import Any

from ..errores import SALIDA_ATENCION, SALIDA_TODAVIA_NO, ErrorConfiguracion, ErrorMLSAS
from .comun import anotar, cargar, emitir, nuevo


def agregar(sub: Any) -> None:
    c = nuevo(
        sub,
        "entrenar",
        _entrenar,
        "Entrena los candidatos, los mide en el tiempo y elige uno",
        "Entrena los candidatos de proyecto.yaml, los mide con períodos que no vieron y guarda\n"
        "el ganador en modelos/candidatos. No cambia el modelo en producción.\n"
        "Código de salida 3: terminó, pero el resultado no cumple lo acordado.",
    )
    c.add_argument("--corte", help="corte de los datos (por defecto, el más reciente extraído)")
    c.add_argument("--candidatos", nargs="+", metavar="NOMBRE", help="sólo estos algoritmos")

    nuevo(sub, "modelos", _modelos, "Lista los candidatos y el modelo en producción")

    c = nuevo(
        sub,
        "comparar",
        _comparar,
        "Compara un candidato con el modelo en producción",
        "Mide los dos en los mismos períodos y casos, y recomienda cambiar o mantener.\n"
        "Código de salida 3: se recomienda cambiar y una persona debe decidir.",
    )
    c.add_argument("version", nargs="?", help="candidato (por defecto, el más reciente)")
    c.add_argument("--corte", help="corte de los datos con que se comparan")

    c = nuevo(
        sub,
        "registrar",
        _registrar,
        "Anota un modelo en MLflow",
        "Guarda métricas, reportes y el modelo, y le pone el alias champion (si es el aprobado)\n"
        "o challenger. Repetirlo no crea duplicados. Usa MLFLOW_TRACKING_URI si está definida;\n"
        "si no, una base local en .mlsas/mlflow.",
    )
    c.add_argument("version", nargs="?", help="modelo (por defecto, el que está en producción)")

    c = nuevo(
        sub,
        "proponer",
        _proponer,
        "Prepara el cambio de modelo como pull request",
        "Crea la rama modelo/VERSION con el modelo y su evidencia, sin tocar tu carpeta.\n"
        "Aprobar y unir ese cambio es lo que pone el modelo en producción.",
    )
    c.add_argument("version", help="candidato que se propone")
    c.add_argument("--motivo", default="", help="por qué se propone")
    c.add_argument("--subir", action="store_true", help="sube la rama al servidor (git push)")
    c.add_argument("--pr", action="store_true", help="sube la rama y abre el pull request con gh")

    c = nuevo(
        sub,
        "promover",
        _promover,
        "Pone un modelo en producción sin pull request (lo ejecuta quien aprueba)",
    )
    c.add_argument("version", nargs="?", help="candidato que se aprueba")
    c.add_argument("--aprobado-por", default="", metavar="NOMBRE", help="persona que lo decide")
    c.add_argument("--motivo", default="", help="por qué; obligatorio si no cumple lo acordado")
    c.add_argument("--regresar", action="store_true", help="vuelve al modelo anterior")


def _corte(p: Any, args: argparse.Namespace) -> Any:
    return p.periodo(args.corte) if args.corte else None


def _version(p: Any, args: argparse.Namespace) -> str:
    from .. import entrenamiento
    from ..errores import ErrorModelo

    if args.version:
        return args.version
    guardados = entrenamiento.listar(p)
    if not guardados:
        raise ErrorModelo("Todavía no hay candidatos.", "Entrena uno: mlsas entrenar")
    return guardados[0]["version"]


def _entrenar(args: argparse.Namespace) -> int:
    from .. import entrenamiento
    from ..config import CANDIDATOS

    p = cargar(args)
    for nombre in args.candidatos or []:
        if nombre not in CANDIDATOS:
            raise ErrorConfiguracion(f"No existe el candidato '{nombre}'.", ", ".join(CANDIDATOS))
    r = entrenamiento.entrenar(p, _corte(p, args), args.candidatos, anotar(args))
    if not r.apto:
        siguiente = "mejora las variables o los datos y entrena otra vez."
    elif _hay_rival(p, {"datos_simulados": r.datos["datos"]["simulados"]}):
        siguiente = f"compáralo con el modelo en producción: mlsas comparar {r.version}"
    else:
        siguiente = (
            f"enseña el reporte a quien aprueba. Si está de acuerdo: mlsas proponer {r.version}"
        )
    texto = (r.carpeta_reporte / "resumen.md").read_text(encoding="utf-8")
    texto += (
        f"\nReporte: {r.carpeta_reporte / 'reporte.html'}\nCandidato guardado: {r.carpeta_modelo}"
        f"\nSigue: {siguiente}"
    )
    datos = {
        **r.datos,
        "reporte": r.carpeta_reporte,
        "modelo": r.carpeta_modelo,
        "siguiente": siguiente,
    }
    emitir(args, datos, texto)
    return 0 if r.apto else SALIDA_ATENCION


def _hay_rival(p: Any, ficha: dict[str, Any]) -> bool:
    from .. import campeon

    try:
        return campeon.hay_rival(campeon.leer(p), ficha)
    except ErrorMLSAS:  # campeon.yaml dañado: el entrenamiento ya terminó, y comparar lo explica
        return True


def _modelos(args: argparse.Namespace) -> int:
    from .. import campeon, entrenamiento, metricas, promocion, salida

    p = cargar(args)
    actual, guardados = campeon.leer(p), entrenamiento.listar(p)
    filas = []
    for x in guardados:
        m = x["metrica"] or {}
        marca = " (en producción)" if actual and actual["version"] == x["version"] else ""
        marca += " (de práctica)" if x["datos_simulados"] else ""
        x["cumple_hoy"] = not promocion.por_que_no_cumple(p, x)
        veredicto = (x["veredicto"] or "").replace("_", " ")
        if x["veredicto"] == "apto" and not x["cumple_hoy"]:
            veredicto = "era apto; hoy no cumple"
        # Validación va primero porque con ella se elige entre versiones, no con la prueba.
        valores = [m.get("validacion"), m.get("valor")]
        filas.append(
            [
                x["version"] + marca,
                x["candidato"],
                *(f"{m['nombre']} {metricas.texto(m['nombre'], v)}" if m else "" for v in valores),
                veredicto,
                x["entrenado_hasta"],
            ]
        )
    partes = []
    if actual:
        quien = (actual.get("aprobacion") or {}).get("por") or "pull request"
        partes.append(f"En producción: {actual['version']} (aprobó: {quien})\n")
    else:
        partes.append("Todavía no hay un modelo en producción.\n")
    encabezados = ["candidato", "algoritmo", "validación", "prueba", "veredicto", "hasta"]
    partes.append(salida.tabla(encabezados, filas) if filas else "Sin candidatos guardados.")
    emitir(args, {"campeon": actual, "candidatos": guardados}, "\n".join(partes))
    return 0


def _comparar(args: argparse.Namespace) -> int:
    from .. import campeon, comparacion

    p = cargar(args)
    actual = campeon.leer(p)
    version = args.version or ("VERSION" if actual is None else _version(p, args))
    ficha = campeon.ficha_candidato(p, version)
    if actual is None or (ficha and not campeon.hay_rival(actual, ficha)):
        siguiente = f"Si cumple y quien aprueba está de acuerdo: mlsas proponer {version}"
        por_que = (
            f"El modelo en uso ({actual['version']}) es de práctica: no se compara con uno que "
            "aprendió de tu SAS."
            if actual
            else "Todavía no hay un modelo en producción: no hay con qué comparar."
        )
        texto = (
            f"{por_que} El reporte de entrenamiento ya mide al candidato contra la línea base.\n"
            f"Sigue: {siguiente}"
        )
        emitir(args, {"recomendacion": None, "siguiente": siguiente}, texto)
        return SALIDA_TODAVIA_NO
    r = comparacion.comparar(p, version, _corte(p, args), anotar(args))
    texto = (r["carpeta"] / "resumen.md").read_text(encoding="utf-8")
    emitir(args, r, texto + f"\nReporte: {r['carpeta'] / 'reporte.html'}")
    return SALIDA_ATENCION if r["recomendacion"] == "cambiar" else 0


def _registrar(args: argparse.Namespace) -> int:
    from .. import campeon, registro

    p = cargar(args)
    actual = campeon.leer(p)
    version = args.version or (actual["version"] if actual else _version(p, args))
    r = registro.registrar(p, version)
    emitir(args, r, registro.como_texto(r))
    return 0


def _proponer(args: argparse.Namespace) -> int:
    from .. import promocion

    p = cargar(args)
    r = promocion.proponer(p, args.version, args.motivo, args.subir, args.pr)
    texto = [f"Rama lista: {r['rama']} (sigues en {r['base']}; el modelo en uso no cambió)."]
    if r["pull_request"]:
        texto.append(f"Pull request: {r['pull_request']}")
    elif r["subida"]:
        texto.append(f"Abre el pull request en GitHub con la descripción de {r['descripcion']}")
    elif promocion.tiene_servidor(p):
        texto.append(f"Súbela cuando quieras:  git push -u origin {r['rama']}")
        texto.append(f"Descripción para el pull request: {r['descripcion']}")
    else:
        texto.append(
            f"Falta la decisión de quien aprueba: que lea {r['descripcion']} y, si está de "
            f"acuerdo, corra en su terminal:\n  {promocion.como_aprobar(p, args.version)}"
        )
    emitir(args, r, "\n".join(texto))
    return 0


def _promover(args: argparse.Namespace) -> int:
    from .. import promocion

    p = cargar(args)
    if args.regresar:
        ficha = promocion.regresar(p, args.aprobado_por, args.motivo)
    elif not args.version:
        raise ErrorConfiguracion(
            "Falta la versión que se aprueba.",
            'Mira cuáles hay con mlsas modelos, y usa: mlsas promover VERSION --aprobado-por "Tu '
            'Nombre"',
        )
    else:
        ficha = promocion.promover(p, args.version, args.aprobado_por, args.motivo)
    texto, siguiente = promocion.como_texto(ficha), promocion.por_rehacer(p, ficha)
    if siguiente:
        texto += f"\n\n{siguiente}"
    emitir(args, ficha | {"siguiente": siguiente or None}, texto)
    return 0
