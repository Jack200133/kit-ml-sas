"""En qué paso va el proyecto y qué sigue, mirando sólo lo que hay en disco.

Lo usan las personas (``mlsas estado``) y los agentes, que al empezar una conversación no
saben qué se hizo antes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import campeon, config, datos, metricas
from .config import Proyecto
from .errores import ErrorMLSAS
from .promocion import PREFIJO_RAMA, rama_actual

HECHO, EN_CURSO, FALTA = "hecho", "en curso", "falta"
_DEL_CASO = ("caso.", "metrica.", "linea_base.")


def revisar(p: Proyecto) -> dict[str, Any]:
    """Los ocho pasos con su evidencia, y el siguiente."""
    pasos = [
        _caso(p),
        _repositorio(p),
        _datos(p),
        _entrenamiento(p),
        _aprobacion(p),
        _despliegue(p),
        _monitoreo(p),
        _reentrenamiento(p),
    ]
    for numero, paso in enumerate(pasos, 1):
        paso["paso"] = numero
    pendiente = next((x for x in pasos if x["estado"] != HECHO), None)
    return {
        "caso": p.nombre,
        "tipo": p.tipo,
        "pasos": pasos,
        "siguiente": None
        if pendiente is None
        else {k: pendiente[k] for k in ("paso", "nombre", "siguiente", "skill")},
    }


def _paso(nombre: str, skill: str, estado: str, evidencia: str, siguiente: str = "") -> dict:
    return {
        "nombre": nombre,
        "estado": estado,
        "evidencia": evidencia,
        "siguiente": siguiente,
        "skill": skill,
    }


def _caso(p: Proyecto) -> dict:
    nombre, skill = "Definir el caso y la métrica", "ml-definir-caso"
    errores = [x for x in config.revisar(p) if x.gravedad == "error"]
    propios = [x for x in errores if x.donde.startswith(_DEL_CASO)]
    if propios:
        falta = ", ".join(x.donde for x in propios[:4])
        return _paso(
            nombre, skill, FALTA, f"proyecto.yaml: falta {falta}", "Completa el caso: mlsas caso"
        )
    m = p.metrica
    evidencia = (
        f"{m.principal.upper()}, aceptable {metricas.texto(m.principal, m.aceptable)}, "
        f"línea base '{p.linea_base.metodo}'"
    )
    if errores:
        falta = ", ".join(x.donde for x in errores[:4])
        return _paso(nombre, skill, EN_CURSO, f"{evidencia}; falta {falta}", "mlsas caso")
    return _paso(nombre, skill, HECHO, evidencia)


def _repositorio(p: Proyecto) -> dict:
    nombre, skill = "Repositorio y reglas del proyecto", "ml-preparar-proyecto"
    reglas = (p.raiz / "AGENTS.md").is_file()
    git = any((x / ".git").exists() for x in (p.raiz, *p.raiz.parents))
    if reglas and git:
        return _paso(nombre, skill, HECHO, "git y AGENTS.md")
    falta = [t for t, hay in (("git (git init)", git), ("AGENTS.md", reglas)) if not hay]
    return _paso(nombre, skill, EN_CURSO, f"falta {' y '.join(falta)}", f"Crea {falta[0]}")


def _datos(p: Proyecto) -> dict:
    nombre, skill = "Conectar los datos de SAS", "ml-conectar-sas"
    extraidos = {c: datos.cortes_disponibles(p, c) for c in p.sas.conjuntos}
    if extraidos and all(extraidos.values()):
        texto = "; ".join(f"{c}: {len(x)} corte(s), último {x[-1]}" for c, x in extraidos.items())
        return _paso(nombre, skill, HECHO, texto)
    programas = sorted(p.ruta("sas").glob("*/*.sas")) if p.ruta("sas").is_dir() else []
    fichas = list(p.ruta("catalogo", "tablas").glob("*.md"))
    if programas:
        return _paso(
            nombre,
            "ml-extraer-datos",
            EN_CURSO,
            f"{len(programas)} programa(s) SAS, sin datos extraídos",
            "Extrae los datos: mlsas extraer",
        )
    if fichas:
        return _paso(
            nombre,
            "ml-extraer-datos",
            EN_CURSO,
            f"{len(fichas)} tabla(s) documentada(s)",
            "Escribe los programas de sas/",
        )
    return _paso(nombre, skill, FALTA, "sin programas SAS ni datos", "Prueba: mlsas diagnostico")


def _json_reciente(p: Proyecto, tipo: str, archivo: str) -> tuple[Path, dict] | None:
    rutas = sorted(p.ruta("reportes", tipo).glob(f"*/{archivo}"))
    return (rutas[-1], json.loads(rutas[-1].read_text(encoding="utf-8"))) if rutas else None


def _entrenamiento(p: Proyecto) -> dict:
    nombre, skill = "Entrenar y comparar modelos", "ml-entrenar"
    ultimo = _json_reciente(p, "entrenamiento", "resultados.json")
    if ultimo is None:
        if campeon.leer(p):
            return _paso(nombre, skill, HECHO, "hay un modelo aprobado (entrenado en otro equipo)")
        return _paso(nombre, skill, FALTA, "sin entrenamientos", "Entrena: mlsas entrenar")
    r = ultimo[1]
    principal = r["metrica"]["principal"]
    evidencia = (
        f"{r['version']}: {r['ganador']}, {principal.upper()} "
        f"{metricas.texto(principal, r['prueba'].get(principal))} "
        f"({'cumple' if r['veredicto'] == 'apto' else 'no cumple'})"
    )
    if r["veredicto"] == "apto" or campeon.leer(p):
        return _paso(nombre, skill, HECHO, evidencia)
    return _paso(nombre, skill, EN_CURSO, evidencia, "Mejora las variables y entrena otra vez")


def _aprobacion(p: Proyecto) -> dict:
    nombre, skill = "Revisar, aprobar y registrar", "ml-revisar-registrar"
    try:
        ficha = campeon.leer(p)
    except ErrorMLSAS as error:
        return _paso(nombre, skill, EN_CURSO, error.mensaje, error.que_hacer)
    if ficha is None:
        return _paso(
            nombre, skill, FALTA, "sin modelo aprobado", "Propón uno: mlsas proponer VERSION"
        )
    aprobacion = ficha.get("aprobacion") or {}
    if not aprobacion.get("por") and rama_actual(p).startswith(PREFIJO_RAMA):
        return _paso(
            nombre, skill, EN_CURSO, f"{ficha['version']} propuesto, sin aprobar", "Aprueba el PR"
        )
    quien = aprobacion.get("por") or aprobacion.get("medio") or "sin constancia"
    return _paso(nombre, skill, HECHO, f"{ficha['version']}, aprobó: {quien}")


def _despliegue(p: Proyecto) -> dict:
    nombre, skill = "Desplegar la corrida periódica", "ml-desplegar"
    preparados = [
        x.name for x in sorted(p.ruta("despliegue").glob("*")) if x.is_dir() and any(x.iterdir())
    ]
    preparados += [x.name for x in sorted(p.ruta(".github", "workflows").glob("*correr*"))]
    corrida = _json_reciente(p, "corridas", "corrida.json")
    if corrida:
        evidencia = f"última corrida: corte {corrida[1]['corte']} ({corrida[1]['estado']})"
        if preparados:
            return _paso(nombre, skill, HECHO, f"{evidencia}; {', '.join(preparados)}")
        return _paso(nombre, skill, EN_CURSO, evidencia, "Prográmala: mlsas desplegar")
    if preparados:
        return _paso(
            nombre, skill, EN_CURSO, f"preparado: {', '.join(preparados)}", "Pruébalo: mlsas correr"
        )
    return _paso(nombre, skill, FALTA, "sin corridas", "Pruébala: mlsas correr")


def _monitoreo(p: Proyecto) -> dict:
    nombre, skill = "Monitorear el modelo", "ml-monitorear"
    ultimo = _json_reciente(p, "monitoreo", "monitoreo.json")
    if ultimo is None:
        return _paso(nombre, skill, FALTA, "sin monitoreo", "Mira cómo va: mlsas monitorear")
    m = ultimo[1]
    return _paso(nombre, skill, HECHO, f"corte {m['corte']}: {m['estado'].replace('_', ' ')}")


def _reentrenamiento(p: Proyecto) -> dict:
    nombre, skill = "Reentrenar con aprobación", "ml-reentrenar"
    ultimo = _json_reciente(p, "monitoreo", "monitoreo.json")
    comparado = _json_reciente(p, "comparacion", "comparacion.json")
    pide = bool(ultimo and ultimo[1]["recomendacion"] == "reentrenar")
    if comparado and (ficha := campeon.leer(p)):
        c = comparado[1]
        if c["retador"]["version"] != ficha["version"] and c["recomendacion"] == "cambiar":
            return _paso(
                nombre,
                skill,
                EN_CURSO,
                f"{c['retador']['version']} mejora al actual y espera decisión",
                f"Muestra la evidencia y propón: mlsas proponer {c['retador']['version']}",
            )
    if pide:
        return _paso(
            nombre, skill, FALTA, "el monitoreo lo recomienda", "Reentrena: mlsas reentrenar"
        )
    return _paso(nombre, skill, HECHO, "no hace falta por ahora")
