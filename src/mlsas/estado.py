"""En qué paso va el proyecto y qué sigue, mirando sólo lo que hay en disco.

Lo usan las personas (``mlsas estado``) y los agentes, que al empezar una conversación no
saben qué se hizo antes.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import campeon, config, correr, datos, metricas, salida
from .config import Proyecto
from .errores import ErrorMLSAS
from .promocion import PREFIJO_RAMA, rama_actual

HECHO, EN_CURSO, FALTA = "hecho", "en curso", "falta"
# Un corte cerrado el viernes corre el lunes: antes de tres días no se puede hablar de atraso.
_DIAS_DE_GRACIA = 3
_DEL_CASO = ("caso.", "metrica.", "linea_base.")


def revisar(p: Proyecto, hoy: date | None = None) -> dict[str, Any]:
    """Los ocho pasos con su evidencia, y el siguiente."""
    pasos = [
        _caso(p),
        _repositorio(p),
        _datos(p),
        _entrenamiento(p),
        _aprobacion(p),
        _despliegue(p, hoy or date.today()),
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


def _recientes(p: Proyecto, tipo: str, archivo: str, claves: tuple[str, ...]) -> list[dict]:
    """Reportes de un tipo, del más nuevo al más viejo. Los dañados no cuentan."""
    fichas = []
    for ruta in sorted(p.ruta("reportes", tipo).glob(f"*/{archivo}"), reverse=True):
        ficha = salida.leer_json(ruta)
        if ficha and all(c in ficha for c in claves):
            fichas.append(ficha | {"carpeta": ruta.parent})
    return fichas


def _reciente(p: Proyecto, tipo: str, archivo: str, *claves: str) -> dict | None:
    return next(iter(_recientes(p, tipo, archivo, claves)), None)


def _campeon(p: Proyecto) -> dict[str, Any] | None:
    """El modelo aprobado; si su ficha está dañada, lo dice el paso 5 y los demás siguen."""
    try:
        return campeon.leer(p)
    except Exception:
        return None


def _donde(p: Proyecto, carpeta: Path) -> str:
    """Ruta para mostrar: corta si está dentro del proyecto."""
    dentro = carpeta.relative_to(p.raiz) if carpeta.is_relative_to(p.raiz) else carpeta
    return dentro.as_posix()


def _entrenamiento(p: Proyecto) -> dict:
    nombre, skill = "Entrenar y comparar modelos", "ml-entrenar"
    r = _reciente(
        p, "entrenamiento", "resultados.json",
        "version", "metrica", "ganador", "prueba", "veredicto",
    )  # fmt: skip
    if r is None:
        if _campeon(p):
            return _paso(nombre, skill, HECHO, "hay un modelo aprobado (entrenado en otro equipo)")
        return _paso(nombre, skill, FALTA, "sin entrenamientos", "Entrena: mlsas entrenar")
    principal = r["metrica"]["principal"]
    evidencia = (
        f"{r['version']}: {r['ganador']}, {principal.upper()} "
        f"{metricas.texto(principal, r['prueba'].get(principal))} "
        f"({'cumple' if r['veredicto'] == 'apto' else 'no cumple'})"
    )
    if r["veredicto"] == "apto" or _campeon(p):
        return _paso(nombre, skill, HECHO, evidencia)
    return _paso(nombre, skill, EN_CURSO, evidencia, "Mejora las variables y entrena otra vez")


def _aprobacion(p: Proyecto) -> dict:
    nombre, skill = "Revisar, aprobar y registrar", "ml-revisar-registrar"
    try:
        ficha = campeon.leer(p)
    except ErrorMLSAS as error:
        return _paso(nombre, skill, EN_CURSO, error.mensaje, error.que_hacer)
    except Exception:
        return _paso(
            nombre, skill, EN_CURSO, f"{campeon.ARCHIVO} está dañado", "Recupéralo con git"
        )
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


def _posterior(p: Proyecto, corte: str, hoy: date) -> bool:
    try:
        return p.periodo(corte) > correr.corte_actual(p, hoy)
    except ErrorMLSAS:
        return False


def _despliegue(p: Proyecto, hoy: date) -> dict:
    nombre, skill = "Desplegar la corrida periódica", "ml-desplegar"
    preparados = [
        x.name for x in sorted(p.ruta("despliegue").glob("*")) if x.is_dir() and any(x.iterdir())
    ]
    preparados += [x.name for x in sorted(p.ruta(".github", "workflows").glob("*correr*"))]
    corridas = [
        x
        for x in _recientes(p, "corridas", correr.ARCHIVO, ("corte", "estado"))
        # Un corte que aún no cierra, pedido por prueba o por error, no dice nada de la tarea.
        if x["estado"] in correr.TERMINADAS or not _posterior(p, x["corte"], hoy)
    ]
    if not corridas:
        if preparados:
            evidencia = f"preparado: {', '.join(preparados)}"
            return _paso(nombre, skill, EN_CURSO, evidencia, "Pruébalo: mlsas correr")
        return _paso(nombre, skill, FALTA, "sin corridas", "Pruébala: mlsas correr")

    ultima = corridas[0]
    if ultima["estado"] == correr.EN_MARCHA:
        iba = ultima.get("paso", "?")
        return _paso(
            nombre,
            "ml-monitorear",
            EN_CURSO,
            f"el corte {ultima['corte']} empezó {ultima.get('inicio', '?')} y no ha terminado: "
            f"va en «{iba}»",
            "Si ya no está corriendo, se cortó ahí (límite de tiempo o equipo apagado). Repite: "
            "mlsas correr",
        )
    if ultima["estado"] not in correr.TERMINADAS:
        que = "todavía no se pudo correr" if ultima["estado"] == "pendiente" else "falló"
        motivo = str(ultima.get("error", "")).partition("\n")[0]
        return _paso(
            nombre,
            "ml-monitorear",
            EN_CURSO,
            f"el corte {ultima['corte']} {que}: {motivo}",
            f"Lee {_donde(p, ultima['carpeta'])}/resumen.md y repite: mlsas correr",
        )
    evidencia = f"última corrida: corte {ultima['corte']} ({ultima['estado']})"
    if not preparados:
        return _paso(nombre, skill, EN_CURSO, evidencia, "Prográmala: mlsas desplegar")
    try:
        ultimo = p.periodo(ultima["corte"])
        esperado = correr.corte_actual(p, hoy - timedelta(days=_DIAS_DE_GRACIA))
        atrasada = ultimo < esperado
    except ErrorMLSAS:  # proyecto.yaml sin frecuencia, o cambiada: eso ya lo dice el paso 1
        atrasada = False
    if atrasada:
        # Un programador de tareas apagado no avisa a nadie: sólo se nota porque faltan cortes.
        return _paso(
            nombre,
            skill,
            EN_CURSO,
            f"{evidencia}; en este equipo falta la del corte {esperado}",
            f"La corrida programada parece detenida ({', '.join(preparados)}): revisa que esté "
            "activa. Si corre en otro equipo, míralo allá",
        )
    return _paso(nombre, skill, HECHO, f"{evidencia}; {', '.join(preparados)}")


def _monitoreo(p: Proyecto) -> dict:
    nombre, skill = "Monitorear el modelo", "ml-monitorear"
    m = _reciente(p, "monitoreo", "monitoreo.json", "corte", "estado")
    if m is None:
        return _paso(nombre, skill, FALTA, "sin monitoreo", "Mira cómo va: mlsas monitorear")
    como = m["estado"].replace("_", " ")
    reporte = f"{_donde(p, m['carpeta'])}/resumen.md"
    return _paso(nombre, skill, HECHO, f"corte {m['corte']}: {como}; {reporte}")


def _reentrenamiento(p: Proyecto) -> dict:
    nombre, skill = "Reentrenar con aprobación", "ml-reentrenar"
    m = _reciente(p, "monitoreo", "monitoreo.json", "recomendacion")
    c = _reciente(p, "comparacion", "comparacion.json", "retador", "recomendacion")
    ficha = _campeon(p)
    if c and ficha:
        if c["retador"]["version"] != ficha["version"] and c["recomendacion"] == "cambiar":
            return _paso(
                nombre,
                skill,
                EN_CURSO,
                f"{c['retador']['version']} mejora al actual y espera decisión",
                f"Muestra la evidencia y propón: mlsas proponer {c['retador']['version']}",
            )
    if m and m["recomendacion"] == "reentrenar":
        return _paso(
            nombre, skill, FALTA, "el monitoreo lo recomienda", "Reentrena: mlsas reentrenar"
        )
    return _paso(nombre, skill, HECHO, "no hace falta por ahora")
