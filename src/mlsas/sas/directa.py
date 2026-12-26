"""La sesión de saspy, dentro del proceso hijo. Nadie más importa saspy.

COM e IOM leen distinto (fechas, horas, vacíos) y saspy a veces devuelve otra tabla o menos filas
sin avisar. Por eso los datos van siempre por el mismo camino: SAS escribe un texto en WORK con
los números crudos, el archivo se baja, y aquí se convierte a Parquet con tipos explícitos y se
cuentan las filas.
"""

from __future__ import annotations

import contextlib
import csv
import io
import logging
import os
import re
import runpy
import sys
import traceback
import uuid
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from ..config import Proyecto
from ..errores import (
    DependenciaFaltante,
    ErrorConfiguracion,
    ErrorMLSAS,
    ErrorSAS,
    SASNoDisponible,
)
from ..salida import carpeta_temporal, insistir
from . import bitacora, conexion
from .conexion import variable
from .sesion import Sesion, nombre_valido

if TYPE_CHECKING:
    import pandas as pd
    import pyarrow as pa

_DIA = 86_400
_DE_1960_A_1970 = 315_619_200
_PRIMERO, _ULTIMO = -11_928_470_400, 253_717_919_999  # 1582-01-01 y 9999-12-31, desde 1960
_BLOQUE = 1 << 20
_RENGLON = 1_048_576
_FILAS = re.compile(r"(?m)^MLSAS_FILAS=(\d+) MLSAS_FIN")
_LIMITE_ERRORES = re.compile(r"(?m)^ERROR(?=: Limit set by ERRORS= option)")
_HORAS = {"TIME", "TOD", "HHMM", "HOUR", "MMSS", "TIMEAMPM", "E8601TM", "B8601TM", "NLTIME"}
_FECHAS_HORA = {
    "DATETIME",
    "DATEAMPM",
    "DTDATE",
    "DTMONYY",
    "DTYEAR",
    "DTWKDATX",
    "MDYAMPM",
    "E8601DT",
    "B8601DT",
    "E8601DN",
    "B8601DN",
    "NLDATM",
}
_FECHAS = re.compile(
    r"(?:NL)?DATE[JLSW]?|JULIAN|JULDAY|MON(?:YY|NAME|TH)|YEAR|DAY|QTRR?|WEEK(?:DATE|DATX|DAY|[UVW])"
    r"|DOWNAME|WORDDAT[EX]|(?:DDMMYY|MMDDYY|YYMMDD|YYMM|MMYY|YYQR?)[BCDNPS]?|YYMON"
    r"|[EB]8601DA|EURDFD[DENT]|NLDATE\w*"
)


class Campo(NamedTuple):
    nombre: str
    clase: str  # "texto", "numero", "fecha", "fechahora" u "hora"


def clase_de(tipo: str, formato: str) -> str:
    """Una fecha de SAS es un número: sólo su formato dice que lo es."""
    if tipo == "char":
        return "texto"
    nombre = re.sub(r"\d*(?:\.\d*)?$", "", formato.strip().upper())
    if nombre in _HORAS:
        return "hora"
    if nombre in _FECHAS_HORA:
        return "fechahora"
    return "fecha" if _FECHAS.fullmatch(nombre) else "numero"


# --- abrir --------------------------------------------------------------------------------------


