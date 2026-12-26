"""``mlsas predecir``, ``monitorear``, ``reentrenar`` y ``correr``."""

from __future__ import annotations

import argparse
from typing import Any

from ..errores import SALIDA_ATENCION
from .comun import anotar, cargar, emitir, nuevo


def agregar(sub: Any) -> None:
    c = nuevo(sub, "predecir", _predecir, "Predice con el modelo en producción")
    c.add_argument("--corte", help="corte de los datos (por defecto, el más reciente extraído)")

    c = nuevo(
        sub,
        "monitorear",
        _monitorear,
        "Revisa si el modelo en producción sigue sirviendo",
        "Compara lo que predijo con lo que ocurrió y revisa si cambiaron los datos de entrada.\n"
        "Código de salida 3: hay alertas.",
    )
    c.add_argument("--corte", help="corte de los datos (por defecto, el más reciente extraído)")

    c = nuevo(
        sub,
        "reentrenar",
        _reentrenar,
        "Entrena de nuevo y compara con el modelo en producción",
        "No cambia el modelo en producción: deja la evidencia para que una persona decida.\n"
        "Código de salida 3: se recomienda cambiar.",
    )
    c.add_argument("--corte", help="corte de los datos (por defecto, el más reciente extraído)")

    c = nuevo(
        sub,
        "correr",
        _correr,
        "La corrida periódica completa: extrae, predice, monitorea y avisa",
        "Es el comando que se programa. Se puede repetir: cada corte reemplaza su propia salida.\n"
        "Códigos de salida: 0 bien, 1 error, 2 hay que corregir algo, 3 terminó con alertas,\n"
        "4 todavía no (la fuente no tiene el corte, SAS no responde o hay otra corrida en marcha).",
    )
    c.add_argument("--corte", help="corte (por defecto, el último período ya cerrado)")
    c.add_argument("--forzar", action="store_true", help="repite aunque ya se haya corrido")
    c.add_argument("--sin-extraer", action="store_true", help="usa los datos que ya están en disco")
    c.add_argument(
        "--sin-publicar",
        action="store_true",
        help="no escribe en SAS; el CSV de publicar_csv sí se reemplaza",
    )
    c.add_argument("--sin-avisar", action="store_true", help="no envía correo ni mensajes")
    c.add_argument(
        "--programada",
        action="store_true",
        help="la pone el programador de tareas: así «mlsas estado» sabe que corre sola",
    )


def _corte(p: Any, args: argparse.Namespace) -> Any:
    return p.periodo(args.corte) if args.corte else None


def _predecir(args: argparse.Namespace) -> int:
    from .. import candado, prediccion, promocion, salida

    p = cargar(args)
    promocion.exigir_aprobado(p)
    # Comparte el candado con «mlsas correr»: los dos escriben la misma carpeta de salida.
    with candado.tomar(p.estado / "candado", "mlsas predecir"):
        s = prediccion.predecir(p, _corte(p, args), anotar(args))
    r = prediccion.resumen(p, s)
    filas = []
    for clave, valor in r.items():
        if isinstance(valor, dict):
            filas += [[f"total {k}", salida.numero(v, 0)] for k, v in valor.items()]
        else:
            filas.append([clave, salida.numero(valor)])
    emitir(args, r, salida.tabla(["predicción", ""], filas))
    return 0


def _monitorear(args: argparse.Namespace) -> int:
    from .. import monitoreo

    p = cargar(args)
    r = monitoreo.monitorear(p, _corte(p, args), anotar(args))
    texto = (r["carpeta"] / "resumen.md").read_text(encoding="utf-8")
    emitir(args, r, texto + f"\nReporte: {r['carpeta'] / 'reporte.html'}")
    return SALIDA_ATENCION if r["estado"] == "atencion" else 0


def _reentrenar(args: argparse.Namespace) -> int:
    from .. import reentrenamiento

    p = cargar(args)
    r = reentrenamiento.reentrenar(p, _corte(p, args), anotar(args))
    partes = [(r["reporte_entrenamiento"] / "resumen.md").read_text(encoding="utf-8")]
    if r["comparacion"]:
        partes.append((r["comparacion"]["carpeta"] / "resumen.md").read_text(encoding="utf-8"))
    partes.append(r["siguiente"])
    emitir(args, r, "\n".join(partes))
    return SALIDA_ATENCION if r["recomendacion"] == "cambiar" else 0


def _correr(args: argparse.Namespace) -> int:
    from .. import correr

    p = cargar(args)
    r = correr.correr(
        p,
        _corte(p, args),
        forzar=args.forzar,
        extraer=not args.sin_extraer,
        publicar=not args.sin_publicar,
        avisar=not args.sin_avisar,
        programada=args.programada,
        anotar=anotar(args),
    )
    texto = correr.resumen(p, r)
    if r["repetida"]:
        texto += "\nEste corte ya se había corrido; no se repitió."
    emitir(args, r, texto)
    # Se programa todos los días: una alerta ya avisada no debe marcar error hasta el otro corte.
    return SALIDA_ATENCION if r["estado"] == "atencion" and not r["repetida"] else 0
