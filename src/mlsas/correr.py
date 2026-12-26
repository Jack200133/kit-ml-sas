"""Paso 6: la corrida periódica completa, con un solo comando.

``mlsas correr`` hace lo mismo en una PC, en Docker, en Posit Connect o en GitHub Actions:
extrae, revisa, predice, publica, monitorea y avisa. Se puede repetir sin miedo: cada corte
escribe siempre en el mismo lugar y reemplaza lo anterior.

Nunca entrena ni cambia el modelo.
"""

from __future__ import annotations

import contextlib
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
    reportes,
    salida,
)
from .config import Proyecto
from .errores import SALIDA_TODAVIA_NO, DatosNoListos, EnMarcha, explicar
from .periodos import Periodo
from .sas.sesion import metodo_configurado, practicando

ARCHIVO = "corrida.json"
PROGRAMADA = "programada.json"
"""En ``.mlsas/``: cuándo la llamó por última vez el programador de tareas, y no una persona."""
TERMINADAS = ("bien", "atencion")
EN_MARCHA = "en marcha"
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
    programada: bool = False,
    anotar: Callable[[str], None] = lambda _: None,
) -> dict[str, Any]:
    """Ejecuta la corrida del corte. Si algo falla, avisa y deja escrito en qué paso."""
    paso = _Paso("preparar", anotar)
    if programada:
        # Aunque después falle o no haya nada que hacer: dice que el programador sí la llama.
        ahora = datetime.now().isoformat(timespec="seconds")
        _marcar(p, cuando=ahora, simulado=practicando(), error="")
    try:
        config.exigir_valido(p)
        promocion.exigir_aprobado(p)
        ficha = campeon.exigir(p)
        paso.simulados = bool(ficha.get("datos_simulados"))
        corte = corte or corte_actual(p)
        publicar = publicar and bool(p.produccion.tabla_sas)
        if extraer or publicar:  # antes de pasar horas extrayendo
            campeon.exigir_misma_fuente(ficha, metodo_configurado() == "simulado")
        with candado.tomar(p.estado / "candado", f"mlsas correr {corte}"):
            previa = leer(p, corte)
            if previa and not forzar and _esta_completa(p, corte, previa, ficha, publicar):
                anotar(f"El corte {corte} ya se corrió con este modelo (--forzar lo repite).")
                if avisar and not previa.get("avisada", True):
                    _avisar(p, previa, anotar)
                resultado = previa | {"repetida": True}
            else:
                try:
                    resultado = _ejecutar(p, corte, extraer, publicar, avisar, paso)
                except Exception as error:
                    _anotar_falla(p, corte, paso, error)
                    raise
        if llamada(p).get("error"):
            _marcar(p, error="")
        return resultado
    except EnMarcha:
        raise
    except Exception as error:
        if programada:
            _marcar(p, error=explicar(error).mensaje)
        if avisar and _amerita_aviso(p, corte, error):
            titulo = f"{p.nombre}: falló la corrida" + (f" del corte {corte}" if corte else "")
            conocido = explicar(error)
            texto = "\n\n".join(x for x in (conocido.mensaje, conocido.que_hacer) if x)
            for problema in notificar.enviar(titulo, texto, alerta=True):
                anotar(f"Aviso: {problema}")
        raise


def llamada(p: Proyecto) -> dict[str, Any]:
    """Lo que se sabe de la última vez que la llamó el programador: cuándo y si falló.

    Es lo único que queda cuando se cae antes de abrir la corrida del corte. No cuenta si era de
    práctica y ahora se usa un SAS de verdad, ni al revés.
    """
    marca = salida.leer_json(p.estado / PROGRAMADA) or {}
    ahora = practicando()
    return marca if marca.get("simulado", ahora) == ahora else {}


def _marcar(p: Proyecto, **campos: Any) -> None:
    ruta = p.estado / PROGRAMADA
    with contextlib.suppress(OSError):  # con el disco lleno, el error que importa es el otro
        salida.volcar_json((salida.leer_json(ruta) or {}) | campos, ruta)


