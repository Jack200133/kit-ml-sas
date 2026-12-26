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
from .promocion import PREFIJO_RAMA, propuestas, rama_actual

HECHO, EN_CURSO, FALTA = "hecho", "en curso", "falta"
_PROGRAMAR = "Prográmala: mlsas desplegar"
_COMO = {"atencion": "pide atención", "sin_evaluar": "todavía sin evaluar"}
# Un corte cerrado el viernes corre el lunes: antes de tres días no se puede hablar de atraso.
_DIAS_DE_GRACIA = 3
_DEL_CASO = ("caso.", "metrica.", "linea_base.")


def revisar(p: Proyecto, hoy: date | None = None) -> dict[str, Any]:
    """Los ocho pasos con su evidencia, y el siguiente."""
    ficha, ramas = _campeon(p), _propuestas(p)
    entrenamiento = _entrenamiento(p, ficha, ramas)
    pasos = [
        _caso(p),
        _repositorio(p),
        # Con un entrenamiento hecho, la base ya se comprobó y no hace falta volver a leerla.
        _datos(p, por_probar=entrenamiento["estado"] == FALTA),
        entrenamiento,
        _aprobacion(p, ramas),
        _despliegue(p, hoy or date.today()),
        _monitoreo(p, ficha),
        _reentrenamiento(p, ficha, ramas),
    ]
    for numero, paso in enumerate(pasos, 1):
        paso["paso"] = numero
    pendientes = [x for x in pasos if x["estado"] != HECHO]
    # Programar la corrida puede esperar a que se entienda una alerta o se apruebe un modelo.
    pendiente = min(pendientes, key=lambda x: x["siguiente"] == _PROGRAMAR, default=None)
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
    falta = [t for t, hay in (("git", git), ("AGENTS.md", reglas)) if not hay]
    siguiente = (
        "Escribe las reglas del proyecto en AGENTS.md"
        if git
        else "Crea el repositorio con git init y haz el primer commit"
    )
    return _paso(nombre, skill, EN_CURSO, f"falta {' y '.join(falta)}", siguiente)


def _datos(p: Proyecto, por_probar: bool) -> dict:
    nombre, skill = "Conectar los datos de SAS", "ml-conectar-sas"
    extraidos = {c: datos.cortes_disponibles(p, c) for c in p.sas.conjuntos}
    if extraidos and all(extraidos.values()):
        texto = "; ".join(f"{c}: {len(x)} corte(s), último {x[-1]}" for c, x in extraidos.items())
        problema = _no_sirve(p) if por_probar else ""
        if problema:
            return _paso(
                nombre,
                "ml-extraer-datos",
                EN_CURSO,
                f"{texto}; no se puede usar así: {problema}",
                "Mira qué corregir: mlsas datos validar",
            )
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


def _no_sirve(p: Proyecto) -> str:
    """Por qué no se puede entrenar con la última base, igual que ``mlsas datos validar``."""
    if salida.hay_errores(config.revisar(p)):
        return ""  # primero hay que completar proyecto.yaml, y eso ya lo dice el paso 1
    try:
        base = datos.cargar(p, p.sas.entrenamiento)
        hallazgos = datos.validar(p.datos, base.df, p.tipo, base.corte)
    except ErrorMLSAS as error:
        return error.mensaje.partition("\n")[0]
    return next((f"{x.donde}: {x.mensaje}" for x in hallazgos if x.gravedad == "error"), "")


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


def _propuestas(p: Proyecto) -> list[str]:
    try:
        return propuestas(p)
    except ErrorMLSAS:  # git no abre la carpeta: si hace falta saberlo, lo dice el paso 5
        return []


def _revisar_propuesta(version: str) -> str:
    rama = f"{PREFIJO_RAMA}{version}"
    return (
        f"Falta que una persona la apruebe: revisen el pull request de la rama {rama}. Si ya lo "
        f"unieron, trae el cambio con git pull; si se descartó, bórrala: git branch -D {rama}"
    )


def _comparacion(p: Proyecto, ficha: dict[str, Any] | None) -> dict[str, Any] | None:
    """La última comparación hecha contra el modelo que hoy está en uso."""
    claves = ("campeon", "retador", "recomendacion")
    for c in _recientes(p, "comparacion", "comparacion.json", claves) if ficha else []:
        if c["campeon"].get("version") == ficha["version"] and c["retador"].get("version"):
            return c
    return None


def _es_de_otro(m: dict[str, Any], ficha: dict[str, Any] | None) -> bool:
    """¿El monitoreo midió un modelo que ya no es el que está en uso?"""
    medido = (m.get("campeon") or {}).get("version")
    return ficha is None or bool(medido and medido != ficha["version"])


def _atendida(p: Proyecto, m: dict[str, Any], ficha: dict[str, Any] | None) -> bool:
    """¿Ya se hizo lo que pidió ese monitoreo? Se cambió de modelo, o se intentó con esos datos."""
    if _es_de_otro(m, ficha):
        return True
    c = _comparacion(p, ficha)
    return bool(c and str(c.get("corte") or "") >= str(m["corte"]))


