"""Conexión con SAS de verdad: cómo se llega, y una sesión que nunca se queda colgada.

saspy puede esperar para siempre (un servidor que acepta y no contesta, Java que muere a la
mitad, un carácter que SAS no conoce) y ningún hilo puede cortarlo. Por eso corre en un proceso
hijo (:mod:`mlsas.sas.trabajador`): aquí se le pide, se le pone un límite y, si se vence, se mata.

La primera parte del archivo decide el método y revisa lo que se puede revisar sin abrir sesión;
la usan el trabajador y ``mlsas diagnostico``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import errores
from ..config import Proyecto
from ..errores import ErrorConexion, ErrorConfiguracion, ErrorMLSAS, ErrorSAS, SASNoDisponible
from .sesion import Sesion, metodo_configurado

if TYPE_CHECKING:
    import pandas as pd

PUERTO = 8591  # el del Workspace Server en una instalación normal
# Los que se confunden con ese. No son un error si la sesión abre: una empresa puede cambiarlos.
OTROS_PUERTOS = {
    8561: "el del servidor de metadatos",
    8581: "el de administración del object spawner",
}
ESPERA_RED = 5
CLASE_COM = "SASObjectManager.ObjectFactoryMulti2"
_CERRAR = 20  # saspy espera hasta 5 s a Java
_EN_WINDOWS = os.name == "nt"


# --- lo que dice el entorno ---------------------------------------------------------------------


def variable(nombre: str) -> str:
    return os.environ.get(nombre, "").strip()


def segundos(nombre: str, normal: int) -> int:
    texto = variable(nombre)
    if not texto:
        return normal
    if not texto.isdecimal() or int(texto) == 0:
        raise ErrorConfiguracion(
            f"{nombre} debe ser un número entero de segundos.", "Corrígelo en el archivo .env."
        )
    return int(texto)


@dataclass
class Servidor:
    """A dónde conectarse. La clave no sale en el ``repr``."""

    hosts: list[str]
    puerto: int
    usuario: str = field(repr=False)
    clave: str = field(repr=False)


def servidor() -> Servidor:
    """Lee servidor, puerto y credenciales; explica qué falta antes de molestar a SAS."""
    hosts = [h.strip() for h in variable("SAS_HOST").split(",") if h.strip()]
    if not hosts:
        raise ErrorConfiguracion(
            "Falta SAS_HOST: el nombre del servidor de SAS.",
            "Escríbelo en .env. Lo muestra Enterprise Guide con: %put &SYSTCPIPHOSTNAME;",
        )
    puerto = variable("SAS_PUERTO") or str(PUERTO)
    if not puerto.isdecimal() or not 0 < int(puerto) < 65536:
        raise ErrorConfiguracion(
            "SAS_PUERTO debe ser un número, normalmente 8591.", "Corrígelo en el archivo .env."
        )
    return Servidor(hosts, int(puerto), *credenciales())


def credenciales() -> tuple[str, str]:
    """Usuario y clave de ``.env`` o del archivo authinfo. Nunca se preguntan por teclado."""
    if llave := variable("SAS_AUTHKEY"):
        return _de_authinfo(llave)
    usuario, clave = variable("SAS_USUARIO"), os.environ.get("SAS_CLAVE", "")
    faltan = [n for n, v in (("SAS_USUARIO", usuario), ("SAS_CLAVE", clave)) if not v]
    if faltan:
        raise ErrorConfiguracion(
            f"Falta {' y '.join(faltan)}.",
            "La persona dueña de la cuenta lo escribe en .env con su editor, o guarda usuario y "
            "clave en el archivo authinfo y pone SAS_AUTHKEY=default.",
        )
    return usuario, clave


def archivo_authinfo() -> Path:
    return Path.home() / ("_authinfo" if _EN_WINDOWS else ".authinfo")


def _de_authinfo(llave: str) -> tuple[str, str]:
    archivo = archivo_authinfo()
    formato = f"Una sola línea: {llave} user DOMINIO\\usuario password LaClave"
    try:
        crudo = archivo.read_bytes()
    except OSError:
        raise ErrorConfiguracion(
            f"SAS_AUTHKEY está definida, pero no se puede leer {archivo}.",
            f"Créalo con el Bloc de notas (sin .txt al final). {formato}",
        ) from None
    try:
        texto = crudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = crudo.decode("cp1252", errors="replace")
    for linea in texto.splitlines():
        partes = linea.split(maxsplit=4)
        if len(partes) == 5 and partes[0] == llave:
            if (partes[1].lower(), partes[3].lower()) == ("user", "password"):
                return partes[2], partes[4].rstrip()
    raise ErrorConfiguracion(f"{archivo} no tiene una línea válida para '{llave}'.", formato)


# --- Java, COM y red ----------------------------------------------------------------------------


def candidatos_java() -> Iterator[Path]:
    """Lugares donde suele haber un Java, incluido el que instala SAS en Windows."""
    nombre = "java.exe" if _EN_WINDOWS else "java"
    if casa := variable("JAVA_HOME"):
        yield Path(casa) / "bin" / nombre
    if encontrado := shutil.which("java"):
        yield Path(encontrado)
    if _EN_WINDOWS:
        bases = [variable("SASHOME")]
        bases += [
            f"{b}\\SASHome"
            for b in (
                variable("ProgramFiles"),
                variable("ProgramW6432"),
                variable("ProgramFiles(x86)"),
            )
            if b
        ]
        for base in dict.fromkeys(b for b in bases if b):
            yield from sorted(
                Path(base).glob("SASPrivateJavaRuntimeEnvironment/*/jre/bin/java.exe"), reverse=True
            )


def version_java(java: Path) -> int | None:
    """Versión principal (8, 11, 21...), o ``None`` si ese programa no es un Java que sirva."""
    try:
        r = subprocess.run(
            [str(java), "-version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(rb'version "(?:1\.)?(\d+)', r.stderr + r.stdout)
    return int(m[1]) if m else None


def buscar_java() -> str:
    """Ruta completa de Java (saspy la necesita así fuera de Windows)."""
    if pedido := variable("SAS_JAVA"):
        ruta = shutil.which(pedido)
        if ruta is None:
            raise ErrorConfiguracion(
                "SAS_JAVA no apunta a un programa que exista.",
                "Pon la ruta completa, por ejemplo C:\\Program Files\\SASHome\\"
                "SASPrivateJavaRuntimeEnvironment\\9.4\\jre\\bin\\java.exe",
            )
        return str(Path(ruta).absolute())
    for java in candidatos_java():
        if java.is_file() and (version_java(java) or 0) >= 8:
            return str(java.absolute())
    raise ErrorConfiguracion(
        "No encuentro Java 8 o más nuevo, y el método 'iom' lo necesita.",
        "Instala Java, o pon en SAS_JAVA la ruta completa del que ya tengas."
        + (" Si tienes Enterprise Guide, prueba SAS_METODO=com." if _EN_WINDOWS else ""),
    )


def falta_para_com() -> str:
    """Qué impide usar COM en este equipo; vacío si está todo."""
    if not _EN_WINDOWS:
        return "sólo existe en Windows"
    if importlib.util.find_spec("win32com") is None:
        return "falta el paquete pywin32 (python -m pip install pywin32)"
    import winreg

    try:
        clsid = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, f"{CLASE_COM}\\CLSID")
        # Sin acceso cruzado: un Python de 64 bits no puede cargar la versión de 32.
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, f"CLSID\\{clsid}"))
    except OSError:
        return (
            "no están registrados los componentes COM de SAS (los instalan Enterprise Guide o "
            "SAS Integration Technologies Client)"
        )
    return ""


def elegir_metodo() -> tuple[str, str]:
    """El método y por qué. Con ``auto``: COM si está instalado y, si no, IOM con Java."""
    metodo = metodo_configurado()
    if metodo != "auto":
        return metodo, f"lo pide SAS_METODO={metodo}"
    falta = falta_para_com()
    if not falta:
        return "com", "este equipo tiene los componentes de Enterprise Guide"
    return "iom", f"es el que sirve aquí; 'com' no: {falta}"


def probar_red(s: Servidor) -> list[str]:
    """Servidores que aceptan conexión. Falla en segundos, no en los minutos que tardaría SAS."""
    causa = ""
    abiertos = []
    for host in s.hosts:
        try:
            socket.create_connection((host, s.puerto), ESPERA_RED).close()
            abiertos.append(host)
        except socket.gaierror:
            causa = causa or "la red no conoce ese nombre de servidor"
        except TimeoutError:
            causa = causa or f"no contestó en {ESPERA_RED} segundos"
        except OSError:
            causa = causa or "rechazó la conexión"
    if abiertos:
        return abiertos
    que_paso = f"No se llega al servidor de SAS_HOST por el puerto {s.puerto}: {causa}."
    if s.puerto in OTROS_PUERTOS:
        raise puerto_de_otro(s.puerto, que_paso, si_es="conecta la VPN")
    raise SASNoDisponible(
        que_paso,
        "Conecta la VPN y vuelve a intentar. Si Enterprise Guide sí conecta, corre ahí  "
        "%put &SYSTCPIPHOSTNAME;  y escribe ese nombre en SAS_HOST. SAS_PUERTO es el del Workspace "
        "Server (8591), no el 8561 ni el 8581.",
    )


def puerto_de_otro(
    puerto: int, que_paso: str, antes: str = "", si_es: str = ""
) -> ErrorConfiguracion:
    """Un fallo con uno de ``OTROS_PUERTOS``: el puerto va primero, porque repetir no sirve."""
    que_hacer = (
        f"{antes}Pon SAS_PUERTO={PUERTO} en .env y prueba otra vez. Si tampoco sirve, pide el "
        "puerto al administrador de SAS: lo ve en SAS Management Console."
    )
    return ErrorConfiguracion(
        f"El puerto {puerto} suele ser {OTROS_PUERTOS[puerto]}, no el que usa saspy. El de saspy "
        f"es el del Workspace Server, casi siempre {PUERTO}. {que_paso}",
        f"{que_hacer} Si en tu empresa sí es el {puerto}, {si_es}." if si_es else que_hacer,
    )


# --- el proceso hijo ----------------------------------------------------------------------------


class Trabajador:
    """El proceso que tiene la sesión de SAS: un renglón JSON por pedido y otro por respuesta."""

    def __init__(self) -> None:
        entorno = dict(os.environ)
        paquete = str(Path(__file__).resolve().parents[2])
        entorno["PYTHONPATH"] = os.pathsep.join(
            [paquete, *filter(None, [os.environ.get("PYTHONPATH")])]
        )
        if _EN_WINDOWS:
            aparte: dict[str, Any] = {
                "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
            }
        else:
            aparte = {"start_new_session": True}
        # -P: que un saspy.py o json.py de la carpeta actual no reemplace al verdadero.
        self._proceso = subprocess.Popen(
            [sys.executable, "-P", "-X", "utf8", "-m", "mlsas.sas.trabajador"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=entorno,
            **aparte,
        )
        self._respuestas: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        threading.Thread(target=self._escuchar, daemon=True).start()
        self.motivo = ""  # por qué ya no sirve

    def _escuchar(self) -> None:
        assert self._proceso.stdout is not None
        with self._proceso.stdout as salida:
            for renglon in salida:
                self._respuestas.put(renglon)
        self._respuestas.put(b"")

    def pedir(self, op: str, limite: float, **args: Any) -> Any:
        """Espera hasta ``limite`` segundos; al vencerse mata al hijo y con él a Java."""
        if self.motivo:
            raise ErrorSAS(f"La sesión de SAS ya no está abierta: {self.motivo}.", "Abre otra.")
        pedido = json.dumps({"op": op, "args": args}, ensure_ascii=False) + "\n"
        try:
            assert self._proceso.stdin is not None
            self._proceso.stdin.write(pedido.encode("utf-8"))
            self._proceso.stdin.flush()
            renglon = self._esperar(limite)
        except queue.Empty:
            self.matar(f"no contestó en {limite:g} segundos")
            abriendo = op == "abrir"
            raise SASNoDisponible(
                f"SAS no contestó en {limite:g} segundos y se cortó la sesión.",
                "Intenta más tarde. Si siempre pasa, sube "
                + (
                    "SAS_LIMITE_ABRIR en .env y avisa al administrador de SAS."
                    if abriendo
                    else "SAS_LIMITE_PASO en .env, o divide el programa en pasos más cortos."
                ),
            ) from None
        except OSError:
            renglon = b""
        except BaseException:  # Ctrl+C o SIGTERM: la respuesta pendiente ya no se puede emparejar
            self.matar("se interrumpió")
            raise
        if not renglon:
            self.matar("el proceso que habla con SAS terminó de golpe")
            raise SASNoDisponible(
                "El proceso que habla con SAS terminó de golpe.",
                "Repite el comando. Si vuelve a pasar, corre: mlsas diagnostico",
            )
        respuesta = json.loads(renglon)
        if "error" in respuesta:
            raise _error(respuesta["error"])
        return respuesta["ok"]

    def _esperar(self, limite: float) -> bytes:
        """De a un segundo: en Windows, Ctrl+C no interrumpe una espera larga."""
        fin = time.monotonic() + limite
        while (queda := fin - time.monotonic()) > 0:
            try:
                return self._respuestas.get(timeout=min(1.0, queda))
            except queue.Empty:
                pass
        raise queue.Empty

    def cerrar(self) -> None:
        if self.motivo:
            return
        try:
            self.pedir("cerrar", _CERRAR)
            self._proceso.wait(_CERRAR)
        except (ErrorMLSAS, subprocess.TimeoutExpired):
            pass
        self.matar("ya se cerró")

    def matar(self, motivo: str) -> None:
        """Termina el hijo y todo lo que abrió. SAS puede tardar en notar que ya no hay nadie."""
        self.motivo = self.motivo or motivo
        if self._proceso.poll() is None:
            if _EN_WINDOWS:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(self._proceso.pid)],
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                try:
                    os.killpg(self._proceso.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            self._proceso.wait(_CERRAR)
        if self._proceso.stdin is not None:
            try:
                self._proceso.stdin.close()
            except OSError:
                pass


def _error(datos: dict[str, str]) -> ErrorMLSAS:
    clase = getattr(errores, datos.get("clase", ""), ErrorSAS)
    if clase is errores.DependenciaFaltante:  # se construye con otros argumentos
        clase = ErrorConfiguracion
    return clase(datos.get("mensaje", ""), datos.get("que_hacer", ""))


# --- la sesión ----------------------------------------------------------------------------------


class SesionSaspy(Sesion):
    """SAS 9.4 por COM o por IOM. Los datos viajan en Parquet por archivos que se borran siempre."""

    def __init__(self, p: Proyecto | None = None) -> None:
        self._limite = segundos("SAS_LIMITE_PASO", 3600)
        limite_abrir = segundos("SAS_LIMITE_ABRIR", 120)
        self._temporal = p.estado / "tmp" if p is not None else None
        self._hijo = Trabajador()
        try:
            datos = self._hijo.pedir(
                "abrir", limite_abrir, proyecto=str(p.raiz) if p is not None else None
            )
        except BaseException as error:
            self._hijo.matar("no se pudo abrir")
            if por_el_puerto := _por_el_puerto(error):
                raise por_el_puerto from error
            raise
        self.metodo = datos["metodo"]
        self.version = datos["version"]
        self.codificacion = datos["codificacion"]

    @classmethod
    def desde_entorno(cls, p: Proyecto | None = None) -> SesionSaspy:
        return cls(p)

    def _pedir(self, op: str, **args: Any) -> Any:
        return self._hijo.pedir(op, self._limite, **args)

    @contextmanager
    def _archivo(self) -> Iterator[Path]:
        if self._temporal is not None:
            self._temporal.mkdir(parents=True, exist_ok=True)
        carpeta = Path(tempfile.mkdtemp(prefix="sas-", dir=self._temporal))
        try:
            yield carpeta / "datos.parquet"
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)

    def enviar(self, codigo: str) -> str:
        return self._pedir("enviar", codigo=codigo)["bitacora"]

    def leer(
        self, libreria: str, tabla: str, columnas: list[str] | None = None, donde: str = ""
    ) -> pd.DataFrame:
        import pandas as pd

        with self._archivo() as archivo:
            datos = self._pedir(
                "leer",
                libreria=libreria,
                tabla=tabla,
                columnas=columnas,
                donde=donde,
                destino=str(archivo),
            )
            df = pd.read_parquet(archivo)
        if len(df) != datos["filas"]:
            raise ErrorSAS(f"{libreria}.{tabla} llegó incompleta.", "Repite el comando.")
        return df

    def subir(self, df: pd.DataFrame, libreria: str, tabla: str) -> None:
        with self._archivo() as archivo:
            df.to_parquet(archivo, index=False)
            self._pedir("subir", archivo=str(archivo), libreria=libreria, tabla=tabla)

    def librerias(self) -> list[str]:
        return self._pedir("librerias")

    def tablas(self, libreria: str) -> list[dict[str, Any]]:
        return self._pedir("tablas", libreria=libreria)

    def columnas(self, libreria: str, tabla: str) -> list[dict[str, Any]]:
        return self._pedir("columnas", libreria=libreria, tabla=tabla)

    def cerrar(self) -> None:
        self._hijo.cerrar()


# --- traducir los mensajes de saspy -------------------------------------------------------------

_CLAVE_MALA = (
    ErrorConexion,
    "SAS rechazó el usuario o la clave.",
    "No repitas el intento: varios seguidos bloquean la cuenta. Prueba la misma clave en "
    "Enterprise Guide. Si ahí funciona, escribe el usuario como DOMINIO\\usuario o, "
    "con iom, define SAS_APPSERVER.",
)
_SIN_SERVIDOR = (
    SASNoDisponible,
    "No hay un servidor de SAS en ese servidor y puerto.",
    "Revisa la VPN, SAS_HOST y SAS_PUERTO (Workspace Server: 8591; no 8561 ni 8581).",
)
_SIN_RED = (
    SASNoDisponible,
    "No se llega al servidor de SAS.",
    "Conecta la VPN y vuelve a intentar. Si ya está conectada, revisa SAS_HOST y SAS_PUERTO.",
)
_SIN_CLASE = (
    ErrorConfiguracion,
    "No están instalados los componentes COM de SAS para este Python.",
    "Los instalan Enterprise Guide o SAS Integration Technologies Client. También puedes usar "
    "Java con SAS_METODO=iom.",
)
_SIN_CIFRADO = (
    ErrorConfiguracion,
    "El servidor cifra con AES y a saspy le faltan tres archivos de SAS.",
    "Copia sas.rutil.jar, sas.rutil.nls.jar y sastpj.rutil.jar desde SASHome (carpeta "
    "SASVersionedJarRepository) a la carpeta saspy/java/iomclient de tu Python.",
)
_OTRO_PROGRAMA = (
    ErrorConfiguracion,
    "En ese puerto contesta otro programa, no el Workspace Server de SAS.",
    f"Confirma SAS_PUERTO con el administrador; normalmente es {PUERTO}.",
)
_JAVA = (
    ErrorConfiguracion,
    "Java no arrancó o se cerró antes de conectar.",
    "Pon en SAS_JAVA la ruta completa del programa java (versión 8 o más nueva).",
)
_SIN_CREDENCIALES = (
    "Escribe SAS_USUARIO y SAS_CLAVE en .env, o guárdalos en el archivo authinfo y pon "
    "SAS_AUTHKEY=default."
)
_EN_SASCFG = {
    "SAS_HOST": "iomhost",
    "SAS_PUERTO": "iomport",
    "SAS_JAVA": "java",
    "SAS_APPSERVER": "appserver",
}
# El orden importa: saspy agrega al final textos genéricos sobre Java aunque la causa sea otra.
_PISTAS: tuple[tuple[str, tuple[type[ErrorSAS] | type[ErrorConfiguracion], str, str]], ...] = (
    (
        "0x80070532",
        (
            ErrorConexion,
            "La clave de SAS venció.",
            "Cámbiala como siempre y actualiza .env o el archivo authinfo.",
        ),
    ),
    (
        "-2147023566",
        (
            ErrorConexion,
            "La clave de SAS venció.",
            "Cámbiala como siempre y actualiza .env o el archivo authinfo.",
        ),
    ),
    ("password is incorrect", _CLAVE_MALA),
    ("0x8007052E", _CLAVE_MALA),
    ("-2147023570", _CLAVE_MALA),
    (
        "0x80070005",
        (
            ErrorConexion,
            "La cuenta no tiene permiso para abrir sesiones de SAS.",
            "Pide al administrador permiso para usar el Workspace Server.",
        ),
    ),
    (
        "-2147024891",
        (
            ErrorConexion,
            "La cuenta no tiene permiso para abrir sesiones de SAS.",
            "Pide al administrador permiso para usar el Workspace Server.",
        ),
    ),
    ("No server is available at that port", _SIN_SERVIDOR),
    ("0x8004274D", _SIN_SERVIDOR),
    ("-2147211443", _SIN_SERVIDOR),
    ("machine name is not valid", _SIN_RED),
    # COM termina con el código de red de Windows, como el de arriba (10061, conexión rechazada):
    # 10060 es que no contestó y 11001, que nadie conoce ese nombre.
    ("0x8004274C", _SIN_RED),
    ("-2147211444", _SIN_RED),
    ("0x80042AF9", _SIN_RED),
    ("-2147210503", _SIN_RED),
    ("status from the peer", _OTRO_PROGRAMA),
    ("encryption algorithms", _SIN_CIFRADO),
    ("encryption key exchange", _SIN_CIFRADO),
    (
        "security package",
        (ErrorConfiguracion, "Falta sspiauth.dll para entrar con Windows.", "Usa usuario y clave."),
    ),
    (
        "could not create a tunnel",
        (
            ErrorConfiguracion,
            "Una variable de entorno interfiere.",
            "Borra la variable SAS_IOM_PROXYLIST.",
        ),
    ),
    ("Class not registered", _SIN_CLASE),
    ("Invalid class string", _SIN_CLASE),
    ("Provider cannot be found", _SIN_CLASE),
    ("-2147221005", _SIN_CLASE),
    ("-2147221164", _SIN_CLASE),
    (
        "name 'dynamic' is not defined",
        (
            ErrorConfiguracion,
            "Falta el paquete pywin32.",
            "Instálalo con: python -m pip install pywin32",
        ),
    ),
    (
        "unexpected keyword argument 'file'",
        (
            ErrorConfiguracion,
            "El archivo de SAS_CFGFILE bloquea la conexión por COM.",
            "Agrégale: SAS_config_options = {'lock_down': False, 'prompt': False}",
        ),
    ),
    (
        "OMR User id provided",
        (
            ErrorConfiguracion,
            "El archivo de SAS_CFGFILE no trae usuario.",
            _SIN_CREDENCIALES,
        ),
    ),
    (
        "User password provided",
        (
            ErrorConfiguracion,
            "El archivo de SAS_CFGFILE no trae clave.",
            _SIN_CREDENCIALES,
        ),
    ),
    (
        "Did not find key",
        (
            ErrorConfiguracion,
            "El archivo authinfo no tiene la clave pedida.",
            "Revisa que la primera palabra de la línea sea el 'authkey'.",
        ),
    ),
    (
        "SAS Config name provided",
        (
            ErrorConfiguracion,
            "SAS_CFGNAME no está en el archivo de SAS_CFGFILE.",
            "Escribe uno de los nombres de SAS_config_names.",
        ),
    ),
    (
        "can only concatenate str",
        (
            ErrorConfiguracion,
            "El archivo de SAS_CFGFILE tiene varias configuraciones.",
            "Di cuál usar con SAS_CFGNAME.",
        ),
    ),
    (
        "SASConfigNotValidError",
        (
            ErrorConfiguracion,
            "El archivo de SAS_CFGFILE no es válido.",
            "Compáralo con el ejemplo de saspy.",
        ),
    ),
    (
        "SyntaxError",
        (
            ErrorConfiguracion,
            "El archivo de SAS_CFGFILE tiene un error de Python.",
            "Pruébalo con: python ruta\\sascfg_personal.py",
        ),
    ),
    ("Attempted to run program", _JAVA),
)


def explicar(texto: str) -> ErrorMLSAS:
    """El error del kit que corresponde a lo que saspy escribió al fallar la conexión."""
    minusculas = texto.lower()
    for pista, (clase, mensaje, que_hacer) in _PISTAS:
        if pista.lower() in minusculas:
            return clase(mensaje, _en_su_archivo(que_hacer))
    return ErrorConexion(
        "SAS no abrió la sesión y no dijo una causa conocida.",
        "Antes de repetir, entra a Enterprise Guide con ese usuario: si la clave está mal, varios "
        "intentos bloquean la cuenta. Con MLSAS_DEPURAR=1 se ve el mensaje completo de saspy; "
        "revísalo antes de compartirlo.",
    )


def _en_su_archivo(consejo: str) -> str:
    """Con ``cfg``, el servidor y Java no salen de .env sino del archivo de la persona."""
    if metodo_configurado() != "cfg":
        return consejo
    suyo = re.sub("|".join(_EN_SASCFG), lambda x: f"'{_EN_SASCFG[x[0]]}'", consejo)
    return consejo if suyo == consejo else f"{suyo} Eso se cambia en tu sascfg_personal.py."


def es_falta_de_clase(error: ErrorMLSAS) -> bool:
    return error.mensaje == _SIN_CLASE[1]


def _por_el_puerto(error: BaseException) -> ErrorConfiguracion | None:
    """El mismo fallo, contado por el puerto si es uno de ``OTROS_PUERTOS``; si no, ``None``."""
    con_el_servidor = isinstance(error, (ErrorConexion, SASNoDisponible)) or (
        isinstance(error, ErrorMLSAS) and error.mensaje in (_OTRO_PROGRAMA[1], _SIN_CIFRADO[1])
    )
    # Lo demás es de este equipo (un dato que falta, Java), y con 'cfg' el puerto no sale de .env.
    if not con_el_servidor or elegir_metodo()[0] == "cfg":
        return None
    puerto = servidor().puerto
    if puerto not in OTROS_PUERTOS:
        return None
    antes = (
        "Antes de repetir, entra a Enterprise Guide con ese usuario: si la clave está mal, varios "
        "intentos bloquean la cuenta. "
    )
    return puerto_de_otro(puerto, error.mensaje, antes if isinstance(error, ErrorConexion) else "")


def tapar(texto: str, secretos: Iterable[str]) -> str:
    """Quita servidor, usuario y clave de un texto."""
    texto = re.sub(r'(?i)((?:server|user(?: id)?)\s+")[^"]+(")', r"\1<oculto>\2", texto)
    formas = {f for s in secretos if s for f in (s, repr(s)[1:-1], json.dumps(s)[1:-1])}
    for forma in sorted(formas, key=len, reverse=True):
        # Un usuario o una clave muy cortos aparecen dentro de palabras normales.
        patron = re.escape(forma)
        texto = re.sub(rf"(?<!\w){patron}(?!\w)" if len(forma) < 4 else patron, "<oculto>", texto)
    return texto
