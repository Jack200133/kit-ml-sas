"""``mlsas nuevo``: la carpeta de un proyecto propio.

Copia ``plantillas/proyecto`` y, encima, lo que cambia según el tipo de modelo
(``plantillas/proyecto/_por_tipo/<tipo>``). Un archivo que ya existe no se toca nunca: por eso
sirve también sobre un repositorio en marcha, y repetir el comando sólo completa lo que falte.

La excepción es pedir otro tipo: mientras nadie haya escrito en los archivos que dependen de él,
se rehacen. Quien empieza suele saber qué tipo es hasta que define el caso.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from . import config, instalador, recursos, salida
from .errores import ErrorConfiguracion, ErrorMLSAS
from .periodos import FRECUENCIAS

ELEGIR_TIPO = """Agrega --tipo y uno de estos. Ejemplo: mlsas nuevo mi-proyecto --tipo pronostico
  pronostico      cuánto habrá en los próximos períodos, si ya hay historia: ventas por semana
  regresion       cuánto vale algo que no tiene su propia historia: lo que venderá una tienda nueva
  clasificacion   qué tan probable es que algo ocurra: que un cliente cancele"""
NINGUNO = "ninguno"
_POR_TIPO = "_por_tipo"
_MARCADOR = re.compile(r"\{\{(\w+)\}\}")
_EN_PALABRAS = {
    "pronostico": "pronóstico",
    "regresion": "regresión (estima un valor)",
    "clasificacion": "clasificación (estima una probabilidad)",
}
# Los escribe cada equipo a su gusto: del tipo sólo llevan esta frase.
_LO_MENCIONAN, _MENCION = ("AGENTS.md", "README.md"), "odelo de {} con datos de SAS"
_FRECUENCIA = {"pronostico": "semanal", "regresion": "mensual", "clasificacion": "mensual"}
# La historia alcanza para los cortes de validación más un ciclo completo de la línea base.
_PRONOSTICO: dict[str, dict[str, Any]] = {
    "diaria": {"historia": 730, "horizonte": 7, "cortes": 8, "ventana": 28, "temporada": 7,
               "linea_base": "estacional"},
    "semanal": {"historia": 156, "horizonte": 4, "cortes": 8, "ventana": 4, "temporada": 52,
                "linea_base": "media_movil"},
    "mensual": {"historia": 48, "horizonte": 3, "cortes": 4, "ventana": 3, "temporada": 12,
                "linea_base": "media_movil"},
}  # fmt: skip
_HISTORIA = {"diaria": 180, "semanal": 52, "mensual": 24}  # regresión y clasificación
_PRIVADOS = (
    ".env",
    "datos/x",
    "reportes/x",
    ".mlsas/x",
    "modelos/candidatos/x",
    "modelos/anteriores/x",
    "x.egp",
)
_VERSIONADOS = ("modelos/campeon/modelo.joblib", "modelos/campeon.yaml", "proyecto.yaml")


@dataclass
class Resultado:
    carpeta: Path
    nombre: str
    tipo: str
    frecuencia: str
    simulado: bool = False
    creados: list[str] = field(default_factory=list)
    ya_estaban: list[str] = field(default_factory=list)
    con_bloque: list[str] = field(default_factory=list)  # tuyos, con un bloque marcado del kit
    tipo_anterior: str = ""
    rehechos: list[str] = field(default_factory=list)  # por cambiar de tipo
    git: str = ""
    arneses: list[str] = field(default_factory=list)
    archivos_de_arneses: int = 0
    pendientes: list[str] = field(default_factory=list)
    """Lo que el kit no pudo dejar bien solo y una persona debe mirar."""
    avisos: list[str] = field(default_factory=list)
    siguientes: list[str] = field(default_factory=list)


# --- copiar la plantilla --------------------------------------------------------------------


def copiar_base(destino: Path, variables: dict[str, Any]) -> list[str]:
    """Escribe los archivos comunes que falten en ``destino`` y devuelve cuáles escribió.

    ``variables`` lleva al menos ``nombre`` y ``tipo``; lo demás tiene valores por defecto.
    """
    escritos = []
    for relativa, texto in _archivos(variables).items():
        ruta = destino / relativa
        if not ruta.exists():
            salida.escribir_texto(ruta, texto)
            escritos.append(relativa)
    return escritos


def _archivos(variables: dict[str, Any]) -> dict[str, str]:
    """Ruta y texto final de cada archivo de la plantilla, sin escribir nada."""
    tipo = variables["tipo"]
    frecuencia = variables.get("frecuencia") or _FRECUENCIA[tipo]
    valores = {
        "frecuencia": frecuencia,
        "tipo_en_palabras": _EN_PALABRAS[tipo],
        "requisito": _requisito(),
        "evaluacion": 14 if frecuencia == "diaria" else 4,  # por día, semanas completas
        **(
            _PRONOSTICO[frecuencia]
            if tipo == "pronostico"
            else {"historia": _HISTORIA[frecuencia], "cortes": 3, "prueba": 1}
        ),
        # Por día, la semana completa: un sábado no se parece a un lunes.
        **({"cortes": 7, "prueba": 7} if frecuencia == "diaria" and tipo != "pronostico" else {}),
        **variables,
    }
    raiz = recursos.carpeta("plantillas/proyecto")
    archivos: dict[str, str] = {}
    for origen in (raiz, raiz / _POR_TIPO / tipo):
        for ruta in sorted(origen.rglob("*")):
            relativa = ruta.relative_to(origen)
            sobra = {"__pycache__", ".pytest_cache", _POR_TIPO} & set(relativa.parts)
            if ruta.is_file() and not sobra:
                nombre = relativa.as_posix()
                archivos[nombre] = _rellenar(ruta.read_text(encoding="utf-8"), valores, nombre)
    return dict(sorted(archivos.items()))


def _rellenar(texto: str, valores: dict[str, Any], donde: str) -> str:
    """Cambia cada ``{{marcador}}`` por su valor. Uno desconocido detiene la copia."""

    def valor(marcador: re.Match[str]) -> str:
        if marcador[1] not in valores:
            raise ErrorMLSAS(f"La plantilla {donde} usa {marcador[0]} y no tiene valor.")
        return str(valores[marcador[1]])

    return _MARCADOR.sub(valor, texto)


def _requisito() -> str:
    """La línea de requirements.txt que instala este mismo kit, si se sabe de dónde salió."""
    generico = "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
    try:
        kit = metadata.distribution("kit-ml-sas")
    except metadata.PackageNotFoundError:
        return generico
    origen = json.loads(kit.read_text("direct_url.json") or "{}")
    if not origen:
        return f"kit-ml-sas[sas]=={kit.version}"
    partes = urlsplit(origen.get("url", ""))
    if partes.scheme != "https":
        return generico
    # Sin usuario ni clave: la dirección puede traer un token.
    limpia = urlunsplit(partes._replace(netloc=partes.netloc.rpartition("@")[2], query=""))
    if commit := origen.get("vcs_info", {}).get("commit_id"):
        return f"kit-ml-sas[sas] @ git+{limpia}@{commit}"
    # Lo instaló con el ZIP, quizá porque no tiene git: así tampoco lo necesita la próxima vez.
    return f"kit-ml-sas[sas] @ {limpia}" if "archive_info" in origen else generico


# --- crear ----------------------------------------------------------------------------------


def crear(
    carpeta: Path | str,
    tipo: str | None,
    nombre: str | None = None,
    frecuencia: str | None = None,
    arneses: Iterable[str] | None = None,
    git: bool = True,
    simular: bool = False,
) -> Resultado:
    """Crea el proyecto, o completa lo que falte en una carpeta que ya existe.

    ``arneses``: para qué agentes se instalan las skills; sin él, para todos, y con
    ``["ninguno"]`` para ninguno.
    """
    if tipo not in config.TIPOS:
        que = f"No existe el tipo '{tipo}'." if tipo else "Falta decir qué tipo de modelo es."
        raise ErrorConfiguracion(que, ELEGIR_TIPO)
    if frecuencia not in (None, *FRECUENCIAS):
        raise ErrorConfiguracion(
            f"No existe la frecuencia '{frecuencia}'.", f"Usa: {', '.join(FRECUENCIAS)}."
        )
    destino = Path(carpeta).expanduser().resolve()
    antes = _de_otro_tipo(destino, tipo)
    variables = {
        "nombre": _nombre_valido(nombre or antes.get("nombre") or destino.name),
        "tipo": tipo,
        "frecuencia": frecuencia or _FRECUENCIA[tipo],
    }
    para = _para(arneses)
    r = Resultado(destino, **variables, simulado=simular)
    # Se ensaya primero: si algo impide instalar las skills, que no quede un proyecto a medias.
    ensayo = _ensayar(destino, para)
    archivos = _archivos(variables)
    otros = _con_otro_tipo(destino, tipo, antes, archivos) if antes else {}
    r.tipo_anterior, r.rehechos = antes.get("tipo", ""), list(otros)
    r.creados = [x for x in archivos if not (destino / x).exists()]
    r.ya_estaban = [x for x in archivos if x not in r.creados and x not in otros]
    if not simular:
        destino.mkdir(parents=True, exist_ok=True)
        for relativa, texto in otros.items():
            salida.escribir_texto(destino / relativa, texto)
        r.creados = copiar_base(destino, variables)
    _preparar_git(r, git)
    if not simular and para != []:
        ensayo = instalador.instalar(destino, para)
    if ensayo:
        r.arneses = ensayo.instalado["para"]
        con_bloque = {c.ruta for c in ensayo.cambios if c.accion == "actualizar"}
        r.con_bloque = [x for x in r.ya_estaban if x in con_bloque]
        r.ya_estaban = [x for x in r.ya_estaban if x not in con_bloque]
        r.archivos_de_arneses = sum(
            c.accion in ("crear", "actualizar") and c.ruta not in archivos for c in ensayo.cambios
        )
        r.pendientes += [f"{c.ruta}: {c.motivo}." for c in ensayo.pendientes]
        r.avisos += ensayo.avisos
    r.siguientes = _siguientes(r)
    return r


def _nombre_valido(texto: str) -> str:
    """``Pronóstico de Ventas 2025`` -> ``pronostico-de-ventas-2025``."""
    texto = re.sub(r"\baño", "anio", unicodedata.normalize("NFC", texto).lower())
    llano = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    nombre = re.sub(r"[^a-z0-9]+", "-", llano).strip("-")
    if not nombre:
        raise ErrorConfiguracion(
            "No pude sacar un nombre de la carpeta.", "Dilo con --nombre, por ejemplo: demanda."
        )
    return nombre


def _para(arneses: Iterable[str] | None) -> list[str] | None:
    """Lista vacía: ninguno. ``None``: que decida el instalador."""
    if arneses is None:
        return None
    pedidos = list(arneses)
    if NINGUNO not in pedidos:
        return pedidos
    if len(pedidos) > 1:
        raise ErrorConfiguracion(f"«{NINGUNO}» va solo en --arneses.")
    return []


def _de_otro_tipo(destino: Path, tipo: str) -> dict[str, str]:
    """Con qué se creó el proyecto que ya está ahí, si es de otro tipo. Vacío si no lo es."""
    if destino.exists() and not destino.is_dir():
        raise ErrorConfiguracion(f"{destino} es un archivo, no una carpeta.", "Elige otro nombre.")
    if not (destino / config.ARCHIVO).is_file():
        return {}
    p = config.cargar(destino)
    if p.tipo == tipo:
        return {}
    return {"nombre": p.nombre, "tipo": p.tipo, "frecuencia": p.datos.frecuencia}


def _con_otro_tipo(
    destino: Path, tipo: str, antes: dict[str, str], archivos: dict[str, str]
) -> dict[str, str]:
    """El texto nuevo de lo que cambia con el tipo, si nadie ha escrito en esos archivos."""
    nuevos, tocados = {}, [config.ARCHIVO]
    if antes["tipo"] in config.TIPOS and antes["frecuencia"] in FRECUENCIAS:
        tocados = []
        for relativa, viejo in _archivos(antes).items():
            ruta, nuevo = destino / relativa, archivos.get(relativa, viejo)
            if nuevo == viejo or not ruta.is_file():
                continue
            texto = ruta.read_text(encoding="utf-8")
            if relativa in _LO_MENCIONAN:
                nuevos[relativa] = texto.replace(
                    _MENCION.format(_EN_PALABRAS[antes["tipo"]]),
                    _MENCION.format(_EN_PALABRAS[tipo]),
                )
            elif texto == viejo:
                nuevos[relativa] = nuevo
            else:
                tocados.append(relativa)
    if tocados:
        raise ErrorConfiguracion(
            f"{destino} ya tiene un proyecto de tipo '{antes['tipo'] or 'sin definir'}', y "
            f"{', '.join(tocados)} ya no está como se creó.",
            "Crea otra carpeta con el tipo correcto y pasa lo que ya hiciste (docs, catalogo, "
            "sas/referencia y .env). Con el tipo cambian proyecto.yaml, src y sas.",
        )
    return nuevos


def _ensayar(destino: Path, para: list[str] | None) -> instalador.Resultado | None:
    if para == []:
        return None
    if destino.is_dir():
        return instalador.instalar(destino, para, simular=True)
    with tempfile.TemporaryDirectory() as vacia:
        ensayo = instalador.instalar(Path(vacia), para, simular=True)
    return ensayo


# --- git ------------------------------------------------------------------------------------


def _git(carpeta: Path, *argumentos: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *argumentos],
        cwd=carpeta,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _preparar_git(r: Resultado, iniciar: bool) -> None:
    repositorio = next((x for x in (r.carpeta, *r.carpeta.parents) if (x / ".git").exists()), None)
    if repositorio:
        r.git = "ya estaba" if repositorio == r.carpeta else f"usa el repositorio de {repositorio}"
    elif not iniciar:
        r.git = "sin git"
        return
    elif r.simulado:
        r.git = "se iniciaría, sin commits"
        return
    try:
        if not repositorio:
            hecho = _git(r.carpeta, "init")
            if hecho.returncode:
                raise OSError(hecho.stderr.strip())
            # «git init -b main» no existe en versiones viejas de git.
            _git(r.carpeta, "symbolic-ref", "HEAD", "refs/heads/main")
            r.git = "iniciado en la rama main, sin commits"
        if not r.simulado:
            _revisar_ignorados(r)
    except OSError as error:
        r.git = r.git or "sin git"
        r.pendientes.append(
            f"git: no se pudo usar ({error}). Instálalo y corre git init en la carpeta."
        )


def _revisar_ignorados(r: Resultado) -> None:
    """Con un .gitignore ajeno, las claves podrían subirse o el modelo quedarse fuera."""
    # Sin --no-index, git no contesta por los archivos que ya sigue.
    consulta = _git(r.carpeta, "check-ignore", "--no-index", *_PRIVADOS, *_VERSIONADOS)
    if consulta.returncode not in (0, 1):
        raise OSError(consulta.stderr.strip())
    ignorados = set(consulta.stdout.splitlines())
    faltan = [
        x.replace("x.egp", "*.egp").removesuffix("x") for x in _PRIVADOS if x not in ignorados
    ]
    if faltan:
        r.pendientes.append(
            f".gitignore: agrégale {'  '.join(faltan)}  (un renglón cada uno). Sin eso, claves o "
            "datos pueden terminar en el repositorio."
        )
    sobran = [x for x in _VERSIONADOS if x in ignorados]
    if sobran:
        r.pendientes.append(
            f".gitignore: deja fuera {', '.join(sobran)}, y el modelo aprobado tiene que ir a git. "
            "Agrega al final  !modelos/campeon/**  o quita la regla que lo ignora."
        )


# --- texto ----------------------------------------------------------------------------------


def _siguientes(r: Resultado) -> list[str]:
    entra = "" if r.carpeta == Path.cwd() else f'Entra a la carpeta: cd "{r.carpeta}". '
    ayuda = " Con tu agente: «ayúdame a definir el caso»." if r.arneses else ""
    pasos = [
        f"{entra}Completa {config.ARCHIVO}; mlsas caso dice qué falta.{ayuda}",
        "Copia .env.example con el nombre .env, escribe ahí tu usuario de SAS con tu editor y "
        "prueba con mlsas diagnostico.",
        "Revisa git status y haz el primer commit. Después, mlsas estado dice qué sigue.",
    ]
    return pasos


def como_texto(r: Resultado) -> str:
    titulo = f"Proyecto {r.nombre} ({_EN_PALABRAS[r.tipo]}, {r.frecuencia}) en {r.carpeta}"
    if r.simulado:
        titulo = f"SIMULACIÓN: no se escribió nada.\n{titulo}"
    partes = [titulo]
    if r.rehechos:
        partes.append(
            f"Era de tipo {r.tipo_anterior}. Cambió lo que depende de eso, donde nadie había "
            "escrito todavía:\n" + "\n".join(f"  {x}" for x in r.rehechos)
        )
    if r.creados:
        partes.append("Archivos nuevos:\n" + "\n".join(f"  {x}" for x in r.creados))
    if r.ya_estaban:
        partes.append(
            "Ya existían y se quedaron como estaban:\n" + "\n".join(f"  {x}" for x in r.ya_estaban)
        )
    if r.con_bloque:
        partes.append(
            "Ya existían y sólo se les agregó un bloque del kit, con marcas de inicio y fin:\n"
            + "\n".join(f"  {x}" for x in r.con_bloque)
        )
    nombres = ", ".join(instalador.ARNESES[x] for x in r.arneses) or "ninguno"
    copias = f" ({r.archivos_de_arneses} archivos)" if r.archivos_de_arneses else ""
    partes.append(f"Git: {r.git}.\nSkills y subagentes: {nombres}{copias}.")
    notas = [f"[AVISO] {x}" for x in r.pendientes] + [f"[NOTA] {x}" for x in r.avisos]
    if notas:
        partes.append("\n".join(notas))
    if not r.simulado:
        partes.append("Sigue:\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(r.siguientes, 1)))
    return "\n\n".join(partes)
