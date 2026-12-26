"""``mlsas extraer`` y ``mlsas datos ...``."""

from __future__ import annotations

import argparse
from typing import Any

from ..errores import SALIDA_CONFIGURACION, ErrorConfiguracion
from .comun import anotar, cargar, emitir, grupo, nuevo


def agregar(sub: Any) -> None:
    c = nuevo(
        sub,
        "extraer",
        _extraer,
        "Corre los programas SAS de un conjunto y baja su tabla final",
        "Corre en orden los programas de sas/CONJUNTO/, comprueba lo que promete cada uno y deja\n"
        "la última tabla en datos/crudo/CONJUNTO/CORTE/base.parquet.\n"
        "Código de salida 4: la fuente todavía no tiene ese corte, o SAS no responde.",
    )
    c.add_argument("--conjunto", help="por defecto, el que se usa para entrenar")
    c.add_argument("--corte", help="2026-01 o 2026-01-26 (por defecto, el último período cerrado)")
    c.add_argument(
        "--desde", type=int, metavar="N", help="retoma en ese paso y reutiliza los anteriores"
    )
    c.add_argument("--solo-revisar", action="store_true", help="revisa los programas sin usar SAS")

    hijos = grupo(sub, "datos", "Revisa los datos ya extraídos, sin mostrar filas")
    c = nuevo(
        hijos,
        "validar",
        _validar,
        "Revisa si la base sirve para entrenar",
        "Código de salida 2: hay algo que corregir.",
    )
    _elegir(c)
    c = nuevo(hijos, "perfil", _perfil, "Resume cada columna y los totales por período")
    _elegir(c)
    c.add_argument(
        "--periodos", type=int, default=12, metavar="N", help="cuántos mostrar (por defecto, 12)"
    )
    c.add_argument(
        "--columna",
        metavar="NOMBRE",
        help="sólo esa columna, período por período: desde cuándo cambió",
    )
    c = nuevo(hijos, "cortes", _cortes, "Lista los cortes ya extraídos")
    c.add_argument("--conjunto", help="sólo ese conjunto")


def _elegir(c: argparse.ArgumentParser) -> None:
    c.add_argument("--conjunto", help="por defecto, el que se usa para entrenar")
    c.add_argument("--corte", help="por defecto, el más reciente extraído")


# --- extraer --------------------------------------------------------------------------------


def _extraer(args: argparse.Namespace) -> int:
    from .. import candado, correr, extraccion

    p = cargar(args)
    conjunto = args.conjunto or p.sas.entrenamiento
    corte = p.periodo(args.corte) if args.corte else correr.corte_actual(p)
    if args.solo_revisar:
        r = extraccion.extraer(p, conjunto, corte, solo_revisar=True)
        emitir(args, r, _revision(r))
        return 0
    # Comparte el candado con «mlsas correr»: los dos escriben las mismas tablas de trabajo.
    with candado.tomar(p.estado / "candado", f"mlsas extraer {corte}"):
        r = extraccion.extraer(p, conjunto, corte, anotar=anotar(args), desde=args.desde)
    texto = f"Listo: {r['filas']:,} filas de '{conjunto}' para el corte {corte}."
    notas = [f"{x['archivo']}: {a}" for x in r["pasos"] for a in x["avisos"]]
    if notas:
        texto += "\nSAS dejó notas que conviene mirar:\n" + "\n".join(f"  - {x}" for x in notas)
    emitir(args, r, f"{texto}\nSigue con: mlsas datos validar")
    return 0


def _revision(r: dict[str, Any]) -> str:
    from ..extraccion import como_let

    partes = []
    for x in r["pasos"]:
        partes.append(f"{x['archivo']}: crea {', '.join(x['crea'])}. {x['descripcion']}")
        partes += [f"  {h}" for h in x["hallazgos"]]
    avisos = sum(len(x["hallazgos"]) for x in r["pasos"])
    como = "sin observaciones" if not avisos else f"con {avisos} aviso(s)"
    return "\n".join(
        [
            *partes,
            "",
            f"{len(r['pasos'])} programas revisados, {como}. No se envió nada a SAS.",
            "",
            f"Valores para el corte {r['corte']} (cópialos arriba de un programa para probarlo en "
            "Enterprise Guide):",
            como_let(r["macros"]).rstrip(),
        ]
    )


# --- datos ----------------------------------------------------------------------------------