class _Mensajes(logging.Handler):
    """saspy cuenta la causa de un fallo sólo en su registro, junto con servidor y usuario."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lineas: list[str] = []

    def emit(self, registro: logging.LogRecord) -> None:
        self.lineas = [*self.lineas[-200:], registro.getMessage()]


def cfg_propia(p: Proyecto | None) -> tuple[Path, str]:
    """El ``sascfg_personal.py`` de la persona y el nombre de la configuración que usa."""
    indicada = variable("SAS_CFGFILE")
    ruta = Path(indicada or "~/.config/saspy/sascfg_personal.py").expanduser()
    if p is not None:
        ruta = p.raiz / ruta
    if not ruta.is_file() or ruta.suffix != ".py":
        raise ErrorConfiguracion(
            "SAS_CFGFILE no apunta a un archivo .py que exista."
            if indicada
            else "SAS_METODO=cfg necesita SAS_CFGFILE.",
            "Pon en .env la ruta completa de tu sascfg_personal.py. Te la dice el Python donde ya "
            'funciona: python -c "import saspy; print(saspy.SAScfg)"',
        )
    return ruta.absolute(), variable("SAS_CFGNAME")


def abrir(p: Proyecto | None = None) -> SesionDirecta:
    """Abre con el método que toque. Con ``auto`` pasa de COM a IOM sólo si COM no está."""
    metodo, _ = conexion.elegir_metodo()
    try:
        import saspy  # noqa: F401
    except ImportError:
        raise DependenciaFaltante(
            "saspy", "conectarse a SAS", 'python -m pip install "kit-ml-sas[sas]"'
        ) from None
    if metodo == "cfg":
        return _abrir_cfg(p)
    s = conexion.servidor()
    # Que Java y lo demás que se abra no reciba la clave en su entorno.
    os.environ.pop("SAS_CLAVE", None)
    java = conexion.buscar_java() if metodo == "iom" else ""
    hosts = conexion.probar_red(s)
    if metodo == "com":
        try:
            return _abrir_com(s, hosts[0])
        except ErrorMLSAS as error:
            if conexion.metodo_configurado() != "auto" or not conexion.es_falta_de_clase(error):
                raise
            print("COM no está instalado; se intenta con Java (IOM).", file=sys.stderr)
            java = conexion.buscar_java()
    return _abrir_iom(s, hosts, java)


def _abrir_com(s: conexion.Servidor, host: str) -> SesionDirecta:
    datos = {"provider": "sas.iomprovider", "iomhost": host, "iomport": s.puerto}
    _opcionales(datos, class_id="SAS_CLASS_ID", encoding="SAS_ENCODING")
    return _iniciar(datos | {"omruser": s.usuario, "omrpw": s.clave})


def _abrir_iom(s: conexion.Servidor, hosts: list[str], java: str) -> SesionDirecta:
    datos = {"java": java, "iomhost": hosts, "iomport": s.puerto, "timeout": 60}
    _opcionales(datos, appserver="SAS_APPSERVER", encoding="SAS_ENCODING")
    return _iniciar(datos | {"omruser": s.usuario, "omrpw": s.clave})


def _opcionales(datos: dict[str, Any], **variables: str) -> None:
    datos |= {clave: variable(v) for clave, v in variables.items() if variable(v)}


_CFG: dict[str, Any] = {}


def _iniciar(datos: dict[str, Any], **ademas: Any) -> SesionDirecta:
    """saspy sólo acepta un archivo; éste lee los datos de la memoria: la clave no va al disco."""
    hosts = datos.get("iomhost") or []
    conexion.ocultar(*([hosts] if isinstance(hosts, str) else hosts))
    claves = ("omruser", "omrpw", "user", "pw")
    conexion.ocultar(*(str(datos[c]) for c in claves if datos.get(c)))
    opciones = {**(ademas.get("SAS_config_options") or {}), "verbose": False, "prompt": False}
    # Con lock_down en True, saspy no logra conectar por COM.
    ademas["SAS_config_options"] = opciones | {"lock_down": False}
    _CFG.clear()
    _CFG.update(ademas, SAS_config_names=["mlsas"], mlsas=datos)
    with carpeta_temporal() as carpeta:
        puente = carpeta / "sascfg_mlsas.py"
        puente.write_text(f"from {__name__} import _CFG\nglobals().update(_CFG)\n", "utf-8")
        return SesionDirecta(puente)


# --- el sascfg_personal.py de la persona ---------------------------------------------------------


def _abrir_cfg(p: Proyecto | None) -> SesionDirecta:
    ruta, nombre = cfg_propia(p)
    todo = _ejecutar(ruta)
    nombres = todo.get("SAS_config_names") or []
    if not nombre and len(nombres) > 1:
        raise ErrorConfiguracion(
            "El archivo de SAS_CFGFILE tiene varias configuraciones.",
            "Di cuál usar con SAS_CFGNAME.",
        )
    suyo = todo.get(nombre or "".join(nombres))
    if (nombre and nombre not in nombres) or not isinstance(suyo, dict):
        raise ErrorConfiguracion(
            "SAS_CFGNAME no está en el archivo de SAS_CFGFILE.",
            "Escribe uno de los nombres de SAS_config_names.",
        )
    suyo = _con_java(_con_credenciales(suyo), ruta.parent)
    os.environ.pop("SAS_CLAVE", None)
    return _iniciar(suyo, **{k: v for k, v in todo.items() if not k.startswith("__")})


def _ejecutar(ruta: Path) -> dict[str, Any]:
    """Lo que define el archivo de la persona, corrido en su lugar.

    saspy corre una copia en otra carpeta, y ahí el archivo no encuentra a sus vecinos.
    """
    sys.path.append(str(ruta.parent))
    try:
        # Nada de lo que diga se muestra: por una ruta con una sola barra, Python avisa copiando
        # la línea entera, y ahí puede ir la clave.
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return runpy.run_path(str(ruta))
    except Exception as error:
        pasos = traceback.walk_tb(error.__traceback__)
        lineas = [n for marco, n in pasos if marco.f_code.co_filename == str(ruta)]
        linea = lineas[-1] if lineas else getattr(error, "lineno", None)
        raise ErrorConfiguracion(
            f"El archivo de SAS_CFGFILE falla{f' en la línea {linea}' if linea else ''} "
            f"({type(error).__name__}).",
            "Pruébalo con: python ruta\\sascfg_personal.py",
        ) from None


def _con_credenciales(suyo: dict[str, Any]) -> dict[str, Any]:
    """Completa el usuario y la clave si faltan: saspy los pediría por un teclado que aquí no hay.

    Si el archivo trae los dos, se usan ésos aunque en .env haya otros.
    """
    usuario, clave = suyo.get("omruser") or suyo.get("user"), suyo.get("omrpw") or suyo.get("pw")
    if suyo.get("sspi") or (usuario and clave):
        return suyo
    if llave := suyo.get("authkey") or variable("SAS_AUTHKEY"):
        usuario, clave = conexion.de_authinfo(llave)
    else:
        usuario = variable("SAS_USUARIO") or usuario
        clave = os.environ.get("SAS_CLAVE") or clave
    faltan = [n for n, v in (("SAS_USUARIO", usuario), ("SAS_CLAVE", clave)) if not v]
    if faltan and suyo.get("iomhost"):
        que = " ni ".join(n.removeprefix("SAS_").lower() for n in faltan)
        raise ErrorConfiguracion(
            f"El archivo de SAS_CFGFILE no trae {que}.",
            f"Escribe {' y '.join(faltan)} en .env, o guarda usuario y clave en el archivo "
            "authinfo y pon SAS_AUTHKEY=default.",
        )
    # IOM y COM los leen con unos nombres, y SAS Viya con otros.
    mios = {"omruser": usuario, "user": usuario, "omrpw": clave, "pw": clave}
    suyo = {k: v for k, v in suyo.items() if k != "authkey"}  # ya se leyó
    return suyo | {k: v for k, v in mios.items() if v}


def _con_java(suyo: dict[str, Any], carpeta: Path) -> dict[str, Any]:
    """Los .jar de este saspy, y después los que agregó la persona.

    Con el saspyiom.jar de otra versión la conexión se queda colgada, y un classpath escrito a mano
    apunta al saspy de siempre. Los del cifrado AES no vienen con saspy: si el archivo está en la
    carpeta de aquel saspy, ahí mismo pueden estar.
    """
    if not suyo.get("java"):
        return suyo
    import saspy

    java = Path(saspy.__file__).parent / "java"
    propios = [java / "saspyiom.jar", *sorted(java.glob("*/*.jar"))]
    escritos = str(suyo.get("classpath") or "").split(os.pathsep)
    vecinos = [str(j) for j in sorted(carpeta.glob("java/iomclient/*.jar"))]
    nombres = {j.name.lower() for j in propios}
    demas = [j for j in escritos + vecinos if j and Path(j).name.lower() not in nombres]
    return suyo | {"classpath": os.pathsep.join([*map(str, propios), *dict.fromkeys(demas)])}


# --- la sesión ----------------------------------------------------------------------------------


class SesionDirecta(Sesion):
    """saspy por COM o IOM, sólo en el hilo principal (COM lo exige)."""

    def __init__(self, cfg: Path) -> None:
        import saspy
        from saspy.sasexceptions import SASIOConnectionTerminated

        self._cortada = SASIOConnectionTerminated
        self._mensajes = _Mensajes()
        registro = logging.getLogger("saspy")
        registro.handlers, registro.propagate = [self._mensajes], False
        registro.setLevel(logging.INFO)
        try:
            # prompt=False: sin esto preguntaría por el teclado y se quedaría esperando.
            self._sas = saspy.SASsession(cfgfile=str(cfg), prompt=False, results="TEXT")
        except Exception as error:
            texto = "\n".join([*self._mensajes.lineas, f"{type(error).__name__}: {error}"])
            if os.environ.get("MLSAS_DEPURAR"):
                print(conexion.tapar(texto), file=sys.stderr)
            raise conexion.explicar(texto) from None
        self.metodo = str(self._sas.sascfg.mode).lower()
        self.version = str(self._sas.sasver).strip()
        self.codificacion = str(self._sas.sascei).strip()
        # errors=0: con un dato inválido SAS copia la fila completa en la bitácora.
        # nofmterr: un formato propio que falta no debe impedir leer la tabla.
        self.enviar("options errors=0 nofmterr;")

    @property
    def _python(self) -> str:
        return self._sas._io.sascfg.encoding or "utf-8"

    def enviar(self, codigo: str) -> str:
        self._revisar_caracteres(codigo)
        self._sas.check_error_log = False
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # el aviso de «hay un ERROR»: aquí se lee la bitácora
            try:
                texto = self._sas.submit(codigo, results="TEXT")["LOG"]
            except self._cortada:
                raise self._corte() from None
        # Con errors=0, SAS llama ERROR a haber visto un dato inválido, aunque el paso terminó.
        return _LIMITE_ERRORES.sub("WARNING", texto)

    @staticmethod
    def _corte() -> SASNoDisponible:
        return SASNoDisponible(
            "Se cortó la sesión de SAS a la mitad.",
            "Repite el comando. Si siempre es en el mismo paso, puede faltar memoria o tiempo en "
            "el servidor: divídelo o habla con el administrador de SAS.",
        )

    def _revisar_caracteres(self, codigo: str) -> None:
        """Por IOM, un carácter que SAS no conoce deja el envío esperando para siempre."""
        try:
            codigo.encode(self._python)
        except UnicodeEncodeError as error:
            caracter = codigo[error.start]
            raise ErrorSAS(
                f"Línea {codigo.count(chr(10), 0, error.start) + 1}: el carácter {caracter!r} "
                f"(U+{ord(caracter):04X}) no existe en la codificación de SAS "
                f"({self.codificacion}).",
                "Cámbialo por texto simple. Suele pasar al pegar desde Word o un chat: comillas "
                "curvas, flechas, emojis.",
            ) from None

    # --- leer -------------------------------------------------------------------------

    def leer(
        self, libreria: str, tabla: str, columnas: list[str] | None = None, donde: str = ""
    ) -> pd.DataFrame:
        import pandas as pd

        with carpeta_temporal() as carpeta:
            destino = carpeta / "datos.parquet"
            self.bajar(libreria, tabla, destino, columnas, donde)
            return pd.read_parquet(destino)

    def bajar(
        self,
        libreria: str,
        tabla: str,
        destino: Path,
        columnas: list[str] | None = None,
        donde: str = "",
    ) -> int:
        """Deja la tabla en un Parquet y devuelve cuántas filas tiene."""
        libreria, tabla = nombre_valido(libreria), nombre_valido(tabla)
        propias = {
            c["nombre"].upper(): Campo(c["nombre"], clase_de(c["tipo"], c["formato"]))
            for c in self.columnas(libreria, tabla)
        }
        faltan = [c for c in columnas or [] if c.upper() not in propias]
        if faltan:
            raise ErrorSAS(
                f"{libreria}.{tabla} no tiene las columnas {', '.join(faltan)}.",
                f"Mira cuáles hay con: mlsas sas columnas {libreria}.{tabla}",
            )
        campos = [propias[c.upper()] for c in columnas] if columnas else list(propias.values())
        return self._bajar(f"{libreria}.{tabla}", campos, destino, donde)

    def _bajar(self, tabla: str, campos: list[Campo], destino: Path, donde: str = "") -> int:
        """SAS escribe el texto, se baja, se convierte y se comprueba el número de filas."""
        crudo = destino.with_name(f"{destino.name}.txt")
        remoto = self._remoto()
        try:
            filas = self._escribir_en_sas(tabla, campos, remoto, donde)
            if filas is None or not self._descargar(remoto, crudo):
                print(
                    f"No se pudo pasar {tabla} por un archivo de SAS; se intenta con la lectura "
                    "normal de saspy, que es más lenta.",
                    file=sys.stderr,
                )
                return self._por_saspy(tabla, campos, destino, donde)
            llegaron = _escribir_parquet(_bloques(crudo, campos, filas), campos, destino)
        finally:
            insistir(lambda: crudo.unlink(missing_ok=True))
            self._borrar(remoto)
        _exigir_filas(tabla, filas, llegaron)
        return filas

    def _escribir_en_sas(
        self, tabla: str, campos: list[Campo], remoto: str, donde: str
    ) -> int | None:
        """Filas escritas, o ``None`` si el programa falló."""
        texto = self.enviar(programa_leer(tabla, campos, remoto, donde))
        m = _FILAS.search(texto)
        return None if bitacora.leer(texto).errores or m is None else int(m[1])

    def _por_saspy(self, tabla: str, campos: list[Campo], destino: Path, donde: str) -> int:
        copia = "_MLSAS_COPIA"
        # Si la copia fallara, saspy por COM devolvería la de la lectura anterior: se borra antes.
        self.enviar(f"proc datasets lib=work nolist nowarn; delete {copia} _saspy_sd2df; quit;")
        # Sin formatos: por COM, saspy convierte mal la fecha 1960-01-01.
        self.ejecutar(
            f"data work.{copia};\n  set {tabla}({_opciones(campos, donde)});\n"
            f"  format _all_;\nrun;\n",
            f"la lectura de {tabla}",
        )
        try:
            texto = self.enviar(
                f"proc sql noprint; select count(*) format=20. into :_mlsas_n trimmed "
                f"from work.{copia}; quit;\n%put MLSAS_FILAS=&_mlsas_n MLSAS_FIN;"
            )
            m = _FILAS.search(texto)
            if m is None:
                raise ErrorSAS(f"No se pudieron contar las filas de {tabla}.")
            filas, df = int(m[1]), None
            if filas:  # por COM, saspy falla con una tabla vacía
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    df = self._sas.sd2df(copia, "work")
                if df is None:
                    raise ErrorSAS(f"saspy no devolvió los datos de {tabla}.", "Repite el comando.")
            llegaron = _escribir_parquet(_de_pandas(df, campos), campos, destino)
        finally:
            self.enviar(f"proc sql; drop table work.{copia}; quit;")
        _exigir_filas(tabla, filas, llegaron)
        return filas

    # --- archivos en el servidor --------------------------------------------------------

    def _remoto(self) -> str:
        """Dentro de WORK: SAS lo borra al cerrar aunque algo falle."""
        return f"{self._sas.workpath.rstrip(chr(47) + chr(92))}{self._sas.hostsep}" + (
            f"mlsas_{uuid.uuid4().hex[:8]}.txt"
        )

    def _borrar(self, remoto: str) -> None:
        self.enviar(
            f"filename _mlsas '{_sas(remoto)}';\n"
            "data _null_; if fexist('_mlsas') then _r = fdelete('_mlsas'); run;\n"
            "filename _mlsas clear;"
        )

    def _descargar(self, remoto: str, local: Path) -> bool:
        espacio = getattr(self._sas._io, "workspace", None)
        if espacio is None:
            try:
                return bool(self._sas.download(str(local), remoto)["Success"])
            except self._cortada:
                raise self._corte() from None
        # saspy pide 2 KB por llamada y junta todo en memoria: por una VPN serían horas.
        try:
            ref = espacio.FileService.AssignFileref("mlsas", "DISK", remoto, "", "")[0]
            flujo = ref.OpenBinaryStream(1)
            try:
                with local.open("wb") as salida:
                    while parte := bytes(flujo.Read(_BLOQUE)):
                        salida.write(parte)
            finally:
                flujo.Close()
                espacio.FileService.DeassignFileref(ref.FilerefName)
        except Exception as error:  # pywin32 lanza com_error, que no existe fuera de Windows
            if isinstance(error, OSError):  # el disco de este equipo, no SAS
                raise
            return False
        return True

    # --- subir --------------------------------------------------------------------------

    def subir(self, df: pd.DataFrame, libreria: str, tabla: str) -> None:
        from .simulador import _columna_de

        destino = f"{nombre_valido(libreria)}.{nombre_valido(tabla)}"
        columnas, valores = [], []
        for nombre in df.columns:
            nombre_valido(str(nombre))
            columna, lista = _columna_de(str(nombre), df[nombre])
            if columna.clase == "char":
                lista = [None if v is None else re.sub(r"[\t\r\n]", " ", v) for v in lista]
                columna.largo = self._largo(str(nombre), lista)
            else:
                lista = [None if v is None else repr(float(v)) for v in lista]
            columnas.append(columna)
            valores.append(lista)
        if len({c.nombre.upper() for c in columnas}) != len(columnas):
            raise ErrorSAS(f"{destino} tendría columnas con el mismo nombre.")
        with carpeta_temporal() as carpeta:
            local, remoto = carpeta / "datos.txt", self._remoto()
            with local.open("w", encoding="utf-8", newline="") as salida:
                escritor = csv.writer(salida, delimiter="\t", lineterminator="\n")
                escritor.writerows(
                    ["" if v is None else v for v in fila] for fila in zip(*valores, strict=True)
                )
            try:
                if len(df) and not self._sas.upload(str(local), remoto)["Success"]:
                    raise ErrorSAS(
                        "No se pudo subir el archivo a SAS.",
                        "Revisa con el administrador que la cuenta pueda escribir en WORK.",
                    )
                texto = self.enviar(programa_subir(destino, columnas, remoto, bool(len(df))))
            finally:
                self._borrar(remoto)
        leida = bitacora.leer(texto)
        if leida.errores:
            raise ErrorSAS(
                f"SAS no pudo crear {destino}:\n" + "\n".join(leida.errores[:5]),
                "Revisa el permiso de escritura y que nadie tenga abierta la tabla.",
            )
        m = _FILAS.search(texto)
        if m is None or int(m[1]) != len(df):
            raise ErrorSAS(
                f"{destino} no quedó con las {len(df):,} filas enviadas.", "Repite el comando."
            )

    def _largo(self, nombre: str, valores: list[str | None]) -> int:
        """Los largos de SAS se cuentan en bytes de su codificación, no en letras."""
        largo = 1
        for valor in valores:
            if valor is not None:
                try:
                    largo = max(largo, len(valor.encode(self._python)))
                except UnicodeEncodeError as error:
                    raise ErrorSAS(
                        f"La columna {nombre} tiene un carácter (U+{ord(valor[error.start]):04X}) "
                        f"que no existe en la codificación de SAS ({self.codificacion}).",
                        "Reemplázalo antes de publicar.",
                    ) from None
        if largo > 32_767:
            raise ErrorSAS(f"La columna {nombre} tiene un texto de más de 32,767 bytes.")
        return largo

    # --- diccionario --------------------------------------------------------------------

    def _diccionario(self, consulta: str, campos: list[Campo]) -> list[dict[str, Any]]:
        """``libname=`` va con el valor literal: con UPCASE() SAS abriría todas las librerías."""
        import pyarrow.parquet as pq

        self.ejecutar(
            f"proc sql noprint; create table work._MLSAS_DIC as {consulta}; quit;",
            "la consulta del diccionario",
        )
        with carpeta_temporal() as carpeta:
            destino = carpeta / "dic.parquet"
            self._bajar("WORK._MLSAS_DIC", campos, destino)
            return pq.read_table(destino).to_pylist()

    def librerias(self) -> list[str]:
        filas = self._diccionario(
            "select distinct upcase(libname) as nombre length=8 from dictionary.libnames",
            [Campo("nombre", "texto")],
        )
        return sorted(f["nombre"] for f in filas)

    def tablas(self, libreria: str) -> list[dict[str, Any]]:
        libreria = nombre_valido(libreria)
        filas = self._diccionario(
            # En una base externa SAS no sabe las filas y a veces dice 0.
            "select memname as nombre, memtype as tipo, "
            "case when dbms_memtype ne '' then . else nlobs end as filas, "
            "memlabel as etiqueta, modate as modificada format=datetime20. "
            f"from dictionary.tables where libname='{libreria}' and memtype in ('DATA','VIEW') "
            "and memname ne '_MLSAS_DIC' order by memname",
            [
                Campo("nombre", "texto"),
                Campo("tipo", "texto"),
                Campo("filas", "numero"),
                Campo("etiqueta", "texto"),
                Campo("modificada", "fechahora"),
            ],
        )
        if not filas and libreria not in self.librerias():
            raise ErrorSAS(
                f"La librería {libreria} no está asignada en esta sesión.",
                "Mira cuáles hay con: mlsas sas librerias. En Enterprise Guide se asignan solas "
                "al entrar; aquí puede hacer falta un LIBNAME o pedirla al administrador.",
            )
        return [
            f
            | {
                "etiqueta": f["etiqueta"] or "",
                "filas": None if f["filas"] is None or f["filas"] < 0 else int(f["filas"]),
                "modificada": f["modificada"].isoformat(timespec="seconds")
                if f["modificada"]
                else "",
            }
            for f in filas
        ]

    def columnas(self, libreria: str, tabla: str) -> list[dict[str, Any]]:
        libreria, tabla = nombre_valido(libreria), nombre_valido(tabla)
        filas = self._diccionario(
            "select name as nombre, type as tipo, length as largo, format as formato, "
            f"label as etiqueta from dictionary.columns where libname='{libreria}' "
            f"and memname='{tabla}' order by varnum",
            [
                Campo("nombre", "texto"),
                Campo("tipo", "texto"),
                Campo("largo", "numero"),
                Campo("formato", "texto"),
                Campo("etiqueta", "texto"),
            ],
        )
        if not filas:
            raise ErrorSAS(
                f"No existe {libreria}.{tabla}, o la cuenta no la puede ver.",
                f"Mira cuáles hay con: mlsas sas tablas {libreria}",
            )
        return [
            f
            | {
                "largo": int(f["largo"]),
                "formato": f["formato"] or "",
                "etiqueta": f["etiqueta"] or "",
            }
            for f in filas
        ]

    def cerrar(self) -> None:
        if self._sas is not None:
            sas, self._sas = self._sas, None
            sas.endsas()


# --- programas SAS ------------------------------------------------------------------------------


def _sas(texto: str) -> str:
    return texto.replace("'", "''")


def _lista(nombres: list[str], sangria: str = "    ") -> str:
    """Nombres como literales de SAS, en renglones cortos: SAS limita el largo de cada uno."""
    literales = [f"'{_sas(n)}'n" for n in nombres]
    return f"\n{sangria}".join(" ".join(literales[i : i + 6]) for i in range(0, len(literales), 6))


def _opciones(campos: list[Campo], donde: str) -> str:
    filtro = f"\n    where=({donde.strip().rstrip(';')})" if donde.strip() else ""
    return f"keep={_lista([c.nombre for c in campos])}{filtro}"


def programa_leer(tabla: str, campos: list[Campo], remoto: str, donde: str = "") -> str:
    """Un renglón por fila, separado con tabuladores, con los valores crudos."""
    textos = [c.nombre for c in campos if c.clase == "texto"]
    numeros = [c.nombre for c in campos if c.clase != "texto"]
    pasos = []
    if numeros:
        pasos.append(f"format {_lista(numeros)} best32.;")
        # Los faltantes especiales (.A a .Z) pasan a faltante normal.
        pasos += [f"if missing({_lista([n])}) then {_lista([n])} = .;" for n in numeros]
    if textos:
        pasos.append(f"format {_lista(textos)};")  # sin formato: se quiere el código, no su nombre
        pasos += [f"{_lista([n])} = translate({_lista([n])}, '   ', '090A0D'x);" for n in textos]
    return "\n".join(
        [
            "%let _mlsas_n = 0;",
            "data _null_;",
            f"  set {tabla}({_opciones(campos, donde)}) end=_mlsas_fin;",
            f"  file '{_sas(remoto)}' encoding='utf-8' termstr=lf lrecl={_RENGLON} dlm='09'x dsd;",
            *(f"  {p}" for p in pasos),
            f"  put {_lista([c.nombre for c in campos])};",
            "  if _mlsas_fin then call symputx('_mlsas_n', put(_n_, 20. -l));",
            "run;",
            "%put MLSAS_FILAS=&_mlsas_n MLSAS_FIN;",
        ]
    )


def programa_subir(destino: str, columnas: list[Any], remoto: str, con_filas: bool) -> str:
    def cada(partes: Iterator[str]) -> str:
        return "\n    ".join(partes)

    nombres = [f"'{_sas(c.nombre)}'n" for c in columnas]
    largos = cada(
        f"{n} {f'${c.largo}' if c.clase == 'char' else '8'}"
        for n, c in zip(nombres, columnas, strict=True)
    )
    lecturas = cada(
        f"{n} {f'$char{c.largo}.' if c.clase == 'char' else 'best32.'}"
        for n, c in zip(nombres, columnas, strict=True)
    )
    formatos = [
        f"  format {n} {c.formato};" for n, c in zip(nombres, columnas, strict=True) if c.formato
    ]
    leer = [
        f"  infile '{_sas(remoto)}' encoding='utf-8' termstr=lf lrecl={_RENGLON} dlm='09'x dsd "
        "truncover end=_mlsas_fin;",
        f"  informat {lecturas};",
        f"  input {_lista([c.nombre for c in columnas])};",
        "  if _mlsas_fin then call symputx('_mlsas_n', put(_n_, 20. -l));",
    ]
    return "\n".join(
        [
            "%let _mlsas_n = 0;",
            f"data {destino};",
            f"  length {largos};",
            *formatos,
            *(leer if con_filas else [f"  call missing(of _all_);{chr(10)}  stop;"]),
            "run;",
            "%put MLSAS_FILAS=&_mlsas_n MLSAS_FIN;",
        ]
    )


# --- del texto a Parquet ------------------------------------------------------------------------


def _exigir_filas(tabla: str, filas: int, llegaron: int) -> None:
    if filas != llegaron:
        raise ErrorSAS(
            f"SAS escribió {filas:,} filas de {tabla} y llegaron {llegaron:,}.",
            "Se cortó la descarga: repite el comando.",
        )


def _bloques(crudo: Path, campos: list[Campo], filas: int) -> Iterator[pa.Table]:
    import pyarrow as pa
    import pyarrow.csv as pacsv

    if not filas:  # pyarrow no acepta un archivo vacío
        return
    nombres = [c.nombre for c in campos]
    tipos = {c.nombre: pa.string() if c.clase == "texto" else pa.float64() for c in campos}
    try:
        lector = pacsv.open_csv(
            crudo,
            read_options=pacsv.ReadOptions(column_names=nombres, block_size=16 * _BLOQUE),
            parse_options=pacsv.ParseOptions(delimiter="\t", ignore_empty_lines=False),
            convert_options=pacsv.ConvertOptions(
                column_types=tipos, null_values=["", "."], strings_can_be_null=True
            ),
        )
        for lote in lector:
            yield pa.Table.from_batches([lote])
    except pa.ArrowInvalid:  # su mensaje copia la fila: no se muestra
        raise ErrorSAS(
            "El archivo que escribió SAS llegó incompleto o mal formado.", "Repite el comando."
        ) from None


def _de_pandas(df: pd.DataFrame | None, campos: list[Campo]) -> Iterator[pa.Table]:
    import pandas as pd
    import pyarrow as pa

    if df is None:
        return
    propias = {str(c).upper(): c for c in df.columns}
    partes = {}
    for campo in campos:
        if campo.nombre.upper() not in propias:
            raise ErrorSAS(f"saspy no devolvió la columna {campo.nombre}.", "Repite el comando.")
        serie = df[propias[campo.nombre.upper()]]
        if campo.clase == "texto":
            valores = [
                None if pd.isna(v) else re.sub(r"[\t\r\n]", " ", str(v)).strip() or None
                for v in serie
            ]
            partes[campo.nombre] = pa.array(valores, pa.string())
        else:
            partes[campo.nombre] = pa.array(
                pd.to_numeric(serie).to_numpy(dtype=float), pa.float64(), from_pandas=True
            )
    yield pa.table(partes)


def _escribir_parquet(bloques: Iterator[pa.Table], campos: list[Campo], destino: Path) -> int:
    import pyarrow as pa
    import pyarrow.parquet as pq

    tipos = {
        "texto": pa.string(),
        "hora": pa.string(),
        "numero": pa.float64(),
        "fecha": pa.timestamp("us"),
        "fechahora": pa.timestamp("us"),
    }
    esquema = pa.schema([(c.nombre, tipos[c.clase]) for c in campos])
    filas = 0
    with pq.ParquetWriter(destino, esquema) as escritor:
        for bloque in bloques:
            columnas = [_convertir(bloque.column(i), c) for i, c in enumerate(campos)]
            escritor.write_table(pa.table(columnas, schema=esquema))
            filas += bloque.num_rows
    return filas


def _convertir(columna: pa.ChunkedArray, campo: Campo) -> Any:
    """SAS cuenta días o segundos desde 1960; aquí pasan a fecha, y las horas a texto."""
    import numpy as np
    import pyarrow as pa

    if campo.clase in ("texto", "numero"):
        return columna
    valores = columna.to_numpy()
    vacios = np.isnan(valores)
    if campo.clase == "hora":
        return pa.array(
            [None if v else _hora(x) for x, v in zip(valores, vacios, strict=True)], pa.string()
        )
    segundos = np.floor(valores) * _DIA if campo.clase == "fecha" else valores
    fuera = ~vacios & ((segundos < _PRIMERO) | (segundos >= _ULTIMO + 1))
    if fuera.any():
        print(
            f"{campo.nombre}: {int(fuera.sum()):,} fechas imposibles (antes de 1582 o después de "
            "9999) quedaron vacías.",
            file=sys.stderr,
        )
    nulos = vacios | fuera
    limpios = np.where(nulos, 0, segundos)
    enteros = np.floor(limpios)
    micro = (enteros.astype("int64") - _DE_1960_A_1970) * 1_000_000
    micro += np.round((limpios - enteros) * 1_000_000).astype("int64")
    return pa.array(micro, pa.timestamp("us"), mask=nulos)


def _hora(segundos: float) -> str:
    signo, entero = "-" if segundos < 0 else "", int(abs(segundos))
    return f"{signo}{entero // 3600:02d}:{entero // 60 % 60:02d}:{entero % 60:02d}"
