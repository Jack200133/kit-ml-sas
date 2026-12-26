"""Pasos 5 y 8: poner un candidato en producción, con la aprobación de una persona.

Hay dos caminos y los dos dejan constancia de quién aprobó:

- **Pull request** (:func:`proponer`): se prepara una rama con el modelo y su evidencia. Aprobar
  y unir la rama es la aprobación.
- **Directo** (:func:`promover`): para quien trabaja sin GitHub. Pide el nombre de quien aprueba.

Ninguna corrida automática llama a estas funciones. Qué se puede comprobar de una aprobación y
qué no, está en :func:`exigir_aprobado`.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from . import campeon, candado, metricas, salida
from .config import Proyecto
from .entrenamiento import juzgar
from .errores import ErrorAprobacion, ErrorConfiguracion, ErrorMLSAS, ErrorModelo
from .modelo import ARCHIVO as MODELO
from .modelo import leer_ficha, sha256
from .sas.sesion import metodo_configurado

_MAXIMO_GITHUB = 95 * 1024 * 1024
_CONSERVAR = 3
PREFIJO_RAMA = "modelo/"
POR_PULL_REQUEST = "pull request"


def _armar(p: Proyecto, version: str, origen: Path, destino: Path) -> None:
    """Copia el modelo de ``origen`` y, a su lado, la evidencia con la que se decidió."""
    shutil.copytree(origen, destino)
    for tipo in ("entrenamiento", "comparacion"):
        for archivo in ("resumen.md", "reporte.html"):
            evidencia = p.carpeta_reporte(tipo, version) / archivo
            if evidencia.is_file():
                shutil.copy2(evidencia, destino / f"{tipo}-{archivo}")


def por_que_no_cumple(
    p: Proyecto, ficha: dict[str, Any], resultados: dict[str, Any] | None = None
) -> str:
    """Por qué un candidato no cumple hoy lo acordado en proyecto.yaml. Vacío si cumple.

    Tiene que pasar los dos juicios: el de cuando se entrenó y el de hoy. Si después se pidió
    más, ya no alcanza. Si se pidió menos, tampoco pasa solo: acomodar lo aceptable a un
    resultado que ya se vio es una decisión de quien aprueba, y tiene que quedar escrita.
    """
    m, medido = p.metrica, ficha.get("metrica") or {}
    apto, nombre = ficha.get("veredicto") == "apto", medido.get("nombre")
    if apto and not nombre:
        return ""  # sin su medida sólo queda creerle al veredicto
    if nombre and nombre != m.principal:
        return (
            f"se midió con {nombre.upper()} y hoy proyecto.yaml pide {str(m.principal).upper()}; "
            "hay que entrenar otra vez"
        )
    if m.aceptable is None:
        return "proyecto.yaml no dice desde qué valor es aceptable (metrica.aceptable)"
    if resultados is None:
        carpeta = p.carpeta_reporte("entrenamiento", str(ficha.get("version")))
        resultados = salida.leer_json(carpeta / "resultados.json") or {}
    antes, valor = (resultados.get("metrica") or {}).get("aceptable"), _numero(medido.get("valor"))
    era = ""
    if antes is not None and antes != m.aceptable:
        era = f"cuando se entrenó, lo aceptable era {metricas.texto(m.principal, antes)}"
    if not apto:
        motivos = resultados.get("motivos") or ["no cumplía al entrenarlo"]
        partes = [motivos[0].rstrip(".")]
        if era:
            partes.append(f"{era}; hoy es {metricas.texto(m.principal, m.aceptable)}")
            if metricas.cumple(m.principal, valor, m.aceptable):
                partes.append("cambiarlo después no lo vuelve apto: lo decide quien aprueba")
        return "; ".join(partes)

    veredicto, motivos = juzgar(p, valor, medido.get("linea_base"))
    if veredicto == "apto":
        return ""
    por_que = motivos[0].rstrip(".")
    if era and not metricas.cumple(m.principal, valor, m.aceptable):
        por_que += f"; {era}"
    return por_que


def _numero(valor: float | None) -> float:
    return math.nan if valor is None else float(valor)


def _registro(
    p: Proyecto,
    ficha: dict[str, Any],
    anterior: dict[str, Any] | None,
    aprobacion: dict[str, str],
) -> dict[str, Any]:
    """Contenido de ``campeon.yaml``."""
    return {
        "version": ficha["version"],
        "sha256": ficha["sha256"],
        "carpeta": f"modelos/{campeon.CARPETA}",
        "candidato": ficha.get("candidato"),
        "entrenado_hasta": ficha.get("entrenado_hasta"),
        "metrica": ficha.get("metrica") or {},
        "veredicto": "no_apto" if por_que_no_cumple(p, ficha) else "apto",
        "datos_simulados": bool(ficha.get("datos_simulados")),
        "aprobacion": aprobacion,
        "anterior": (anterior or {}).get("version"),
    }


def _instalar(
    p: Proyecto, version: str, origen: Path, aprobacion: dict[str, str]
) -> dict[str, Any]:
    """Pone el modelo de ``origen`` en ``modelos/campeon`` y actualiza ``campeon.yaml``.

    Si algo falla, todo vuelve a como estaba. Un corte de luz justo entre los dos cambios deja
    una huella que no coincide: producción se detiene en vez de usar un modelo a medias, y
    repetir el comando lo arregla.
    """
    with candado.tomar(p.estado / "candado", f"el cambio al modelo {version}"):
        anterior = campeon.leer(p)
        registro = _registro(p, leer_ficha(origen), anterior, aprobacion)
        destino = p.ruta("modelos", campeon.CARPETA)
        nueva, vieja = (destino.with_name(f".{campeon.CARPETA}.{x}") for x in ("nuevo", "viejo"))
        escrita = campeon.ruta(p)
        antes = escrita.read_text(encoding="utf-8-sig") if escrita.is_file() else None
        habia = destino.exists()
        for resto in (nueva, vieja):
            if resto.exists():
                shutil.rmtree(resto)
        try:
            _armar(p, version, origen, nueva)
            if anterior:
                _guardar_anterior(p, destino, anterior)
            if habia:
                salida.insistir(lambda: os.replace(destino, vieja))
            salida.insistir(lambda: os.replace(nueva, destino))
            campeon.escribir(p, registro)
            campeon.cargar(p)
            _anotar_historial(p, registro)
        except BaseException:
            if vieja.exists() or not habia:
                shutil.rmtree(destino, ignore_errors=True)
            if vieja.exists():
                os.replace(vieja, destino)
            if antes is None:
                escrita.unlink(missing_ok=True)
            else:
                salida.escribir_texto(escrita, antes)
            shutil.rmtree(nueva, ignore_errors=True)
            raise
        shutil.rmtree(vieja, ignore_errors=True)
    return registro


def _guardar_anterior(p: Proyecto, carpeta: Path, ficha: dict[str, Any]) -> None:
    """Deja a mano los últimos modelos aprobados, para poder regresar sin internet."""
    archivo = carpeta / MODELO
    if not archivo.is_file() or sha256(archivo) != ficha["sha256"]:
        return  # no es el que se aprobó: guardarlo taparía la copia buena
    anteriores = p.ruta("modelos", "anteriores")
    guardado = anteriores / ficha["version"]
    if guardado.exists():
        shutil.rmtree(guardado)
    shutil.copytree(carpeta, guardado)
    os.utime(guardado)  # copytree conserva la fecha del original, y aquí manda cuándo se guardó
    por_fecha = sorted(anteriores.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True)
    for sobrante in por_fecha[_CONSERVAR:]:
        shutil.rmtree(sobrante)


def _anotar_historial(p: Proyecto, registro: dict[str, Any]) -> None:
    ruta = p.ruta("modelos", "historial.md")
    aprobacion, m = registro["aprobacion"], registro["metrica"]
    encabezado = (
        "# Historial de modelos en producción\n\n"
        "| Fecha | Modelo | Reemplaza a | Métrica | Aprobó | Motivo |\n"
        "|---|---|---|---|---|---|\n"
    )
    previo = ruta.read_text(encoding="utf-8-sig") if ruta.is_file() else encabezado
    metrica = f"{m['nombre']} {metricas.texto(m['nombre'], m.get('valor'))}" if m else ""
    celdas = [
        aprobacion["fecha"],
        f"{registro['version']} ({registro['candidato']})",
        registro["anterior"] or "ninguno",
        metrica,
        aprobacion["por"] or aprobacion["medio"],
        aprobacion.get("motivo", ""),
    ]
    limpias = [re.sub(r"[\s|]+", " ", str(c)).strip() for c in celdas]
    texto = previo.rstrip("\n") + "\n| " + " | ".join(limpias) + " |\n"
    salida.escribir_texto(ruta, texto)


def _exigir_que_no_sea_de_practica(ficha: dict[str, Any]) -> None:
    if ficha.get("datos_simulados") and metodo_configurado() != "simulado":
        raise ErrorAprobacion(
            f"El modelo {ficha['version']} se entrenó con datos inventados: sólo sirve para "
            "practicar.",
            "Extrae con tu SAS (mlsas extraer), entrena otra vez y propón ese modelo.",
        )


def _exigir_evidencia(p: Proyecto, version: str, motivo: str) -> tuple[dict[str, Any], Path]:
    """Comprueba que haya con qué decidir. Devuelve la ficha del candidato y su carpeta."""
    _, ficha, carpeta = campeon.abrir_candidato(p, version)
    _exigir_que_no_sea_de_practica(ficha)
    por_que = por_que_no_cumple(p, ficha)
    if por_que and not motivo.strip():
        raise ErrorAprobacion(
            f"El candidato {version} no cumple lo acordado en proyecto.yaml: {por_que}.",
            "Lee su reporte. Si quien aprueba decide usarlo de todos modos, que escriba por qué: "
            '--motivo "..."',
        )
    actual = campeon.leer(p)
    if actual is None or not campeon.hay_rival(actual, ficha):
        return ficha, carpeta
    if actual["version"] == version:
        raise ErrorModelo(f"El modelo {version} ya está en producción.")
    comparado = p.carpeta_reporte("comparacion", version) / "comparacion.json"
    contra = salida.leer_json(comparado) or {}
    if (contra.get("campeon") or {}).get("version") != actual["version"]:
        raise ErrorAprobacion(
            f"Falta comparar {version} con el modelo en producción ({actual['version']}).",
            f"Ejecuta: mlsas comparar {version}",
        )
    if contra.get("recomendacion") == campeon.SIN_COMPARACION and not motivo.strip():
        raise ErrorAprobacion(
            f"El candidato {version} no se pudo comparar con el modelo en producción: "
            f"{' '.join(contra.get('motivos') or [])}",
            "Lee su reporte de entrenamiento. Si quien aprueba decide cambiarlo, que escriba por "
            'qué: --motivo "..."',
        )
    if contra.get("recomendacion") != "cambiar" and not motivo.strip():
        raise ErrorAprobacion(
            "La comparación recomienda mantener el modelo actual.",
            "Lee su reporte. Si quien aprueba decide cambiarlo de todos modos, que escriba por "
            'qué: --motivo "..."',
        )
    return ficha, carpeta


# --- camino directo -------------------------------------------------------------------------


def promover(p: Proyecto, version: str, aprobado_por: str, motivo: str = "") -> dict[str, Any]:
    """Pone ``version`` en producción. ``aprobado_por`` es la persona que lo decidió."""
    if len(aprobado_por.strip()) < 3:
        raise ErrorAprobacion(
            "Falta el nombre de quien aprueba.", 'Usa: --aprobado-por "Nombre Apellido"'
        )
    _, origen = _exigir_evidencia(p, version, motivo)
    return _instalar(p, version, origen, _aprobacion(aprobado_por, "mlsas promover", motivo))


def regresar(p: Proyecto, aprobado_por: str, motivo: str) -> dict[str, Any]:
    """Vuelve al modelo anterior."""
    if len(aprobado_por.strip()) < 3 or not motivo.strip():
        raise ErrorAprobacion(
            "Para regresar hace falta quién lo decide y por qué.",
            'Usa: mlsas promover --regresar --aprobado-por "Nombre" --motivo "..."',
        )
    actual = campeon.exigir(p)
    version = actual.get("anterior")
    if not version:
        raise ErrorModelo("El modelo en producción es el primero: no hay uno anterior.")
    guardado = p.ruta("modelos", "anteriores", str(version))
    if not guardado.is_dir():
        raise ErrorModelo(
            f"Aquí no está la copia del modelo anterior ({version}).",
            "Si el cambio se hizo con un pull request, ábrelo en GitHub y usa el botón Revert.",
        )
    _, ficha, _ = campeon.abrir_guardado(guardado, str(version))
    _exigir_que_no_sea_de_practica(ficha)
    return _instalar(p, str(version), guardado, _aprobacion(aprobado_por, "mlsas promover", motivo))


def por_rehacer(p: Proyecto, ficha: dict[str, Any]) -> str:
    """Qué hacer si lo último que se entregó es de otro modelo. Vacío si no hace falta."""
    for ruta in sorted(p.ruta("datos", "salida").glob("*/manifiesto.json"), reverse=True):
        entregado = salida.leer_json(ruta) or {}
        if not entregado.get("modelo") or entregado.get("caso") != p.nombre:
            continue
        de_practica = bool(entregado.get("datos_simulados"))
        if entregado["modelo"] == ficha["version"] or de_practica != ficha["datos_simulados"]:
            return ""
        corte = entregado.get("corte") or ruta.parent.name
        return (
            f"Las predicciones ya entregadas del corte {corte} siguen siendo del modelo "
            f"{entregado['modelo']}. Para rehacerlas y entregarlas otra vez con éste: "
            f"mlsas correr --corte {corte} --forzar"
        )
    return ""


def _aprobacion(por: str, medio: str, motivo: str) -> dict[str, str]:
    return {
        "por": por.strip(),
        "fecha": datetime.now().strftime("%Y-%m-%d"),
        "medio": medio,
        "motivo": motivo.strip(),
    }


# --- camino con pull request ----------------------------------------------------------------


def _git(p: Proyecto, *argumentos: str, permitir_error: bool = False, que_hacer: str = "") -> str:
    try:
        r = subprocess.run(
            ["git", *argumentos],
            cwd=p.raiz,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except FileNotFoundError as error:
        if permitir_error:
            return ""
        raise ErrorConfiguracion(
            "No encuentro git.", que_hacer or "Instálalo desde https://git-scm.com"
        ) from error
    confiar = re.search(r"git config --global --add safe\.directory .+", r.stderr)
    if r.returncode and confiar:
        # Aun con permitir_error: si no, una propuesta sin aprobar pasaría por aprobada.
        raise ErrorConfiguracion(
            "git no abre este proyecto porque la carpeta es de otro usuario (pasa en carpetas de "
            "red y en tareas programadas con otra cuenta).",
            f"Si confías en ella, ejecuta una vez, con la misma cuenta: {confiar[0].strip()}",
        )
    if r.returncode and not permitir_error:
        # La dirección del servidor puede llevar usuario y clave.
        detalle = re.sub(r"://[^/@\s]+@", "://", f"{r.stderr}\n{r.stdout}".strip())
        if "user.email" in detalle:
            detalle = "git no sabe quién eres."
            que_hacer = (
                'Díselo una vez: git config --global user.name "Tu Nombre"   y   '
                "git config --global user.email tu@correo   Luego repite el comando."
            )
        orden = next(x for x in argumentos if not x.startswith(("-", "core.")) and x != "-c")
        raise ErrorMLSAS(f"git {orden} falló: {detalle}", que_hacer)
    return r.stdout.strip() if r.returncode == 0 else ""


def rama_actual(p: Proyecto) -> str:
    """Rama en uso, también dentro de GitHub Actions. Vacío si no se puede saber.

    Con el repositorio parado en un commit suelto (``git checkout <commit>``) no hay rama en
    uso: si ese commit sólo está en ramas de propuesta, se devuelve una de ellas.
    """
    if os.environ.get("GITHUB_HEAD_REF") or os.environ.get("GITHUB_REF_NAME"):
        return os.environ.get("GITHUB_HEAD_REF") or os.environ["GITHUB_REF_NAME"]
    rama = _git(p, "branch", "--show-current", permitir_error=True)
    if rama:
        return rama
    formato = ("--format=%(refname)", "refs/heads", "refs/remotes")
    aqui = _git(p, "for-each-ref", "--points-at=HEAD", *formato, permitir_error=True).splitlines()
    propuestas = [x[x.index(f"/{PREFIJO_RAMA}") + 1 :] for x in aqui if f"/{PREFIJO_RAMA}" in x]
    return propuestas[0] if propuestas and len(propuestas) == len(aqui) else ""


def propuestas(p: Proyecto) -> list[str]:
    """Versiones con rama de propuesta, en este equipo o en el servidor. La más nueva primero."""
    formato = ("--format=%(refname)", "refs/heads", "refs/remotes")
    ramas = _git(p, "for-each-ref", *formato, permitir_error=True).splitlines()
    versiones = {x.partition(f"/{PREFIJO_RAMA}")[2] for x in ramas}
    return sorted(versiones - {""}, reverse=True)


def estuvieron_en_uso(p: Proyecto, actual: dict[str, Any] | None) -> set[str]:
    """Versiones que ya estuvieron en uso, con el modelo actual entre ellas.

    El historial no basta: un Revert de GitHub también le quita el renglón. Los commits de
    ``campeon.yaml`` lo recuerdan, aunque la rama ya no exista o se haya unido con squash.
    """
    orden = ("log", "-p", "--no-color", "--no-ext-diff", "--format=")
    cambios = _git(p, *orden, "--", f"modelos/{campeon.ARCHIVO}", permitir_error=True)
    versiones = set(re.findall(r"^\+version: *['\"]?([^\s'\"]+)", cambios, re.MULTILINE))
    if actual is None:  # sin git, borrar campeon.yaml es la forma de aprobar otra vez el mismo
        return versiones
    versiones |= {str(actual["version"]), str(actual.get("anterior") or "")}
    historial = p.ruta("modelos", "historial.md")
    if historial.is_file():
        texto = historial.read_text(encoding="utf-8-sig", errors="replace")
        versiones |= set(re.findall(r"^\|[^|]*\| *([^\s|]+)", texto, re.MULTILINE))
    return versiones - {""}


def es_de_practica(p: Proyecto, version: str) -> bool:
    """¿Esa propuesta se entrenó con datos inventados? Si no está en este equipo, mira su rama."""
    ficha = campeon.ficha_candidato(p, version)
    for donde in () if ficha else _donde_esta(p, version):
        texto = _git(p, "show", f"{donde}:./modelos/{campeon.ARCHIVO}", permitir_error=True)
        if "datos_simulados: true" in texto.splitlines():
            return True
    return bool(ficha.get("datos_simulados"))


def _donde_esta(p: Proyecto, version: str) -> list[str]:
    """Las referencias de la rama de una propuesta: aquí, en el servidor o en los dos."""
    rama = f"{PREFIJO_RAMA}{version}"
    buscadas = (f"refs/heads/{rama}", f"refs/remotes/origin/{rama}")
    return _git(
        p, "for-each-ref", "--format=%(refname)", *buscadas, permitir_error=True
    ).splitlines()


def como_descartar(p: Proyecto, version: str) -> str:
    """Lo que borra la rama de una propuesta en todos los lugares donde esté."""
    rama = f"{PREFIJO_RAMA}{version}"
    refs = _donde_esta(p, version)
    ordenes = [f"git branch -D {rama}"]
    if f"refs/remotes/origin/{rama}" in refs:
        ordenes.append(f"git push origin --delete {rama}")
        if f"refs/heads/{rama}" not in refs:
            del ordenes[0]
    return "   y   ".join(ordenes)


def como_aprobar(p: Proyecto, version: str) -> str:
    """El comando de quien aprueba, completo: copiado tal cual tiene que funcionar."""
    ficha = campeon.ficha_candidato(p, version)
    pide_motivo = bool(ficha and por_que_no_cumple(p, ficha))
    if campeon.hay_rival(campeon.leer(p), ficha):
        comparado = p.carpeta_reporte("comparacion", version) / "comparacion.json"
        contra = salida.leer_json(comparado) or {}
        pide_motivo = pide_motivo or contra.get("recomendacion") != "cambiar"
    motivo = ' --motivo "..."' if pide_motivo else ""
    return f'mlsas promover {version} --aprobado-por "Su Nombre"{motivo}'


def tiene_servidor(p: Proyecto) -> bool:
    """¿Hay a dónde subir una rama? Sin eso no existe el pull request."""
    return bool(_git(p, "remote", "get-url", "origin", permitir_error=True))


def exigir_aprobado(p: Proyecto) -> None:
    """Impide correr producción con un modelo que nadie ha aprobado.

    Detecta: una propuesta sin unir (parado en su rama o en su commit), un ``campeon.yaml`` sin
    constancia de quién aprobó y una propuesta copiada a la carpeta sin pasar por git.

    No puede detectar a quien escribe el nombre de otra persona en ``mlsas promover`` o en
    ``campeon.yaml``, ni una propuesta unida a una rama con otro nombre, ni nada de git donde no
    está instalado o el proyecto se copió sin su carpeta ``.git`` (Docker, Posit Connect). Eso lo
    cuidan los permisos del repositorio: protege la rama principal y exige una revisión.
    """
    ficha = campeon.exigir(p)
    aprobacion = ficha.get("aprobacion") or {}
    if str(aprobacion.get("por") or "").strip():
        return
    if aprobacion.get("medio") != POR_PULL_REQUEST:
        raise ErrorAprobacion(
            "modelos/campeon.yaml no dice quién aprobó el modelo.",
            "No se edita a mano: recupéralo con git, o que una persona lo apruebe con "
            "mlsas promover.",
        )
    rama = rama_actual(p)
    if rama.startswith(PREFIJO_RAMA):
        raise ErrorAprobacion(
            f"Estás en la rama '{rama}': ese modelo está propuesto, pero nadie lo ha aprobado.",
            "Vuelve a la rama principal, o espera a que se apruebe y se una el pull request.",
        )
    if _git(p, "status", "--porcelain", "--", f"modelos/{campeon.ARCHIVO}", permitir_error=True):
        raise ErrorAprobacion(
            f"El modelo {ficha['version']} está copiado en tu carpeta, pero no ha pasado por un "
            "pull request.",
            f"Descarta el cambio con: git restore modelos/{campeon.ARCHIVO}   o pide que se "
            "apruebe la propuesta.",
        )


def proponer(
    p: Proyecto, version: str, motivo: str = "", subir: bool = False, abrir_pr: bool = False
) -> dict[str, Any]:
    """Crea la rama ``modelo/<version>`` con el cambio listo para revisar.

    El cambio se arma en una copia temporal del repositorio. Tu carpeta, tu rama y lo que tengas
    sin guardar no se tocan, ni siquiera si algo falla a la mitad.
    """
    sin_pr = f"aprueba sin pull request: {como_aprobar(p, version)}"
    _git(p, "--version", que_hacer=f"Instálalo desde https://git-scm.com, o {sin_pr}")
    if not _git(p, "rev-parse", "--is-inside-work-tree", permitir_error=True):
        raise ErrorConfiguracion("El proyecto no está en git.", f"Ejecuta git init, o {sin_pr}")
    ficha, candidato = _exigir_evidencia(p, version, motivo)
    if not _git(p, "rev-parse", "--verify", "HEAD:./proyecto.yaml", permitir_error=True):
        raise ErrorConfiguracion(
            "El proyecto todavía no está guardado en git.",
            'Haz el primer commit: git add -A   y luego git commit -m "Proyecto inicial"',
        )
    origen = _git(p, "branch", "--show-current")
    if not origen or origen.startswith(PREFIJO_RAMA):
        donde = f"en la propuesta '{origen}'" if origen else "en un commit suelto, no en una rama"
        raise ErrorConfiguracion(
            f"Estás parado {donde}.", "Vuelve a la rama principal: git switch main"
        )
    peso = (candidato / MODELO).stat().st_size
    if peso > _MAXIMO_GITHUB:
        raise ErrorMLSAS(
            f"El modelo pesa {peso / 1e6:,.0f} MB y GitHub no acepta más de 100.",
            "Reduce max_iter o max_leaf_nodes en modelo.parametros, o usa Git LFS.",
        )
    rutas = [f"modelos/{x}" for x in (campeon.CARPETA, campeon.ARCHIVO, "historial.md")]
    if _git(p, "status", "--porcelain", "--", *rutas):
        raise ErrorConfiguracion(
            "Hay cambios sin guardar en el modelo en producción (modelos/campeon).",
            "Haz un commit con ellos, o descártalos con git, antes de proponer otro modelo.",
        )
    subir = subir or abrir_pr
    if subir and not tiene_servidor(p):
        raise ErrorConfiguracion(
            "El repositorio no tiene un servidor al cual subir la rama.",
            "Agrégalo con: git remote add origin DIRECCION   o propón sin --subir ni --pr.",
        )
    rama = f"{PREFIJO_RAMA}{version}"
    if _git(p, "rev-parse", "--verify", f"refs/heads/{rama}", permitir_error=True):
        raise ErrorConfiguracion(
            f"Ya existe la rama {rama}.", f"Revísala, o bórrala: git branch -D {rama}"
        )

    registro = _registro(p, ficha, campeon.leer(p), _aprobacion("", POR_PULL_REQUEST, motivo))
    _crear_rama(p, rama, version, candidato, registro, rutas)

    descripcion = p.estado / "propuestas" / f"{version}.md"
    salida.escribir_texto(descripcion, _cuerpo(p, version, motivo))
    resultado: dict[str, Any] = {
        "rama": rama,
        "base": origen,
        "version": version,
        "anterior": registro["anterior"],
        "descripcion": descripcion,
        "subida": False,
        "pull_request": None,
    }
    if subir:
        _git(
            p,
            *("push", "-u", "origin", rama),
            que_hacer=f"La rama quedó lista en tu equipo. Súbela con: git push -u origin {rama}",
        )
        resultado["subida"] = True
    if abrir_pr:
        resultado["pull_request"] = _abrir_pr(p, rama, origen, version, descripcion)
    return resultado


def _crear_rama(
    p: Proyecto,
    rama: str,
    version: str,
    candidato: Path,
    registro: dict[str, Any],
    rutas: list[str],
) -> None:
    """Hace el commit de la propuesta en una copia aparte (``git worktree``)."""
    prefijo = _git(p, "rev-parse", "--show-prefix")  # el proyecto puede ser una subcarpeta
    temporal = Path(tempfile.mkdtemp(prefix="mlsas-"))
    copia = temporal / "repo"
    listo = False
    try:
        _git(p, "worktree", "add", "-b", rama, str(copia), "HEAD")
        alla = replace(p, raiz=copia / prefijo)
        destino = alla.ruta("modelos", campeon.CARPETA)
        if destino.exists():
            shutil.rmtree(destino)
        _armar(p, version, candidato, destino)
        campeon.escribir(alla, registro)
        _anotar_historial(alla, registro)
        # El modelo entra a git byte por byte, aunque Windows convierta los fines de línea o una
        # regla general de la persona ignore los .joblib.
        _git(alla, "-c", "core.autocrlf=false", "add", "--all", "--force", "--", *rutas)
        _git(
            alla,
            *("commit", "-m", f"Propone el modelo {version}"),
            que_hacer="No cambió nada en tu carpeta. Corrige lo que indica git y repite.",
        )
        listo = True
    finally:
        _git(p, "worktree", "remove", "--force", str(copia), permitir_error=True)
        shutil.rmtree(temporal, ignore_errors=True)
        _git(p, "worktree", "prune", permitir_error=True)
        if not listo:
            _git(p, "branch", "-D", rama, permitir_error=True)


def _abrir_pr(p: Proyecto, rama: str, base: str, version: str, descripcion: Path) -> str:
    if not shutil.which("gh"):
        raise ErrorMLSAS(
            f"La rama {rama} ya está en el servidor, pero falta el programa gh para abrir el PR.",
            f"Ábrelo en GitHub y pega como descripción el contenido de {descripcion}.",
        )
    orden = ["gh", "pr", "create", "--base", base, "--head", rama]
    orden += ["--title", f"Modelo {version} para {p.nombre}", "--body-file", str(descripcion)]
    r = subprocess.run(
        orden, cwd=p.raiz, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if r.returncode:
        raise ErrorMLSAS(
            f"gh no pudo abrir el pull request: {(r.stderr or r.stdout).strip()}",
            f"La rama {rama} ya está en el servidor. Ábrelo en GitHub y pega como descripción el "
            f"contenido de {descripcion}.",
        )
    return r.stdout.strip().splitlines()[-1]


def _cuerpo(p: Proyecto, version: str, motivo: str) -> str:
    """Texto del pull request: la evidencia y lo que debe mirar quien aprueba."""
    partes = []
    for tipo in ("comparacion", "entrenamiento"):
        resumen = p.carpeta_reporte(tipo, version) / "resumen.md"
        if resumen.is_file():
            texto = resumen.read_text(encoding="utf-8").strip()
            partes.append(re.sub(r"^# ", "## ", texto, flags=re.MULTILINE))
    if motivo:
        partes.insert(0, f"**Motivo:** {motivo}")
    ficha = campeon.ficha_candidato(p, version)
    if por_que := por_que_no_cumple(p, ficha):
        # El reporte se escribió al entrenar: si lo acordado cambió, ahí todavía dice que cumple.
        partes.insert(0, f"**Ojo: hoy no cumple lo acordado en proyecto.yaml:** {por_que}.")
    partes.append(
        "## Antes de aprobar\n\n"
        "- [ ] El resultado tiene sentido para el negocio, no sólo en el promedio.\n"
        "- [ ] Ninguna variable usa información que no existe al momento de predecir.\n"
        "- [ ] Los segmentos donde falla son aceptables.\n"
        "- [ ] Se sabe quién lo usa y qué hacer si empieza a fallar.\n"
        "- [ ] Lo revisó alguien distinto de quien lo entrenó. Quién: \n\n"
        + (
            "**Es una práctica.** Aprobarlo sirve para ensayar este paso; con tu SAS no corre. "
            "Para usarlo de verdad, extrae de ahí, entrena otra vez y propón ese modelo."
            if ficha and ficha.get("datos_simulados")
            else "Aprobar y unir este cambio pone el modelo en producción."
        )
    )
    return "\n\n".join(partes) + "\n"


def como_texto(ficha: dict[str, Any]) -> str:
    """Resumen de una promoción para la consola."""
    m = ficha.get("metrica") or {}
    filas = [
        ["modelo", f"{ficha['version']} ({ficha.get('candidato')})"],
        ["entrenado hasta", ficha.get("entrenado_hasta")],
        ["reemplaza a", ficha.get("anterior") or "ninguno"],
    ]
    if m:
        filas.append([m["nombre"], metricas.texto(m["nombre"], m.get("valor"))])
    aprobacion = ficha.get("aprobacion") or {}
    filas.append(["aprobó", aprobacion.get("por") or aprobacion.get("medio")])
    return salida.tabla(["en producción", ""], filas)