def _donde(p: Proyecto, carpeta: Path) -> str:
    """Ruta para mostrar: corta si está dentro del proyecto."""
    dentro = carpeta.relative_to(p.raiz) if carpeta.is_relative_to(p.raiz) else carpeta
    return dentro.as_posix()


def _entrenamiento(p: Proyecto, ficha: dict[str, Any] | None, ramas: list[str]) -> dict:
    nombre, skill = "Entrenar y comparar modelos", "ml-entrenar"
    r = _reciente(
        p, "entrenamiento", "resultados.json",
        "version", "metrica", "ganador", "prueba", "veredicto",
    )  # fmt: skip
    if r is None:
        if ficha:
            return _paso(nombre, skill, HECHO, "hay un modelo aprobado (entrenado en otro equipo)")
        return _paso(nombre, skill, FALTA, "sin entrenamientos", "Entrena: mlsas entrenar")
    principal = r["metrica"]["principal"]
    evidencia = (
        f"{r['version']}: {r['ganador']}, {principal.upper()} "
        f"{metricas.texto(principal, r['prueba'].get(principal))} "
        f"({'cumple' if r['veredicto'] == 'apto' else 'no cumple'})"
    )
    # Quien aprueba puede decidir usar uno que no cumple: si ya se propuso, no hay que rehacerlo.
    if r["veredicto"] == "apto" or ficha or r["version"] in ramas:
        return _paso(nombre, skill, HECHO, evidencia)
    return _paso(nombre, skill, EN_CURSO, evidencia, "Mejora las variables y entrena otra vez")


def _aprobacion(p: Proyecto, ramas: list[str]) -> dict:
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
        if ramas:
            return _paso(
                nombre,
                skill,
                EN_CURSO,
                f"{ramas[0]} propuesto, sin aprobar",
                _revisar_propuesta(ramas[0]),
            )
        r = _reciente(p, "entrenamiento", "resultados.json", "version", "veredicto") or {}
        version = r["version"] if r.get("veredicto") == "apto" else "VERSION"
        return _paso(
            nombre,
            skill,
            FALTA,
            "sin modelo aprobado",
            f"Si quien aprueba está de acuerdo con el reporte, propónlo: mlsas proponer {version}",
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
    como = _COMO.get(ultima["estado"], ultima["estado"])
    evidencia = f"última corrida: corte {ultima['corte']} ({como})"
    if not preparados:
        return _paso(nombre, skill, EN_CURSO, evidencia, _PROGRAMAR)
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


def _monitoreo(p: Proyecto, ficha: dict[str, Any] | None) -> dict:
    nombre, skill = "Monitorear el modelo", "ml-monitorear"
    m = _reciente(p, "monitoreo", "monitoreo.json", "corte", "estado")
    if m is None:
        return _paso(nombre, skill, FALTA, "sin monitoreo", "Mira cómo va: mlsas monitorear")
    reporte = f"{_donde(p, m['carpeta'])}/resumen.md"
    como = _COMO.get(m["estado"], m["estado"])
    if _es_de_otro(m, ficha):
        como += " (medido con el modelo anterior)"
    evidencia = f"corte {m['corte']}: {como}; {reporte}"
    if m["estado"] != "atencion" or _atendida(p, m, ficha):
        return _paso(nombre, skill, HECHO, evidencia)
    que_hacer = m.get("recomendacion_texto") or "Decide con él qué hacer."
    return _paso(nombre, skill, EN_CURSO, evidencia, f"Lee {reporte}. {que_hacer}")


def _reentrenamiento(p: Proyecto, ficha: dict[str, Any] | None, ramas: list[str]) -> dict:
    nombre, skill = "Reentrenar con aprobación", "ml-reentrenar"
    if ficha is None:
        return _paso(
            nombre,
            skill,
            FALTA,
            "todavía no hay un modelo que reentrenar",
            "Primero aprueben uno (paso 5)",
        )
    c = _comparacion(p, ficha)
    if c:
        version = c["retador"]["version"]
        if version in ramas:
            return _paso(
                nombre,
                skill,
                EN_CURSO,
                f"{version} propuesto para cambiar al actual, sin aprobar",
                _revisar_propuesta(version),
            )
        if c["recomendacion"] == "cambiar":
            return _paso(
                nombre,
                skill,
                EN_CURSO,
                f"{version} mejora al actual y espera decisión",
                f"Muestra la evidencia y propón: mlsas proponer {version}",
            )
        if c["recomendacion"] == campeon.SIN_COMPARACION:
            return _paso(
                nombre,
                skill,
                EN_CURSO,
                f"{version} no se pudo comparar con el actual",
                "Quien aprueba decide con el reporte de entrenamiento y escribe por qué: "
                f'mlsas proponer {version} --motivo "..."',
            )
    m = _reciente(p, "monitoreo", "monitoreo.json", "corte", "recomendacion")
    if m and m["recomendacion"] == "reentrenar" and not _atendida(p, m, ficha):
        return _paso(
            nombre, skill, FALTA, "el monitoreo lo recomienda", "Reentrena: mlsas reentrenar"
        )
    if c:
        return _paso(
            nombre, skill, HECHO, f"se intentó con {c['retador']['version']} y sigue el actual"
        )
    return _paso(nombre, skill, HECHO, "no hace falta por ahora")
