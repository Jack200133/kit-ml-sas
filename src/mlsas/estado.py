"""En qué paso va el proyecto y qué sigue, mirando sólo lo que hay en disco.

Lo usan las personas (``mlsas estado``) y los agentes, que al empezar una conversación no
saben qué se hizo antes.
"""

from __future__ import annotations

import math
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import campeon, config, correr, datos, metricas, salida
from .config import Proyecto
from .errores import ErrorMLSAS
from .promocion import (
    PREFIJO_RAMA,
    como_aprobar,
    como_descartar,
    es_de_practica,
    estuvieron_en_uso,
    por_que_no_cumple,
    propuestas,
    rama_actual,
    tiene_servidor,
)
from .sas.sesion import practicando

HECHO, EN_CURSO, FALTA = "hecho", "en curso", "falta"
_COMO = {"atencion": "pide atención", "sin_evaluar": "todavía sin evaluar"}
# Un corte cerrado el viernes corre el lunes: antes de tres días no se puede hablar de atraso.
_DIAS_DE_GRACIA = 3
_DEL_CASO = ("caso.", "metrica.", "linea_base.")
COPIAR_ENV = "Copia .env.example con el nombre .env, escribe ahí tu conexión con tu editor"
DE_VERDAD = (
    "Esto es una práctica: lo de aquí no corre con tu SAS. Para usarlo de verdad, en tu proyecto "
    "(mlsas nuevo crea uno) pon tu conexión en .env, extrae, entrena y aprueba otra vez."
)


def revisar(p: Proyecto, hoy: date | None = None) -> dict[str, Any]:
    """Los ocho pasos con su evidencia, y el siguiente."""
    ficha = _campeon(p)
    usadas = _usadas(p, ficha)
    # La rama de una que ya se aprobó, aunque después se quitara, no espera aprobación.
    ramas = [v for v in _propuestas(p) if v not in usadas]
    entrenamiento = _entrenamiento(p, ficha, ramas)
    entrenado = entrenamiento["estado"] != FALTA
    pasos = [
        _caso(p, entrenado),
        _repositorio(p, entrenado),
        # Con un entrenamiento hecho, la base ya se comprobó y no hace falta volver a leerla.
        _datos(p, por_probar=not entrenado),
        entrenamiento,
        _aprobacion(p, ramas, usadas),
        _despliegue(p, ficha, hoy or date.today()),
        _monitoreo(p, ficha),
        _reentrenamiento(p, ficha, ramas, usadas),
    ]
    for numero, paso in enumerate(pasos, 1):
        paso["paso"] = numero
    pendientes = [x for x in pasos if x["estado"] != HECHO]
    pendiente = min(pendientes, key=lambda x: x["puede_esperar"], default=None)
    return {
        "caso": p.nombre,
        "tipo": p.tipo,
        "practica": practicando(),
        "pasos": pasos,
        "siguiente": None
        if pendiente is None
        else {k: pendiente[k] for k in ("paso", "nombre", "siguiente", "skill")},
    }


def _paso(
    nombre: str,
    skill: str,
    estado: str,
    evidencia: str,
    siguiente: str = "",
    puede_esperar: bool = False,
) -> dict:
    """``puede_esperar``: antes va cualquier otro pendiente, aunque sea de un paso posterior."""
    return {
        "nombre": nombre,
        "estado": estado,
        "evidencia": evidencia,
        "siguiente": siguiente,
        "puede_esperar": puede_esperar,
        "skill": skill,
    }


def _caso(p: Proyecto, entrenado: bool) -> dict:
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
    if marcados := config.provisionales(p):
        return _paso(
            nombre,
            skill,
            EN_CURSO,
            f"{evidencia}; provisional: {', '.join(marcados[:4])}",
            "Confírmalo con quien decide y quita la palabra PROVISIONAL",
            puede_esperar=entrenado,
        )
    return _paso(nombre, skill, HECHO, evidencia)


def _repositorio(p: Proyecto, entrenado: bool) -> dict:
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
    # Se puede trabajar sin git: no debe tapar una corrida que falló ni una alerta.
    evidencia = f"falta {' y '.join(falta)}"
    return _paso(nombre, skill, EN_CURSO, evidencia, siguiente, puede_esperar=entrenado)