class _Paso:
    """Recuerda en qué va la corrida, para decirlo si se cae."""

    def __init__(self, nombre: str, anotar: Callable[[str], None]) -> None:
        self.nombre, self.anotar = nombre, anotar
        self.simulados = False
        self.ficha: dict[str, Any] = {}
        self.archivo: Path | None = None

    def entrar(self, nombre: str, mensaje: str) -> None:
        self.nombre = nombre
        if self.archivo:
            # Al apagar el equipo o vencer el límite de tiempo no hay ocasión de anotar nada:
            # sólo queda esto. También evita que la corrida anterior pase por ésta.
            salida.volcar_json(self.ficha | {"paso": nombre}, self.archivo)
        self.anotar(mensaje)


def _esta_completa(
    p: Proyecto, corte: Periodo, previa: dict[str, Any], ficha: dict[str, Any], publicar: bool
) -> bool:
    """¿La corrida anterior llegó hasta el final, con este modelo y con lo que se pide ahora?"""
    if previa.get("estado") not in TERMINADAS or previa.get("modelo") != ficha["version"]:
        return False
    carpeta = p.carpeta_salida(corte)
    entregado = salida.leer_json(carpeta / prediccion.MANIFIESTO) or {}
    if entregado.get("modelo") != ficha["version"] or not (carpeta / prediccion.ARCHIVO).is_file():
        return False
    destino = str((previa.get("publicada") or {}).get("tabla", ""))
    return not publicar or destino.upper() == p.produccion.tabla_sas.upper()


def _anotar_falla(p: Proyecto, corte: Periodo, paso: _Paso, error: Exception) -> None:
    conocido = explicar(error)
    pendiente = conocido.codigo_salida == SALIDA_TODAVIA_NO
    ficha = {
        "caso": p.nombre,
        "corte": str(corte),
        "estado": "pendiente" if pendiente else "fallo",
        "paso": paso.nombre,
        "error": conocido.mensaje,
        "que_hacer": conocido.que_hacer,
        "datos_simulados": paso.simulados,
        "cuando": datetime.now().isoformat(timespec="seconds"),
        "version_kit": __version__,
    }
    titular = "Todavía no se pudo correr." if pendiente else "La corrida falló."
    texto = (
        f"# {p.nombre}: corrida del corte {corte}\n\n**{titular}** "
        f"Se detuvo en el paso «{paso.nombre}».\n\n{conocido.mensaje}\n\n{conocido.que_hacer}\n"
    )
    try:
        salida.escribir_texto(_carpeta(p, corte) / "resumen.md", texto)
        salida.volcar_json(ficha, _carpeta(p, corte) / ARCHIVO)
    except OSError:  # con el disco lleno tampoco se puede anotar; el error original ya lo dice
        pass


def _amerita_aviso(p: Proyecto, corte: Periodo | None, error: Exception) -> bool:
    """Que la fuente se tarde un día es normal; que lleve varios, ya no."""
    if corte is None or not isinstance(error, DatosNoListos):
        return True
    esperado = corte.fin + timedelta(days=1 + p.produccion.espera_dias)
    return (date.today() - esperado).days >= _DIAS_DE_RETRASO