def _base(args: argparse.Namespace) -> tuple[Any, Any]:
    from .. import datos

    p = cargar(args)
    corte = p.periodo(args.corte) if args.corte else None
    conjunto = args.conjunto or p.sas.entrenamiento
    p.conjunto(conjunto)  # avisa si el nombre no existe
    return p, datos.cargar(p, conjunto, corte)


def _validar(args: argparse.Namespace) -> int:
    from .. import datos, extraccion, salida

    p, base = _base(args)
    con_objetivo = p.conjunto(base.conjunto).con_objetivo
    hallazgos = datos.validar(p.datos, base.df, p.tipo, base.corte, con_objetivo)
    hallazgos += extraccion.revisar_programas(p, base.conjunto, base.manifiesto)
    malo = salida.hay_errores(hallazgos)
    de_la_extraccion = base.manifiesto.get("avisos", [])
    # Si el último intento de extraer falló, sigue aquí la base anterior: la fecha lo delata.
    cuando = str(base.manifiesto.get("inicio", ""))[:16].replace("T", " ")
    texto = [
        f"Base '{base.conjunto}', corte {base.corte}: {len(base.df):,} filas"
        + (f", extraídas el {cuando}." if cuando else ".")
    ]
    texto += [str(h) for h in hallazgos]
    texto += [f"[AVISO] extracción: {x}" for x in de_la_extraccion]
    if malo:
        texto.append("No se puede usar así: corrige los errores y extrae otra vez.")
    else:
        texto.append(
            "Sirve para seguir. Falta lo que ningún programa sabe: compara un total de "
            "«mlsas datos perfil» con un reporte en el que confíes."
        )
    r = {
        "conjunto": base.conjunto,
        "corte": str(base.corte),
        "filas": len(base.df),
        "valida": not malo,
        "hallazgos": hallazgos,
        "avisos_extraccion": de_la_extraccion,
    }
    emitir(args, r, "\n".join(texto))
    return SALIDA_CONFIGURACION if malo else 0


def _perfil(args: argparse.Namespace) -> int:
    from .. import datos, salida

    p, base = _base(args)
    if args.columna:
        return _perfil_columna(args, p, base)
    perfil = datos.perfil(p.datos, base.df, p.es_pronostico)
    r = {"conjunto": base.conjunto, "corte": str(base.corte), **perfil}
    r["periodos"] = _por_periodo(p, base.df)[-max(1, args.periodos) :]
    n = salida.numero
    filas = []
    for x in r["columnas"]:
        if x["rol"] == "fecha":
            detalle = f"{x['desde']} a {x['hasta']}, {x['periodos']} períodos"
        elif x["rol"] == "categoría":
            comunes = ", ".join(f"{k} ({v:,})" for k, v in x["frecuentes"].items())
            detalle = f"{x['distintos']:,} distintos" + (f": {comunes}" if comunes else "")
        elif x["rol"] == "entidad":
            detalle = f"{x['distintos']:,} distintos"
        elif x["rol"] == "sensible":
            detalle = x["nota"]
        elif x.get("media") is None:
            detalle = "muy pocos casos con dato"
        else:
            detalle = (
                f"media {n(x['media'])}, mediana {n(x['p50'])}, de {n(x['p1'])} a {n(x['p99'])} "
                f"(98% central), ceros {x['ceros']:.0%}"
            )
        filas.append([x["columna"], x["rol"], f"{x['vacios']:.1%}", detalle])
    objetivo = p.datos.objetivo
    periodos = [
        [x["periodo"], f"{x['filas']:,}", f"{x['nuevos']:,}", f"{x['ya_no_estan']:,}",
         n(x["total"], 0), n(x["promedio"])]
        for x in r["periodos"]
    ]  # fmt: skip
    encabezados = ["período", "filas", "nuevos", "ya no están", f"total {objetivo}", "promedio"]
    texto = [
        f"Base '{base.conjunto}', corte {base.corte}: {r['filas']:,} filas, "
        f"{r['entidades']:,} casos.",
        "",
        salida.tabla(["columna", "papel", "vacíos", "resumen"], filas),
        "",
        salida.tabla(encabezados, periodos),
    ]
    emitir(args, r, "\n".join(texto))
    return 0