def _datos(p: Proyecto, por_probar: bool) -> dict:
    nombre, skill = "Conectar los datos de SAS", "ml-conectar-sas"
    extraidos = {c: datos.cortes_disponibles(p, c) for c in p.sas.conjuntos}
    if extraidos and all(extraidos.values()):
        texto = "; ".join(f"{c}: {len(x)} corte(s), último {x[-1]}" for c, x in extraidos.items())
        cual = p.sas.entrenamiento if p.sas.entrenamiento in extraidos else next(iter(extraidos))
        ficha = salida.leer_json(p.carpeta_datos(cual, extraidos[cual][-1]) / "manifiesto.json")
        if (ficha or {}).get("metodo") == "simulado":
            texto += "; datos inventados"
            if not practicando():
                return _paso(
                    nombre,
                    "ml-extraer-datos",
                    EN_CURSO,
                    texto,
                    "Son de práctica: extrae con tu SAS (mlsas extraer)",
                )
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
    aparte = "; falta .env con tu conexión" if (sin_conexion := _sin_conexion(p)) else ""
    conectar = f"{COPIAR_ENV} y prueba: mlsas diagnostico"
    if programas:
        return _paso(
            nombre,
            skill if sin_conexion else "ml-extraer-datos",
            EN_CURSO,
            f"{len(programas)} programa(s) SAS, sin datos extraídos{aparte}",
            conectar if sin_conexion else "Extrae los datos: mlsas extraer",
        )
    if fichas:
        return _paso(
            nombre,
            "ml-extraer-datos",
            EN_CURSO,
            f"{len(fichas)} tabla(s) documentada(s){aparte}",
            "Escribe los programas de sas/",
        )
    siguiente = conectar if sin_conexion else "Prueba: mlsas diagnostico"
    return _paso(nombre, skill, FALTA, f"sin programas SAS ni datos{aparte}", siguiente)


def _sin_conexion(p: Proyecto) -> bool:
    """¿Nadie ha escrito a qué SAS conectarse? Un servidor puede darlo sin archivo ``.env``."""
    dado = any(os.environ.get(x, "").strip() for x in ("SAS_HOST", "SAS_CFGFILE"))
    return not (dado or practicando() or p.ruta(".env").is_file())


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
    """Reportes de un tipo, del más nuevo al más viejo.

    No cuentan los dañados ni, con un SAS de verdad, los que se hicieron para practicar.
    """
    fichas, practica = [], practicando()
    for ruta in sorted(p.ruta("reportes", tipo).glob(f"*/{archivo}"), reverse=True):
        ficha = salida.leer_json(ruta)
        if ficha and all(c in ficha for c in claves) and (practica or not _inventado(ficha)):
            fichas.append(ficha | {"carpeta": ruta.parent})
    return fichas


def _inventado(ficha: dict[str, Any]) -> bool:
    de_los_datos = ficha.get("datos")
    if isinstance(de_los_datos, dict) and de_los_datos.get("simulados"):
        return True
    return bool(ficha.get("datos_simulados"))


def _reciente(p: Proyecto, tipo: str, archivo: str, *claves: str) -> dict | None:
    return next(iter(_recientes(p, tipo, archivo, claves)), None)


def _campeon(p: Proyecto) -> dict[str, Any] | None:
    """El modelo aprobado que sirve con los datos de hoy. Si no hay, el paso 5 dice por qué."""
    try:
        ficha = campeon.leer(p)
    except Exception:
        return None
    return ficha if ficha and _sirve(ficha) else None


def _sirve(ficha: dict[str, Any]) -> bool:
    return practicando() or not ficha.get("datos_simulados")


def _propuestas(p: Proyecto) -> list[str]:
    """Las que esperan aprobación. Con un SAS de verdad, las de práctica ya no se pueden aprobar."""
    try:
        todas = propuestas(p)
        return todas if practicando() else [v for v in todas if not es_de_practica(p, v)]
    except ErrorMLSAS:  # git no abre la carpeta: si hace falta saberlo, lo dice el paso 5
        return []


def _usadas(p: Proyecto, ficha: dict[str, Any] | None) -> set[str]:
    try:
        return estuvieron_en_uso(p, ficha)
    except ErrorMLSAS:  # igual que en _propuestas
        return set()


def _no_cumple(p: Proyecto, r: dict[str, Any]) -> str:
    """Por qué un entrenamiento (``resultados.json``) no cumple lo que hoy pide proyecto.yaml."""
    principal = r["metrica"]["principal"]
    de_base = (r.get("linea_base") or {}).get("prueba") or {}
    medido = {
        "nombre": principal,
        "valor": r["prueba"].get(principal),
        "linea_base": de_base.get(principal),
    }
    return por_que_no_cumple(p, {"veredicto": r["veredicto"], "metrica": medido}, r)