def _ejecutar(
    p: Proyecto, corte: Periodo, extraer: bool, publicar: bool, avisar: bool, paso: _Paso
) -> dict[str, Any]:
    inicio = datetime.now()
    carpeta, anotar = _carpeta(p, corte), paso.anotar
    paso.archivo = carpeta / ARCHIVO
    paso.ficha = {
        "caso": p.nombre,
        "corte": str(corte),
        "estado": EN_MARCHA,
        "datos_simulados": paso.simulados,
        "inicio": inicio.isoformat(timespec="seconds"),
        "version_kit": __version__,
    }
    salida.insistir(lambda: (carpeta / "resumen.md").unlink(missing_ok=True))
    sesion = None
    avisos: list[str] = []
    try:
        if extraer or publicar:
            from . import extraccion
            from .sas import sesion as sas

            paso.entrar("conectar", "Conectando con SAS...")
            sesion = sas.abrir(p)
        if extraer:
            for conjunto in dict.fromkeys([p.sas.prediccion, p.sas.entrenamiento]):
                paso.entrar("extraer", f"Extrayendo '{conjunto}' del corte {corte}...")
                extraccion.extraer(p, conjunto, corte, sesion=sesion, anotar=anotar)
        paso.entrar("predecir", "Prediciendo...")
        entrega = prediccion.predecir(p, corte, anotar)
        publicada = None
        if publicar:
            paso.entrar("publicar", f"Publicando en {p.produccion.tabla_sas}...")
            publicada = extraccion.publicar(p, entrega.df, corte, sesion)
    finally:
        if sesion is not None:
            try:
                sesion.cerrar()
            except Exception as error:  # lo que había que hacer en SAS ya terminó, bien o mal
                anotar(f"No se pudo cerrar la sesión de SAS ({type(error).__name__}).")

    paso.entrar("monitorear", "Revisando cómo va el modelo...")
    vigilancia: dict[str, Any] | None = None
    try:
        vigilancia = monitoreo.monitorear(p, corte, anotar)
    except Exception as error:
        # Las predicciones ya están bien; que falte el monitoreo se avisa, pero no las anula.
        avisos.append(f"No se pudo monitorear: {explicar(error).mensaje}")

    paso.nombre = "resumir"
    atencion = bool(avisos) or bool(vigilancia and vigilancia["estado"] == "atencion")
    resultado: dict[str, Any] = {
        "caso": p.nombre,
        "corte": str(corte),
        "estado": "atencion" if atencion else "bien",
        "repetida": False,
        "modelo": entrega.manifiesto["modelo"],
        "datos_simulados": entrega.manifiesto["datos_simulados"],
        "prediccion": prediccion.resumen(p, entrega),
        "publicada": publicada,
        "monitoreo": _corto(vigilancia),
        "avisos": avisos,
        "avisada": False,
        "inicio": inicio.isoformat(timespec="seconds"),
        "segundos": round((datetime.now() - inicio).total_seconds(), 1),
        "version_kit": __version__,
    }
    texto = resumen(p, resultado)
    salida.escribir_texto(carpeta / "resumen.md", texto)
    salida.volcar_json(resultado, carpeta / ARCHIVO)
    resultado["carpeta"] = carpeta
    if avisar:
        _avisar(p, resultado, anotar)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as pagina:
            pagina.write(texto + "\n")
    return resultado


def _avisar(p: Proyecto, r: dict[str, Any], anotar: Callable[[str], None]) -> None:
    """Manda el resumen de una corrida que terminó y anota si salió.

    Si no salió, lo intenta la siguiente corrida programada: una alerta que nadie recibe es
    igual que no vigilar.
    """
    texto = (r["carpeta"] / "resumen.md").read_text(encoding="utf-8")
    adjuntos = [Path(r["monitoreo"]["reporte"])] if r["monitoreo"] else []
    alerta = r["estado"] == "atencion"
    fallas = notificar.enviar(f"{p.nombre}: corte {r['corte']}", texto, alerta, adjuntos)
    for problema in fallas:
        anotar(f"Aviso: {problema}")
    r["avisada"] = not fallas
    r["avisos"] = [*r["avisos"], *(x for x in fallas if x not in r["avisos"])]
    salida.volcar_json({k: v for k, v in r.items() if k != "carpeta"}, r["carpeta"] / ARCHIVO)


def _carpeta(p: Proyecto, corte: Periodo) -> Path:
    return p.carpeta_reporte("corridas", corte.etiqueta)


def leer(p: Proyecto, corte: Periodo) -> dict[str, Any] | None:
    """Lo que dejó anotado la última corrida del corte; ``None`` si no hay o está dañado."""
    carpeta = _carpeta(p, corte)
    ficha = salida.leer_json(carpeta / ARCHIVO)
    return None if ficha is None else ficha | {"carpeta": carpeta}


def _corto(m: dict[str, Any] | None) -> dict[str, Any] | None:
    if m is None:
        return None
    d = m["desempeno"]
    return {
        "estado": m["estado"],
        "recomendacion": m["recomendacion"],
        "recomendacion_texto": m["recomendacion_texto"],
        "alertas": m["alertas"],
        "avisos": m["avisos"],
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
    if r.get("datos_simulados"):
        lineas += [reportes.DATOS_SIMULADOS, ""]
    filas = "" if s["filas"] == s["casos"] else f"{s['filas']:,} filas de "
    lineas.append(f"- Predicciones: {filas}{s['casos']:,} casos.")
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
        lineas += [f"- Para revisar: {a}" for a in m["avisos"]]
    lineas += [f"- ALERTA: {a}" for a in r["avisos"]]
    if m:
        lineas += ["", m["recomendacion_texto"]]
    lineas += ["", f"Modelo {r['modelo']}."]
    return "\n".join(lineas) + "\n"
