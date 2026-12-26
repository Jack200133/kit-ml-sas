"""``mlsas diagnostico``: qué falta para trabajar con SAS desde este equipo y cómo arreglarlo.

Va de lo que se puede mirar sin tocar SAS a lo que necesita una sesión, y no abre la sesión si ya
sabe que va a fallar: un intento de más con una clave equivocada acerca el bloqueo de la cuenta.
Nunca muestra valores de variables, sólo si están.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .config import Proyecto, leer_env
from .errores import (
    SALIDA_CONFIGURACION,
    SALIDA_OK,
    SALIDA_TODAVIA_NO,
    ErrorMLSAS,
    ErrorSAS,
    SASNoDisponible,
)
from .salida import Hallazgo
from .sas import conexion, directa
from .sas.sesion import Sesion, abrir

if TYPE_CHECKING:
    import pandas as pd

_SINCRONIZADAS = ("onedrive", "dropbox", "google drive", "googledrive", "icloud", "box sync")
_PAQUETES = ("pandas", "pyarrow", "scikit-learn")
_VARIABLES = (
    "SAS_METODO",
    "SAS_HOST",
    "SAS_PUERTO",
    "SAS_USUARIO",
    "SAS_CLAVE",
    "SAS_CLAVE_ARCHIVO",
    "SAS_AUTHKEY",
    "SAS_CFGFILE",
    "SAS_CFGNAME",
    "SAS_JAVA",
    "SAS_ENCODING",
    "SAS_CLASS_ID",
    "SAS_APPSERVER",
    "SAS_LIMITE_ABRIR",
    "SAS_LIMITE_PASO",
    "SAS_LIB_TRABAJO",
    "SAS_SIMULADO",
)
_PRUEBA = "_MLSAS_DIAGNOSTICO"
_PRACTICA = (
    "Estás en modo de práctica: los datos son inventados y no hay conexión con SAS.\n"
    "Para usar tu SAS, cambia SAS_METODO a auto en .env y escribe SAS_HOST, SAS_USUARIO y "
    "SAS_CLAVE."
)


@dataclass
class Diagnostico:
    metodo: str = ""
    codigo: int = SALIDA_OK
    hallazgos: list[Hallazgo] = field(default_factory=list)

    def _anotar(self, nivel: str, donde: str, mensaje: str, que_hacer: str = "") -> None:
        textos = (_sin_carpeta_personal(t) for t in (mensaje, que_hacer))
        self.hallazgos.append(Hallazgo(nivel, donde, *textos))

    def bien(self, donde: str, mensaje: str) -> None:
        self._anotar("ok", donde, mensaje)

    def nota(self, donde: str, mensaje: str) -> None:
        self._anotar("nota", donde, mensaje)

    def aviso(self, donde: str, mensaje: str, que_hacer: str = "") -> None:
        self._anotar("aviso", donde, mensaje, que_hacer)

    def error(self, donde: str, mensaje: str, que_hacer: str = "") -> None:
        self._anotar("error", donde, mensaje, que_hacer)
        self.codigo = SALIDA_CONFIGURACION

    def fallo(self, donde: str, error: ErrorMLSAS) -> None:
        """Que SAS no responda se arregla solo; lo demás hay que corregirlo."""
        previo = self.codigo
        self.error(donde, error.mensaje, error.que_hacer)
        if isinstance(error, SASNoDisponible) and previo != SALIDA_CONFIGURACION:
            self.codigo = SALIDA_TODAVIA_NO

    def como_texto(self) -> str:
        final = {
            SALIDA_OK: "Todo lo que se revisó está bien.",
            SALIDA_CONFIGURACION: "Hay algo que corregir (código 2). Repetir no ayuda.",
            SALIDA_TODAVIA_NO: "SAS no responde (código 4). Intenta más tarde.",
        }[self.codigo]
        if self.metodo == "simulado":  # que un «todo bien» no parezca una conexión con SAS
            final = _PRACTICA if self.codigo == SALIDA_OK else f"{final}\n{_PRACTICA}"
        return "\n".join([*map(str, self.hallazgos), "", final])


def _sin_carpeta_personal(texto: str) -> str:
    """En Windows lleva el usuario, casi siempre el de SAS, y esta salida se comparte."""
    casa = Path.home()
    if casa == casa.parent:  # en un contenedor puede ser la raíz
        return texto
    corta = "%USERPROFILE%" if os.name == "nt" else "~"
    return re.sub(re.escape(str(casa)) + r"(?![\w.-])", lambda _: corta, texto, flags=re.I)


def revisar(p: Proyecto | None, carpeta: Path, sin_sesion: bool = False) -> Diagnostico:
    """Todas las revisiones. ``carpeta`` es la del proyecto o, si no hay, la actual."""
    d = Diagnostico()
    _equipo(d, carpeta)
    _archivo_env(d, carpeta)
    try:
        d.metodo, porque = conexion.elegir_metodo()
    except ErrorMLSAS as error:
        d.fallo("método", error)
        return d
    d.bien("método", f"se usaría '{d.metodo}': {porque}")
    if d.metodo == "simulado":
        d.nota("método", "es el modo de práctica: datos inventados, sin conexión con SAS")
    else:
        _requisitos(d, p, sin_sesion)
    if sin_sesion:
        d.nota("sesión", "no se abrió (--sin-sesion)")
    elif d.codigo != SALIDA_OK:
        d.nota("sesión", "no se intentó abrir: primero hay que resolver lo anterior")
    else:
        _sesion(d, p)
    return d


# --- sin tocar SAS ------------------------------------------------------------------------------


def _equipo(d: Diagnostico, carpeta: Path) -> None:
    version = ".".join(map(str, sys.version_info[:3]))
    bits = 64 if sys.maxsize > 2**32 else 32
    d.bien("Python", f"{version} de {bits} bits en {sys.executable}")
    nube = next((s for s in _SINCRONIZADAS if s in str(carpeta).lower()), "")
    if nube:
        d.aviso(
            "carpeta",
            "está en una carpeta que se sincroniza con la nube",
            "Mueve el proyecto a una carpeta local, como C:\\proyectos: la sincronización bloquea "
            "archivos a media escritura y subiría los datos.",
        )
    elif _en_red(carpeta):
        d.aviso(
            "carpeta",
            "está en una unidad de red",
            "Mueve el proyecto a un disco local: entrenar desde la red es lento y puede fallar.",
        )
    for paquete in _PAQUETES:
        try:
            d.bien("paquete", f"{paquete} {metadata.version(paquete)}")
        except metadata.PackageNotFoundError:
            d.error("paquete", f"falta {paquete}", "python -m pip install kit-ml-sas")


def _en_red(carpeta: Path) -> bool:
    if str(carpeta).startswith("\\\\"):
        return True
    if os.name != "nt":
        return False
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(f"{carpeta.drive}\\") == 4


def _archivo_env(d: Diagnostico, carpeta: Path) -> None:
    archivo = carpeta / ".env"
    if not archivo.is_file():
        d.nota(".env", "no existe; se usan sólo las variables de entorno")
        propias: dict[str, str] = {}
    else:
        try:
            propias = leer_env(archivo)
        except UnicodeDecodeError:
            d.error(".env", "no está en UTF-8", "Guárdalo de nuevo con codificación UTF-8.")
            propias = {}
        if _git(carpeta, "ls-files", "--error-unmatch", ".env"):
            d.error(
                ".env",
                "está guardado en git, así que la clave queda en el historial",
                "Corre: git rm --cached .env   y cambia la clave de SAS.",
            )
        elif _git(carpeta, "rev-parse") and not _git(carpeta, "check-ignore", "-q", ".env"):
            d.error(".env", "git no lo ignora", "Agrega una línea .env al archivo .gitignore.")
        else:
            d.bien(".env", "existe y no está en git")
    definidas = [v for v in _VARIABLES if conexion.variable(v)]
    vacias = [v for v in _VARIABLES if v in propias and not conexion.variable(v)]
    d.bien("variables", f"definidas: {', '.join(definidas) or 'ninguna'}")
    if vacias:
        d.nota("variables", f"vacías en .env: {', '.join(vacias)}")


def _git(carpeta: Path, *orden: str) -> bool:
    try:
        return (
            subprocess.run(["git", *orden], cwd=carpeta, capture_output=True, timeout=10).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def _requisitos(d: Diagnostico, p: Proyecto | None, sin_sesion: bool) -> None:
    try:
        d.bien("paquete", f"saspy {metadata.version('saspy')}")
    except metadata.PackageNotFoundError:
        d.error("paquete", "falta saspy", 'python -m pip install "kit-ml-sas[sas]"')
    if d.metodo == "cfg":
        try:
            directa.cfg_propia(p)
        except ErrorMLSAS as error:
            d.fallo("servidor", error)
        else:
            d.nota("servidor", "lo define tu sascfg_personal.py; se comprueba al abrir la sesión")
        return
    if d.metodo == "com":
        falta = conexion.falta_para_com()
        if falta:
            d.error("COM", falta, "Instálalo, o usa Java con SAS_METODO=iom.")
        else:
            d.bien("COM", "pywin32 y los componentes de SAS están instalados")
    else:
        _java(d)
    try:
        s = conexion.servidor()
        d.bien("credenciales", "hay usuario y clave (no se muestran)")
        conexion.probar_red(s)
    except ErrorMLSAS as error:
        d.fallo("conexión", error)
        return
    contesta = f"el servidor de SAS_HOST contesta en el puerto {s.puerto}"
    if s.puerto not in conexion.OTROS_PUERTOS:
        d.bien("red", contesta)
    elif sin_sesion or d.codigo != SALIDA_OK:
        d.fallo(
            "red",
            conexion.puerto_de_otro(
                s.puerto,
                "Ahí contesta algo, pero sin abrir una sesión no se sabe qué es.",
                si_es="compruébalo con mlsas diagnostico, que abre una sesión",
            ),
        )
    else:
        d.nota("red", f"{contesta}, que suele ser {conexion.OTROS_PUERTOS[s.puerto]}")


def _java(d: Diagnostico) -> None:
    try:
        ruta = conexion.buscar_java()
    except ErrorMLSAS as error:
        d.fallo("Java", error)
        return
    version = conexion.version_java(Path(ruta))
    if version is None:
        d.error("Java", f"{ruta} no contesta como un Java", "Corrige SAS_JAVA.")
    elif version < 8:
        d.error("Java", f"versión {version} en {ruta}", "Se necesita Java 8 o más nuevo.")
    else:
        d.bien("Java", f"versión {version} en {ruta}")


# --- con la sesión abierta ----------------------------------------------------------------------


def _sesion(d: Diagnostico, p: Proyecto | None) -> None:
    try:
        with abrir(p) as s:
            detalle = f"abrió con '{s.metodo}'"
            if version := getattr(s, "version", ""):
                detalle += f": SAS {version}, codificación {getattr(s, 'codificacion', '')}"
            d.bien("sesión", detalle)
            _librerias(d, s, p)
            _escritura(d, s, p)
    except ErrorMLSAS as error:
        d.fallo("sesión", error)


def _librerias(d: Diagnostico, s: Sesion, p: Proyecto | None) -> None:
    visibles = set(s.librerias())
    d.bien("librerías", f"{len(visibles)} visibles: {', '.join(sorted(visibles)[:30])}")
    pedidas = [lib.upper() for lib in p.sas.librerias_lectura] if p is not None else []
    if not pedidas:
        d.nota(
            "librerías",
            "falta anotar en proyecto.yaml cuáles se van a leer (sas.librerias_lectura)",
        )
        return
    if s.metodo == "simulado":
        if faltan := [lib for lib in pedidas if lib not in visibles]:
            d.error("librerías", f"no están en la sesión: {', '.join(faltan)}", s.que_hay())
        return
    for libreria in pedidas:
        if libreria not in visibles:
            d.error(
                libreria,
                "no está asignada en esta sesión",
                "Revisa el nombre en sas.librerias_lectura. Si en Enterprise Guide sí aparece, "
                "pide al administrador que se asigne sola al entrar, o agrega su LIBNAME.",
            )
    presentes = [lib for lib in pedidas if lib in visibles]
    if not presentes:
        return
    df = s.consultar(
        "select distinct upcase(libname) as nombre length=8, readonly as solo_lectura length=8 "
        "from dictionary.libnames"
    )
    protegidas = {
        str(n).upper()
        for n, valor in zip(df.iloc[:, 0], df.iloc[:, 1], strict=True)
        if str(valor).lower() == "yes"
    }
    if seguras := [lib for lib in presentes if lib in protegidas]:
        d.bien("permisos", f"de sólo lectura en SAS: {', '.join(seguras)}")
    if resto := [lib for lib in presentes if lib not in protegidas]:
        d.nota(
            "permisos",
            f"SAS no marca como sólo lectura: {', '.join(resto)}. No se sabe si la cuenta puede "
            "escribir ahí sin intentarlo; confírmalo con el administrador",
        )


def _escritura(d: Diagnostico, s: Sesion, p: Proyecto | None) -> None:
    """Sube, lee y borra una tabla de dos filas: también prueba el paso de datos en los dos
    sentidos, con acentos, fechas y vacíos."""
    import pandas as pd

    libreria = p.sas.libreria_trabajo.upper() if p is not None else "WORK"
    muestra = pd.DataFrame(
        {
            "NUMERO": [1234.5, None],
            "TEXTO": ["ñandú", None],
            "FECHA": pd.to_datetime(["1960-01-01", "2024-02-29"]),
        }
    )
    try:
        s.subir(muestra, libreria, _PRUEBA)
        vuelta = s.leer(libreria, _PRUEBA)
        s.ejecutar(f"proc sql; drop table {libreria}.{_PRUEBA}; quit;", "borrar la prueba")
    except SASNoDisponible:
        raise
    except ErrorSAS as error:
        d.error(
            libreria,
            f"no se pudo crear, leer o borrar una tabla de prueba. {error.mensaje}",
            "Usa en sas.libreria_trabajo una librería donde puedas escribir, o WORK.",
        )
        return
    if _iguales(muestra, vuelta):
        d.bien(libreria, "se puede crear, leer y borrar una tabla")
    else:
        d.error(
            libreria,
            "la tabla de prueba volvió distinta de como se envió",
            "No extraigas datos todavía: avisa a quien mantiene el kit con la versión de SAS y la "
            "codificación de arriba.",
        )


def _iguales(a: pd.DataFrame, b: pd.DataFrame) -> bool:
    if list(a.columns) != list(b.columns) or len(a) != len(b):
        return False
    return all(
        (x.isna() == y.isna()).all() and (x.dropna() == y.dropna()).all()
        for x, y in ((a[c], b[c]) for c in a.columns)
    )


def como_dict(d: Diagnostico) -> dict[str, Any]:
    return {"codigo": d.codigo, "metodo": d.metodo, "hallazgos": d.hallazgos}
