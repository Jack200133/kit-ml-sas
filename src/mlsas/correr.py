"""Paso 6: la corrida periódica completa, con un solo comando.

``mlsas correr`` hace lo mismo en una PC, en Docker, en Posit Connect o en GitHub Actions:
extrae, revisa, predice, publica, monitorea y avisa. Se puede repetir sin miedo: cada corte
escribe siempre en el mismo lugar y reemplaza lo anterior.

Nunca entrena ni cambia el modelo.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import (
    __version__,
    campeon,
    candado,
    config,
    metricas,
    monitoreo,
    notificar,
    prediccion,
    promocion,
    salida,
)
from .config import Proyecto
from .errores import DatosNoListos, ErrorMLSAS
from .periodos import Periodo

_DIAS_DE_RETRASO = 2


def corte_actual(p: Proyecto, hoy: date | None = None) -> Periodo:
    """Último período que ya cerró y que la fuente ya debería tener."""
    return Periodo.ultimo_cerrado(
        hoy or date.today(), p.datos.frecuencia, p.produccion.espera_dias, p.datos.inicio_semana
    )


def correr(
    p: Proyecto,
    corte: Periodo | None = None,
    forzar: bool = False,
    extraer: bool = True,
    publicar: bool = True,
    avisar: bool = True,
    anotar: Callable[[str], None] = lambda _: None,
) -> dict[str, Any]:
    """Ejecuta la corrida del corte. Si algo falla, avisa y no deja una salida a medias."""
    config.exigir_valido(p)
    promocion.exigir_aprobado(p)
    ficha = campeon.exigir(p)
    corte = corte or corte_actual(p)
    with candado.tomar(p.estado / "candado", f"mlsas correr {corte}"):
        previa = leer(p, corte)
        if previa and previa["modelo"] == ficha["version"] and not forzar:
            anotar(f"El corte {corte} ya se corrió con este modelo (usa --forzar para repetir).")
            return previa | {"repetida": True}
        try:
            return _ejecutar(p, corte, extraer, publicar, avisar, anotar)
        except Exception as error:
            if avisar and _amerita_aviso(p, corte, error):
                conocido = isinstance(error, ErrorMLSAS)
                texto = str(error) if conocido else f"Error inesperado: {type(error).__name__}"
                titulo = f"{p.nombre}: falló la corrida del corte {corte}"
                for problema in notificar.enviar(titulo, texto, alerta=True):
                    anotar(f"Aviso: {problema}")
            raise


def _amerita_aviso(p: Proyecto, corte: Periodo, error: Exception) -> bool:
    """Que la fuente se tarde un día es normal; que lleve varios, ya no."""
    if not isinstance(error, DatosNoListos):
        return True
    esperado = corte.fin + timedelta(days=1 + p.produccion.espera_dias)
    return (date.today() - esperado).days >= _DIAS_DE_RETRASO


def _ejecutar(
    p: Proyecto,
    corte: Periodo,
    extraer: bool,
    publicar: bool,
    avisar: bool,
    anotar: Callable[[str], None],
) -> dict[str, Any]:
    inicio = datetime.now()
    sesion = None
    avisos: list[str] = []
    try:
        if extraer or (publicar and p.produccion.tabla_sas):
            from .sas import sesion as sas

            sesion = sas.abrir(p)
        if extraer:
            from . import extraccion

            for conjunto in dict.fromkeys([p.sas.prediccion, p.sas.entrenamiento]):
                anotar(f"Extrayendo '{conjunto}' del corte {corte}...")
                extraccion.extraer(p, conjunto, corte, sesion=sesion, anotar=anotar)
        anotar("Prediciendo...")
        entrega = prediccion.predecir(p, corte, anotar)
        publicada = None
        if publicar and p.produccion.tabla_sas:
            from . import extraccion

            anotar(f"Publicando en {p.produccion.tabla_sas}...")
            publicada = extraccion.publicar(p, entrega.df, corte, sesion)
    finally:
        if sesion is not None:
            sesion.cerrar()

    anotar("Revisando cómo va el modelo...")
    vigilancia: dict[str, Any] | None = None
    try:
        vigilancia = monitoreo.monitorear(p, corte, anotar)
    except ErrorMLSAS as error:
        # Las predicciones ya están bien; que falte el monitoreo se avisa, pero no las anula.
        avisos.append(f"No se pudo monitorear: {error.mensaje}")

    atencion = bool(avisos) or bool(vigilancia and vigilancia["estado"] == "atencion")
    resultado: dict[str, Any] = {
        "caso": p.nombre,
        "corte": str(corte),
        "estado": "atencion" if atencion else "bien",
        "repetida": False,
        "modelo": entrega.manifiesto["modelo"],
        "prediccion": prediccion.resumen(p, entrega),
        "publicada": publicada,
        "monitoreo": _corto(vigilancia),
        "avisos": avisos,
        "inicio": inicio.isoformat(timespec="seconds"),
        "segundos": round((datetime.now() - inicio).total_seconds(), 1),
        "version_kit": __version__,
    }
    carpeta = _carpeta(p, corte)
    carpeta.mkdir(parents=True, exist_ok=True)
    texto = resumen(p, resultado)
    (carpeta / "resumen.md").write_text(texto, encoding="utf-8", newline="\n")
    if avisar:
        adjuntos = [Path(vigilancia["carpeta"]) / "reporte.html"] if vigilancia else []
        titulo = f"{p.nombre}: corte {corte}"
        fallas = notificar.enviar(titulo, texto, atencion, adjuntos)
        resultado["avisos"] = avisos = [*avisos, *fallas]
        for problema in fallas:
            anotar(f"Aviso: {problema}")
    salida.volcar_json(resultado, carpeta / "corrida.json")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as pagina:
            pagina.write(texto + "\n")
    return resultado | {"carpeta": carpeta}


def _carpeta(p: Proyecto, corte: Periodo) -> Path:
    return p.carpeta_reporte("corridas", corte.etiqueta)


def leer(p: Proyecto, corte: Periodo) -> dict[str, Any] | None:
    """Resultado de una corrida anterior, si su salida sigue en disco."""
    ficha = _carpeta(p, corte) / "corrida.json"
    if not ficha.is_file() or not (p.carpeta_salida(corte) / prediccion.ARCHIVO).is_file():
        return None
    return json.loads(ficha.read_text(encoding="utf-8")) | {"carpeta": ficha.parent}


def _corto(m: dict[str, Any] | None) -> dict[str, Any] | None:
    if m is None:
        return None
    d = m["desempeno"]
    return {
        "estado": m["estado"],
        "recomendacion": m["recomendacion"],
        "recomendacion_texto": m["recomendacion_texto"],
        "alertas": m["alertas"],
        "metrica": d["metrica"],
        "valor": d["valor"],
        "base": d["base"],
        "limite": d["limite"],
        "ventana": d["ventana"],
        "reporte": Path(m["carpeta"]) / "reporte.html",
    }


def resumen(p: Proyecto, r: dict[str, Any]) -> str:
    """Texto corto de la corrida, para el correo, el chat o la página del programador."""
    s, m = r["prediccion"], r["monitoreo"]
    titular = "Necesita atención." if r["estado"] == "atencion" else "Sin novedades."
    lineas = [f"# {p.nombre}: corrida del corte {r['corte']}", "", f"**{titular}**", ""]
    lineas.append(f"- Predicciones: {s['filas']:,} filas de {s['casos']:,} casos.")
    if "total_por_periodo" in s:
        unidad = f" {p.datos.unidad}" if p.datos.unidad else ""
        lineas += [f"- {k}: {v:,.0f}{unidad} en total." for k, v in s["total_por_periodo"].items()]
    if r["publicada"]:
        lineas.append(f"- Publicado en {p.produccion.tabla_sas}.")
    if m:
        if m["valor"] is not None:
            lineas.append(
                f"- {m['metrica'].upper()} {metricas.texto(m['metrica'], m['valor'])} "
                f"({m['ventana']}); línea base {metricas.texto(m['metrica'], m['base'])}; "
                f"límite {metricas.texto(m['metrica'], m['limite'])}."
            )
        lineas += [f"- ALERTA: {a}" for a in m["alertas"]]
        lineas += ["", m["recomendacion_texto"]]
    lineas += [f"- ALERTA: {a}" for a in r["avisos"]]
    lineas += ["", f"Modelo {r['modelo']}."]
    return "\n".join(lineas) + "\n"
