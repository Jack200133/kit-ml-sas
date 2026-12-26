"""``mlsas caso`` y ``mlsas estado``."""

from __future__ import annotations

import argparse
from typing import Any

from ..errores import SALIDA_CONFIGURACION
from .comun import cargar, emitir, nuevo


def agregar(sub: Any) -> None:
    nuevo(sub, "caso", _caso, "Revisa proyecto.yaml y dice qué falta")
    nuevo(sub, "estado", _estado, "En qué paso va el proyecto y qué sigue")


def _caso(args: argparse.Namespace) -> int:
    from .. import config, salida

    p = cargar(args)
    hallazgos = config.revisar(p)
    hallazgos += [
        salida.Hallazgo("aviso", x, "es PROVISIONAL", "Confírmalo antes de entrenar.")
        for x in config.provisionales(p)
    ]
    malo = salida.hay_errores(hallazgos)
    partes = [str(x) for x in hallazgos]
    if not malo:
        partes = [_en_palabras(p), *([""] if partes else []), *partes]
    datos = {"valido": not malo, "caso": p.nombre, "tipo": p.tipo, "hallazgos": hallazgos}
    emitir(args, datos, "\n".join(partes))
    return SALIDA_CONFIGURACION if malo else 0


def _en_palabras(p: Any) -> str:
    """El acuerdo completo en pocas líneas, para que alguien del negocio lo confirme."""
    from .. import metricas

    d, v, m = p.datos, p.validacion, p.metrica
    cada = {"diaria": "día", "semanal": "semana", "mensual": "mes"}[d.frecuencia]
    casos = " + ".join(d.entidad)
    unidad = f" ({d.unidad})" if d.unidad else ""
    if p.es_pronostico:
        que = f"Pronostica {d.objetivo}{unidad} por {casos}, {v.horizonte} período(s) adelante"
    elif p.tipo == "clasificacion":
        que = f"Estima la probabilidad de {d.objetivo} por {casos}"
    else:
        que = f"Estima {d.objetivo}{unidad} por {casos}"
    lineas = [
        f"{p.nombre}: {que}, cada {cada}.",
        f"Sirve para decidir: {p.caso.decision}",
        f"Se mide con {m.principal.upper()}. {metricas.EXPLICACION[m.principal]}",
        f"Es aceptable desde {metricas.texto(m.principal, m.aceptable)} y tiene que ganarle a la "
        f"línea base '{p.linea_base.metodo}' por {m.mejora_minima:.0%} o más.",
        f"Se prueba en {v.cortes} corte(s) de validación y {v.prueba} de prueba "
        f"({v.esquema.replace('_', ' ')}).",
    ]
    if m.alerta is not None:
        lado = "pasa de" if m.principal in metricas.MENOR_ES_MEJOR else "baja de"
        lineas.append(f"En producción avisa si {lado} {metricas.texto(m.principal, m.alerta)}.")
    return "\n".join(lineas)


def _estado(args: argparse.Namespace) -> int:
    from .. import estado, reportes, salida

    p = cargar(args)
    r = estado.revisar(p)
    filas = [[x["paso"], x["nombre"], x["estado"], x["evidencia"]] for x in r["pasos"]]
    texto = f"{r['caso'] or '(sin nombre)'}\n\n"
    if r["practica"]:
        texto += f"{reportes.DATOS_SIMULADOS}\n\n"
    texto += salida.tabla(["paso", "nombre", "estado", "evidencia"], filas)
    siguiente = r["siguiente"]
    if siguiente:
        texto += (
            f"\n\nSigue el paso {siguiente['paso']}: {siguiente['siguiente']}\n"
            f"Skill: {siguiente['skill']}"
        )
    else:
        texto += "\n\nTodo en orden."
    if r["practica"]:
        texto += f"\n\n{estado.DE_VERDAD}"
    emitir(args, r, texto)
    return 0