def _pero(p: Proyecto, version: str, veredicto: str | None = None) -> str:
    """Lo que quien aprueba debe saber antes de decidir; ``veredicto``, por si aquí no está."""
    ficha = campeon.ficha_candidato(p, version)
    if not ficha:
        return ", pero no cumple lo acordado" if veredicto == "no_apto" else ""
    por_que = por_que_no_cumple(p, ficha)
    return f", pero no cumple lo acordado: {por_que}" if por_que else ""


def _revisar_propuesta(p: Proyecto, version: str) -> str:
    descartar = como_descartar(p, version)
    if not tiene_servidor(p):
        return (
            f"Falta que una persona la apruebe: que lea .mlsas/propuestas/{version}.md y, si está "
            f"de acuerdo, corra en su terminal: {como_aprobar(p, version)}   Si se descarta: "
            f"{descartar}"
        )
    return (
        f"Falta que una persona la apruebe: revisen el pull request de la rama {PREFIJO_RAMA}"
        f"{version}. Si ya lo unieron, trae el cambio con git pull. Si se descartó, borra la "
        f"rama: {descartar}   (si ya no está en GitHub: git fetch --prune)"
    )


def _comparaciones(p: Proyecto, ficha: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Las hechas contra el modelo que hoy está en uso, de la más nueva a la más vieja."""
    claves = ("campeon", "retador", "recomendacion")
    return [
        c
        for c in (_recientes(p, "comparacion", "comparacion.json", claves) if ficha else [])
        if c["campeon"].get("version") == ficha["version"] and c["retador"].get("version")
    ]


def _es_de_otro(m: dict[str, Any], ficha: dict[str, Any] | None) -> bool:
    """¿El monitoreo midió un modelo que ya no es el que está en uso?"""
    medido = (m.get("campeon") or {}).get("version")
    return ficha is None or bool(medido and medido != ficha["version"])


def _atendida(p: Proyecto, m: dict[str, Any], ficha: dict[str, Any] | None) -> bool:
    """¿Ya se hizo lo que pidió ese monitoreo? Se cambió de modelo, o se intentó con esos datos."""
    if _es_de_otro(m, ficha):
        return True
    hechas = _comparaciones(p, ficha)
    return bool(hechas and str(hechas[0].get("corte") or "") >= str(m["corte"]))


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
        hay = (
            "sólo de práctica" if any(p.ruta("reportes", "entrenamiento").glob("*")) else "ninguno"
        )
        return _paso(nombre, skill, FALTA, f"entrenamientos: {hay}", "Entrena: mlsas entrenar")
    principal, no_cumple = r["metrica"]["principal"], _no_cumple(p, r)
    evidencia = (
        f"{r['version']}: {r['ganador']}, {principal.upper()} "
        f"{metricas.texto(principal, r['prueba'].get(principal))} "
        f"({'no cumple' if no_cumple else 'cumple'})"
    )
    if no_cumple:
        evidencia += f": {no_cumple}"
    if _inventado(r):
        evidencia += "; con datos inventados"
    # Quien aprueba puede decidir usar uno que no cumple: si ya se propuso, no hay que rehacerlo.
    if not no_cumple or ficha or r["version"] in ramas:
        return _paso(nombre, skill, HECHO, evidencia)
    otro, por_que = _otro_mejor(p)
    if otro:
        evidencia += f"; con los mismos datos, {otro} sí cumple y {por_que}"
        return _paso(nombre, skill, HECHO, evidencia)
    return _paso(nombre, skill, EN_CURSO, evidencia, "Mejora las variables y entrena otra vez")


def _aprobacion(p: Proyecto, ramas: list[str], usadas: set[str]) -> dict:
    nombre, skill = "Revisar, aprobar y registrar", "ml-revisar-registrar"
    try:
        ficha = campeon.leer(p)
    except ErrorMLSAS as error:
        return _paso(nombre, skill, EN_CURSO, error.mensaje, error.que_hacer)
    except Exception:
        return _paso(
            nombre, skill, EN_CURSO, f"{campeon.ARCHIVO} está dañado", "Recupéralo con git"
        )
    if ficha is None or not _sirve(ficha):
        if ramas:
            return _paso(
                nombre,
                skill,
                EN_CURSO,
                f"{ramas[0]} propuesto, sin aprobar{_pero(p, ramas[0])}",
                _revisar_propuesta(p, ramas[0]),
            )
        evidencia = (
            f"{ficha['version']} se entrenó con datos inventados: no sirve con tu SAS"
            if ficha
            else "sin modelo aprobado"
        )
        return _paso(nombre, skill, FALTA, evidencia, _cual_proponer(p, usadas))
    if practicando() and ficha.get("datos_simulados") is False:
        return _paso(
            nombre,
            skill,
            EN_CURSO,
            f"{ficha['version']} aprendió de tu SAS, y estos datos son los de práctica",
            "Revisa SAS_METODO en .env: vale 'simulado'",
        )
    aprobacion = ficha.get("aprobacion") or {}
    if not aprobacion.get("por") and rama_actual(p).startswith(PREFIJO_RAMA):
        siguiente = (
            "Aprueba el pull request"
            if tiene_servidor(p)
            else "Estás parado en la propuesta. Vuelve a la rama principal (git switch main) y "
            "repite mlsas estado: ahí dice cómo aprobarla"
        )
        return _paso(
            nombre, skill, EN_CURSO, f"{ficha['version']} propuesto, sin aprobar", siguiente
        )
    quien = aprobacion.get("por") or aprobacion.get("medio") or "sin constancia"
    inventados = "; con datos inventados" if ficha.get("datos_simulados") else ""
    return _paso(nombre, skill, HECHO, f"{ficha['version']}, aprobó: {quien}{inventados}")


def _cual_proponer(p: Proyecto, usadas: set[str]) -> str:
    claves = ("version", "metrica", "prueba", "veredicto")
    r = _reciente(p, "entrenamiento", "resultados.json", *claves)
    otro, por_que = _otro_mejor(p)
    version, aviso = "VERSION", ""
    if r and not _no_cumple(p, r):
        version = r["version"]
        if otro:
            aviso = f". Ojo: es el último, no el mejor. Con los mismos datos, {otro} {por_que}"
    elif otro:
        version = otro
        aviso = f". No es el último, que no cumple; con los mismos datos, éste {por_que}"
    if version in usadas:
        aviso += ". Ojo: ya estuvo en uso y se quitó; averigua por qué antes de proponerlo"
    return (
        "Si quien aprueba está de acuerdo con el reporte, propónlo: mlsas proponer "
        f"{version}{aviso}"
    )


def _otro_mejor(p: Proyecto) -> tuple[str, str]:
    """El último entrenamiento puede ser una prueba que se descartó: dice si otro salió mejor.

    Sólo compara los que usaron los mismos datos, y en validación: elegir por la prueba sería
    quedarse con el que tuvo suerte. Devuelve la versión y por qué, o dos textos vacíos.
    """
    claves = ("version", "metrica", "ganador", "candidatos", "datos", "veredicto", "prueba")
    todos = _recientes(p, "entrenamiento", "resultados.json", claves)
    if not todos:
        return "", ""
    principal = todos[0]["metrica"]["principal"]

    def valor(r: dict) -> float:
        suyo = next((c for c in r["candidatos"] if c["nombre"] == r["ganador"]), {})
        medido = (suyo.get("validacion") or {}).get(principal)
        return math.nan if medido is None else float(medido)

    mejor = todos[0]
    for r in todos[1:]:
        comparable = r["datos"].get("sha256") == mejor["datos"].get("sha256")
        if (
            comparable
            and not _no_cumple(p, r)
            and metricas.es_mejor(principal, valor(r), valor(mejor))
        ):
            mejor = r
    if mejor is todos[0]:
        return "", ""
    return mejor["version"], (
        f"salió mejor en validación ({metricas.texto(principal, valor(mejor))} contra "
        f"{metricas.texto(principal, valor(todos[0]))})"
    )


def _posterior(p: Proyecto, corte: str, hoy: date) -> bool:
    try:
        return p.periodo(corte) > correr.corte_actual(p, hoy)
    except ErrorMLSAS:
        return False


def _despliegue(p: Proyecto, ficha: dict[str, Any] | None, hoy: date) -> dict:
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
    ultima = corridas[0] if corridas else {"estado": ""}
    marca = correr.llamada(p)
    cuando = str(marca.get("cuando", ""))[:16].replace("T", " ")
    # Una corrida que falló a la mitad deja la marca y su ficha; la ficha se escribe después.
    escrita = str(ultima.get("cuando") or ultima.get("inicio") or "")
    sin_ficha = ultima["estado"] in ("", *correr.TERMINADAS) or marca.get("cuando", "") > escrita
    if marca.get("error") and sin_ficha:
        # Falló antes de abrir la corrida del corte: sin esto parecería que la anterior fue ésta.
        motivo = str(marca["error"]).partition("\n")[0]
        return _paso(
            nombre,
            "ml-monitorear",
            EN_CURSO,
            f"la corrida programada del {cuando} falló antes de empezar: {motivo}",
            "Corrígelo y repite: mlsas correr",
        )
    if not corridas:
        if preparados:
            evidencia = f"preparado: {', '.join(preparados)}"
            return _paso(nombre, skill, EN_CURSO, evidencia, "Pruébalo: mlsas correr")
        return _paso(nombre, skill, FALTA, "sin corridas", "Pruébala: mlsas correr")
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
    if ficha and ultima.get("modelo") not in (None, ficha["version"]):
        evidencia += f", con el modelo {ultima['modelo']}, que ya no está en uso"
    if not preparados:
        # Programarla puede esperar a que se entienda una alerta o se apruebe un modelo.
        return _paso(
            nombre,
            skill,
            EN_CURSO,
            evidencia,
            "Prográmala: mlsas desplegar. Si ya corre en otro equipo, compruébalo allá",
            puede_esperar=True,
        )
    try:
        ultimo = p.periodo(ultima["corte"])
        esperado = correr.corte_actual(p, hoy - timedelta(days=_DIAS_DE_GRACIA))
        atrasada = ultimo < esperado
    except ErrorMLSAS:  # proyecto.yaml sin frecuencia, o cambiada: eso ya lo dice el paso 1
        atrasada = False
    if atrasada and not cuando:  # nunca corrió sola aquí: no se puede decir que se detuvo
        evidencia += f"; en este equipo falta la del corte {esperado}"
    elif atrasada:
        # Un programador de tareas apagado no avisa a nadie: sólo se nota porque faltan cortes.
        return _paso(
            nombre,
            skill,
            EN_CURSO,
            f"{evidencia}; en este equipo falta la del corte {esperado}",
            f"La corrida programada parece detenida ({', '.join(preparados)}): revisa que esté "
            "activa. Si corre en otro equipo, míralo allá",
        )
    evidencia += f"; {', '.join(preparados)}"
    if not cuando:
        return _paso(
            nombre,
            skill,
            EN_CURSO,
            f"{evidencia}, pero aquí nunca ha corrido sola",
            "Activa el horario y, después de esa hora, repite mlsas estado. Si corre en otro "
            "equipo o en Posit Connect, compruébalo allá",
            puede_esperar=True,
        )
    return _paso(nombre, skill, HECHO, f"{evidencia}, sola el {cuando}")


def _sin_vigilar(
    p: Proyecto, m: dict[str, Any] | None, ficha: dict[str, Any]
) -> dict[str, Any] | None:
    """La última corrida terminada, si no se pudo monitorear y nadie lo ha hecho después."""
    hechas = _recientes(p, "corridas", correr.ARCHIVO, ("corte", "estado", "modelo"))
    c = next((x for x in hechas if x["estado"] in correr.TERMINADAS), None)
    if c is None or c.get("monitoreo", c) is not None or c["modelo"] != ficha["version"]:
        return None
    if m is None or str(m["corte"]) < str(c["corte"]):
        return c
    # Del mismo corte puede haber uno de una corrida anterior, o uno hecho a mano después.
    escrito = datetime.fromtimestamp((m["carpeta"] / "monitoreo.json").stat().st_mtime)
    viejo = escrito.isoformat(timespec="seconds") < str(c.get("inicio") or "")
    return c if m["corte"] == c["corte"] and viejo else None


def _monitoreo(p: Proyecto, ficha: dict[str, Any] | None) -> dict:
    nombre, skill = "Monitorear el modelo", "ml-monitorear"
    m = _reciente(p, "monitoreo", "monitoreo.json", "corte", "estado")
    if ficha and (c := _sin_vigilar(p, m, ficha)):
        avisos = (str(a).partition("\n")[0] for a in c.get("avisos") or [])
        motivo = next((a for a in avisos if "monitorear" in a), "No se pudo monitorear")
        return _paso(
            nombre,
            skill,
            EN_CURSO,
            f"corte {c['corte']} sin monitoreo. {motivo}",
            f"Mira qué pasó: mlsas monitorear --corte {c['corte']}",
        )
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


def _reentrenamiento(
    p: Proyecto, ficha: dict[str, Any] | None, ramas: list[str], usadas: set[str]
) -> dict:
    nombre, skill = "Reentrenar con aprobación", "ml-reentrenar"
    if ficha is None:
        return _paso(
            nombre,
            skill,
            FALTA,
            "todavía no hay un modelo que reentrenar",
            "Primero aprueben uno (paso 5)",
        )
    hechas = _comparaciones(p, ficha)
    if espera := _espera_decision(p, ficha, ramas, usadas, hechas):
        return _paso(nombre, skill, EN_CURSO, *espera)
    m = _reciente(p, "monitoreo", "monitoreo.json", "corte", "recomendacion")
    if m and not _atendida(p, m, ficha):
        if m["recomendacion"] == "reentrenar":
            return _paso(
                nombre, skill, FALTA, "el monitoreo lo recomienda", "Reentrena: mlsas reentrenar"
            )
        if m["recomendacion"] == "revisar_datos":
            return _paso(nombre, skill, HECHO, "por ahora no: primero hay que revisar los datos")
    if not hechas:
        return _paso(nombre, skill, HECHO, "no hace falta por ahora")
    version = hechas[0]["retador"]["version"]
    if version not in usadas:
        return _paso(nombre, skill, HECHO, f"se intentó con {version} y sigue el actual")
    motivo = (ficha.get("aprobacion") or {}).get("motivo")
    por_que = f": {motivo}" if motivo and ficha.get("anterior") == version else ""
    return _paso(nombre, skill, HECHO, f"{version} ya estuvo en uso y se quitó{por_que}")


def _espera_decision(
    p: Proyecto,
    ficha: dict[str, Any],
    ramas: list[str],
    usadas: set[str],
    hechas: list[dict[str, Any]],
) -> tuple[str, str] | None:
    """El candidato que espera algo de una persona: la evidencia y qué sigue."""
    comparadas = {c["retador"]["version"]: c for c in hechas}
    # Primero lo ya propuesto, aunque lo propusiera otra persona y aquí no haya con qué compararlo.
    # Una rama más vieja que el modelo en uso quedó atrás: compitió con el que había antes.
    for version in ramas:
        c = comparadas.get(version)
        if c is None and version < ficha["version"]:
            continue
        if c is None and campeon.ficha_candidato(p, version):
            return (
                f"{version} propuesto para cambiar al actual, sin comparar con él",
                f"Compáralo: mlsas comparar {version}",
            )
        pero = _pero(p, version, c and c["retador"].get("veredicto"))
        return (
            f"{version} propuesto para cambiar al actual, sin aprobar{pero}",
            _revisar_propuesta(p, version),
        )
    for c in hechas:
        version = c["retador"]["version"]
        # Un intento con datos más nuevos deja atrás a los anteriores que nadie propuso.
        if version in usadas or str(c.get("corte") or "9") < str(hechas[0].get("corte") or ""):
            continue
        pero = _pero(p, version, c["retador"].get("veredicto"))
        if c["recomendacion"] == "cambiar":
            motivo = ' --motivo "..."' if pero else ""
            return (
                f"{version} mejora al actual y espera decisión{pero}",
                f"Muestra la evidencia y propón: mlsas proponer {version}{motivo}",
            )
        if c["recomendacion"] == campeon.SIN_COMPARACION:
            return (
                f"{version} no se pudo comparar con el actual{pero}",
                "Quien aprueba decide con el reporte de entrenamiento y escribe por qué: "
                f'mlsas proponer {version} --motivo "..."',
            )
    if version := _sin_comparar(p, ficha, usadas | set(comparadas)):
        return (
            f"{version} cumple lo acordado, pero falta compararlo con el actual",
            f"Compáralo: mlsas comparar {version}",
        )
    return None


def _sin_comparar(p: Proyecto, ficha: dict[str, Any], vistas: set[str]) -> str:
    """El candidato más nuevo que cumple, si es posterior a todo lo que ya se comparó o usó."""
    claves = ("version", "metrica", "prueba", "veredicto")
    for r in _recientes(p, "entrenamiento", "resultados.json", claves):
        if r["version"] in vistas or r["version"] < ficha["version"]:
            return ""
        if not _no_cumple(p, r) and campeon.ficha_candidato(p, r["version"]):
            return r["version"]
    return ""