def _perfil_columna(args: argparse.Namespace, p: Any, base: Any) -> int:
    from .. import datos, salida

    columna, n = args.columna.lower(), salida.numero
    if columna not in base.df:
        raise ErrorConfiguracion(
            f"La base '{base.conjunto}' no tiene la columna '{columna}'.",
            f"Tiene: {', '.join(base.df.columns)}.",
        )
    if columna in {*p.llave, *p.datos.sensibles}:
        raise ErrorConfiguracion(
            f"'{columna}' es parte de la llave o está marcada como sensible: no se resume.",
            "Elige otra columna. Para ver esa, abre la tabla en Enterprise Guide.",
        )
    periodos = datos.columna_por_periodo(p.datos, base.df, columna, p.es_pronostico)
    periodos = periodos[-max(1, args.periodos) :]
    filas = []
    for x in periodos:
        fila = [x["periodo"], f"{x['filas']:,}", f"{x['vacios']:.1%}"]
        if "distintos" in x:
            comunes = ", ".join(f"{k} ({v:,})" for k, v in x["frecuentes"].items())
            fila += [f"{x['distintos']:,}", comunes or "—"]
        elif "media" in x:
            fila += [f"{x['ceros']:.0%}", *(n(x[k]) for k in ("media", "p50", "p1", "p99"))]
        else:
            fila += ["muy pocos casos", *["—"] * 4]
        filas.append(fila)
    por_valor = any("distintos" in x for x in periodos)
    resto = (
        ["distintos", "más comunes"] if por_valor else ["ceros", "media", "mediana", "p1", "p99"]
    )
    texto = [
        f"Columna '{columna}' de '{base.conjunto}', corte {base.corte}.",
        "",
        salida.tabla(["período", "filas", "vacíos", *resto], filas),
    ]
    if not por_valor:
        texto += ["", "Entre p1 y p99 está el 98% central de los valores."]
    r = {"conjunto": base.conjunto, "corte": str(base.corte), "columna": columna}
    emitir(args, r | {"periodos": periodos}, "\n".join(texto))
    return 0


def _por_periodo(p: Any, df: Any) -> list[dict[str, Any]]:
    """Filas, casos que entran y salen, y total del objetivo. Es lo que se compara a mano."""
    import numpy as np

    from ..datos import MINIMO_GRUPO, periodo_de

    d, salida, antes = p.datos, [], None
    numero = df.groupby(d.entidad, sort=False, dropna=False).ngroup()
    for fecha, parte in df.groupby(d.fecha):
        casos = np.unique(numero[parte.index])
        conocido = parte[d.objetivo].dropna() if d.objetivo in parte else []
        # En pronóstico un caso es un producto o una bodega: el total sirve aunque haya pocos.
        visible = len(conocido) >= (1 if p.es_pronostico else MINIMO_GRUPO)
        if visible and p.tipo == "clasificacion":  # ahí el total es un conteo de casos
            visible = not 0 < conocido.sum() < MINIMO_GRUPO
        salida.append(
            {
                "periodo": str(periodo_de(d, fecha)),
                "filas": len(parte),
                "nuevos": len(np.setdiff1d(casos, antes)) if antes is not None else 0,
                "ya_no_estan": len(np.setdiff1d(antes, casos)) if antes is not None else 0,
                "total": round(float(conocido.sum()), 4) if visible else None,
                "promedio": round(float(conocido.mean()), 4) if visible else None,
            }
        )
        antes = casos
    return salida


def _cortes(args: argparse.Namespace) -> int:
    import json

    from .. import datos, salida

    p = cargar(args)
    if args.conjunto:
        p.conjunto(args.conjunto)
    lista = []
    for conjunto in [args.conjunto] if args.conjunto else p.sas.conjuntos:
        for corte in datos.cortes_disponibles(p, conjunto):
            ficha = p.carpeta_datos(conjunto, corte) / "manifiesto.json"
            m = json.loads(ficha.read_text(encoding="utf-8")) if ficha.is_file() else {}
            lista.append(
                {
                    "conjunto": conjunto,
                    "corte": str(corte),
                    "filas": m.get("filas"),
                    "columnas": len(m.get("columnas", [])) or None,
                    "metodo": m.get("metodo"),
                    "extraido": m.get("inicio"),
                    "avisos": m.get("avisos", []),
                }
            )
    filas = [
        [x["conjunto"], x["corte"], salida.numero(x["filas"]), x["extraido"] or "", avisos]
        for x in lista
        for avisos in [len(x["avisos"])]
    ]
    texto = (
        salida.tabla(["conjunto", "corte", "filas", "extraído", "avisos"], filas)
        if filas
        else "Todavía no hay datos extraídos. Ejecuta: mlsas extraer"
    )
    emitir(args, lista, texto)
    return 0
