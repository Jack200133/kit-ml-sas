"""Paso 3: ejecuta los programas SAS de un conjunto y baja su tabla final a Python.

Cada programa ``sas/<conjunto>/NN_nombre.sas`` empieza con un encabezado que dice qué tabla crea
y qué debe cumplir. Antes de enviarlo se borra esa tabla, y después se exige que *esta* bitácora
diga que se creó: así un paso que falla nunca se confunde con la tabla de la corrida anterior.

Las fechas llegan a los programas como variables macro (:func:`macros`). Ninguno usa
``TODAY()``, y por eso el mismo corte se puede extraer otra vez meses después.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__, salida
from .config import Proyecto
from .errores import (
    DatosNoListos,
    ErrorConfiguracion,
    ErrorDatos,
    ErrorGuardia,
    ErrorMLSAS,
    ErrorSAS,
)
from .periodos import Periodo, fecha_sas, normalizar_fechas, siempre_cerrado
from .salida import Hallazgo
from .sas import bitacora, consejos, guardia
from .sas.directa import clase_de
from .sas.sesion import Sesion, abrir, nombre_valido

if TYPE_CHECKING:
    import pandas as pd

Anotar = Callable[[str], None]

# Cierra comillas, comentarios y pasos que el programa dejó abiertos; Enterprise Guide hace igual.
_CIERRE = "\n;*';*\";*/;quit;run;\n"
_ENCABEZADO = re.compile(r"/\*+[ \t]*mlsas[ \t]*\n(.*?)\*/", re.S | re.I)
_CAMPOS = ("descripcion", "crea", "llave", "filas_minimas", "fecha", "avisos_permitidos")
_SIN_ACENTOS = str.maketrans("áéíóú", "aeiou")
_ARCHIVO = re.compile(r"(\d+)[_-].+\.sas", re.I)


@dataclass
class Paso:
    """Un programa SAS y lo que promete en su encabezado."""

    numero: int
    archivo: Path
    codigo: str
    crea: list[str]
    descripcion: str = ""
    llave: list[str] = field(default_factory=list)
    filas_minimas: int = 1
    fecha: str = ""
    avisos_permitidos: list[str] = field(default_factory=list)

    @property
    def nombre(self) -> str:
        return self.archivo.name

    @property
    def tabla(self) -> str:
        """La última de ``crea``: a ella se le comprueban la llave, la fecha y las filas."""
        return self.crea[-1]


# --- lectura de los pasos -------------------------------------------------------------------


def leer_codigo(archivo: Path) -> str:
    """Texto de un programa. Enterprise Guide en Windows suele guardar en cp1252."""
    crudo = archivo.read_bytes()
    try:
        texto = crudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = crudo.decode("cp1252", errors="replace")
    return texto.replace("\r\n", "\n").replace("\r", "\n")


def leer_encabezado(codigo: str, nombre: str) -> dict[str, str]:
    """Campos del comentario ``/* mlsas ... */``."""
    encontrado = _ENCABEZADO.search(codigo)
    if not encontrado:
        raise ErrorConfiguracion(
            f"{nombre} no tiene encabezado.",
            "Empieza el programa con:\n/* mlsas\ndescripcion: qué calcula\ncrea: TABLA\n*/",
        )
    campos: dict[str, str] = {}
    actual = ""
    for linea in encontrado[1].splitlines():
        partes = re.match(r"\s*([A-Za-z_]\w*)\s*:(.*)$", linea)
        if partes:
            actual, valor = partes[1].lower().translate(_SIN_ACENTOS), partes[2]
            if actual not in _CAMPOS:
                parecido = difflib.get_close_matches(actual, _CAMPOS, n=1)
                raise ErrorConfiguracion(
                    f"{nombre}: el encabezado trae un campo desconocido, '{actual}'.",
                    f"¿Quisiste escribir '{parecido[0]}'?"
                    if parecido
                    else f"Los campos son: {', '.join(_CAMPOS)}.",
                )
            campos[actual] = ""
        else:
            valor = linea
        if actual:
            if actual != "descripcion":  # la guía trae explicaciones entre paréntesis al lado
                valor = re.sub(r"\s{2,}\(.*$", "", valor)
            campos[actual] = f"{campos[actual]} {valor.strip()}".strip()
    return campos


def revisar_encabezado(archivo: Path) -> list[Hallazgo]:
    """Lo que falta en el encabezado de un programa, sin detenerse en él."""
    try:
        _paso(archivo, 0)
    except ErrorConfiguracion as error:
        return [Hallazgo("error", "encabezado", error.mensaje, error.que_hacer)]
    return []


def _paso(archivo: Path, numero: int) -> Paso:
    codigo = leer_codigo(archivo)
    campos = leer_encabezado(codigo, archivo.name)

    def nombres(campo: str) -> list[str]:
        try:
            return [nombre_valido(x) for x in re.split(r"[,\s]+", campos.get(campo, "")) if x]
        except ErrorSAS as error:
            raise ErrorConfiguracion(
                f"{archivo.name}: en '{campo}', {error.mensaje}",
                "Escribe sólo nombres separados por comas; la librería la pone el kit (&LIB).",
            ) from None

    crea = nombres("crea")
    if not crea:
        raise ErrorConfiguracion(
            f"{archivo.name} no dice qué tabla crea.", "Agrega al encabezado: crea: NOMBRE"
        )
    fecha = nombres("fecha")
    minimas = campos.get("filas_minimas") or "1"
    if not minimas.replace(",", "").isdigit() or len(fecha) > 1:
        campo = "fecha" if len(fecha) > 1 else "filas_minimas"
        pide = "una sola columna" if len(fecha) > 1 else "un número entero"
        raise ErrorConfiguracion(f"{archivo.name}: '{campo}' debe ser {pide}.")
    permitidos = campos.get("avisos_permitidos", "").split(",")
    return Paso(
        numero=numero,
        archivo=archivo,
        codigo=codigo,
        crea=crea,
        descripcion=campos.get("descripcion", ""),
        llave=nombres("llave"),
        filas_minimas=int(minimas.replace(",", "")),
        fecha=fecha[0] if fecha else "",
        avisos_permitidos=[x.strip() for x in permitidos if x.strip()],
    )


def leer_pasos(p: Proyecto, conjunto: str) -> list[Paso]:
    """Programas de un conjunto, en orden y con el encabezado ya revisado."""
    definicion = p.conjunto(conjunto)
    carpeta = p.ruta(definicion.carpeta)
    archivos = sorted(x for x in carpeta.glob("*") if x.suffix.lower() == ".sas")
    if not archivos:
        raise ErrorConfiguracion(
            f"No hay programas SAS en {definicion.carpeta}/.",
            "Crea el primero, por ejemplo 01_ventas.sas. Para ver uno que funciona: "
            "mlsas demo demanda prueba",
        )
    pasos: list[Paso] = []
    for archivo in archivos:
        numero = _ARCHIVO.fullmatch(archivo.name)
        if not numero:
            raise ErrorConfiguracion(
                f"{definicion.carpeta}/{archivo.name} no empieza con un número.",
                "Llámalo 01_nombre.sas según su orden, o muévelo a sas/referencia/.",
            )
        pasos.append(_paso(archivo, int(numero[1])))
    pasos.sort(key=lambda x: x.numero)
    vistos: dict[Any, str] = {}
    for paso in pasos:
        for cosa in (paso.numero, *paso.crea):
            if cosa in vistos:
                que = f"el número {cosa:02d}" if isinstance(cosa, int) else f"crea {cosa}"
                raise ErrorConfiguracion(
                    f"{vistos[cosa]} y {paso.nombre} repiten {que}.",
                    "Cada paso lleva su número y crea sus propias tablas.",
                )
            vistos[cosa] = paso.nombre
    if definicion.tabla.upper() not in vistos:
        raise ErrorConfiguracion(
            f"Ningún paso de '{conjunto}' crea {definicion.tabla.upper()}, la tabla que se baja.",
            f"Ponla en 'crea:' del último paso, o cambia sas.conjuntos.{conjunto}.tabla.",
        )
    return pasos


def revisar_programas(p: Proyecto, conjunto: str, manifiesto: dict[str, Any]) -> list[Hallazgo]:
    """Avisa si los programas ya no son los que crearon esa base.

    Si una extracción falla se conserva la base anterior, y es fácil creer que ya trae el cambio
    que se acaba de hacer en SAS.
    """
    antes = {x["archivo"]: x["sha256"] for x in manifiesto.get("pasos", []) if x.get("sha256")}
    try:
        ahora = {x.nombre: _sha(x.codigo) for x in leer_pasos(p, conjunto)} if antes else {}
    except ErrorMLSAS:
        return []  # lo explica «mlsas extraer»
    distintos = sorted(x for x in antes.keys() | ahora.keys() if antes.get(x) != ahora.get(x))
    if not distintos:
        return []
    return [
        Hallazgo(
            "aviso",
            "extracción",
            f"estos datos son de antes del último cambio en {', '.join(distintos)}",
            f"Para probar el cambio, extrae otra vez: mlsas extraer --conjunto {conjunto}",
        )
    ]


def _sha(codigo: str) -> str:
    # Sin mirar el fin de línea: git lo cambia entre Windows y Linux.
    return hashlib.sha256("\n".join(codigo.splitlines()).encode("utf-8")).hexdigest()


# --- variables macro ------------------------------------------------------------------------


def _valor_macro(nombre: str, valor: Any) -> str:
    """Un parámetro de proyecto.yaml como texto de SAS."""
    if isinstance(valor, datetime):
        return f"{fecha_sas(valor)[:-2]}:{valor:%H:%M:%S}'dt"
    if isinstance(valor, date):  # YAML lee 2026-01-31 como fecha; en SAS sería una resta
        return fecha_sas(valor)
    if isinstance(valor, bool):
        return str(int(valor))
    texto = "" if valor is None else str(valor)
    problema = ""
    if isinstance(valor, (list, tuple, dict)):
        problema = "debe ser un texto o un número, no una lista"
    elif re.search(r"[;\n]", texto):
        problema = "no puede llevar punto y coma ni saltos de línea"
    elif texto.count("'") % 2 or texto.count('"') % 2:
        problema = "tiene una comilla sin cerrar"
    if problema:
        raise ErrorConfiguracion(
            f"El parámetro {nombre} {problema}.",
            "Para una lista de textos escribe, por ejemplo:  BODEGAS: \"'B01', 'B02'\"",
        )
    return texto


def macros(p: Proyecto, conjunto: str, corte: Periodo) -> dict[str, str]:
    """Variables macro que recibe cada programa del conjunto, en el orden en que se definen."""
    desde = corte.mas(1 - p.sas.historia)
    siguiente = corte.fin + timedelta(days=1)
    valores = {
        "LIB": p.sas.libreria_trabajo.upper(),
        "CORTE": corte.compacta,
        "CORTE_INI": fecha_sas(corte.inicio),
        "CORTE_FIN": fecha_sas(corte.fin),
        "DESDE": fecha_sas(desde.inicio),
        "HASTA": fecha_sas(corte.fin),
        "DESDE_DT": f"{fecha_sas(desde.inicio)[:-2]}:00:00:00'dt",
        "HASTA_DT": f"{fecha_sas(siguiente)[:-2]}:00:00:00'dt",
        "DESDE_AAAAMM": f"{desde.inicio:%Y%m}",
        "HASTA_AAAAMM": corte.aaaamm,
    }
    if p.es_pronostico:  # hasta dónde traer lo planificado; escrito a mano, un día no coincide
        valores["HORIZONTE"] = str(p.validacion.horizonte)
    for clave, valor in _parametros(p, conjunto).items():
        nombre = nombre_valido(clave)
        if nombre in consejos.MACROS_DEL_KIT:
            raise ErrorConfiguracion(
                f"El parámetro {nombre} es del kit y no se puede redefinir.",
                "Ponle otro nombre en sas.parametros.",
            )
        texto = _valor_macro(nombre, valor)
        if nombre == "HORIZONTE" and texto != valores.get(nombre, texto):
            raise ErrorConfiguracion(
                f"sas.parametros dice HORIZONTE: {texto} y validacion.horizonte es "
                f"{valores[nombre]}.",
                "Quítalo de sas.parametros: en un pronóstico, el kit pone &HORIZONTE.",
            )
        valores[nombre] = texto
    return valores


def _parametros(p: Proyecto, conjunto: str) -> dict[str, Any]:
    propios = p.conjunto(conjunto).parametros
    return {str(k).upper(): v for k, v in {**p.sas.parametros, **propios}.items()}


def como_let(valores: dict[str, str]) -> str:
    """Las macros como ``%LET``: también sirve para probar un paso a mano en Enterprise Guide."""
    return "".join(f"%let {nombre} = {valor};\n" for nombre, valor in valores.items())


# --- revisión sin tocar SAS -----------------------------------------------------------------


def revisar_codigo(
    p: Proyecto, codigo: str, nombre: str, valores: dict[str, str], definidas: Iterable[str] = ()
) -> list[Hallazgo]:
    """Guardia, consejos y catálogo (si hay) sobre un programa. Los errores impiden enviarlo.

    ``definidas`` son las variables macro que crean los demás programas del conjunto.
    """
    hallazgos = [
        Hallazgo("error", f"{nombre}, línea {b.linea}", b.motivo, b.que_hacer)
        for b in guardia.revisar(codigo, p.librerias_escribibles, valores)
    ]
    otros = consejos.revisar(codigo) + consejos.sin_definir(codigo, [*valores, *definidas])
    otros += _segun_catalogo(p, codigo, valores)
    return hallazgos + [replace(h, donde=f"{nombre}, {h.donde}") for h in otros]


def _segun_catalogo(p: Proyecto, codigo: str, valores: dict[str, str]) -> list[Hallazgo]:
    try:
        from . import catalogo
    except ImportError:
        return []
    revisar = getattr(catalogo, "revisar_codigo", None)
    return revisar(p, guardia.resolver_macros(codigo, valores)) if revisar else []


def _exigir_codigo(p: Proyecto, pasos: list[Paso], valores: dict[str, str]) -> dict[str, list]:
    """Revisa todos los pasos antes de enviar el primero. Devuelve los hallazgos por paso."""
    definidas = {m for x in pasos for m in consejos.macros_que_define(x.codigo)}
    hallazgos = {x.nombre: revisar_codigo(p, x.codigo, x.nombre, valores, definidas) for x in pasos}
    graves = [h for lista in hallazgos.values() for h in lista if h.gravedad == "error"]
    if graves:
        detalle = "\n".join(f"  - {h}" for h in graves)
        raise ErrorGuardia(
            f"No se envió nada a SAS. Hay que corregir:\n{detalle}",
            "Si algo es a propósito, explícalo en el programa con un comentario: "
            "/* mlsas-permitir: regla motivo */  (no aplica a escribir en otra librería).",
        )
    return hallazgos


# --- la extracción --------------------------------------------------------------------------


def extraer(
    p: Proyecto,
    conjunto: str,
    corte: Periodo,
    sesion: Sesion | None = None,
    anotar: Anotar = print,
    *,
    desde: int | None = None,
    solo_revisar: bool = False,
) -> dict[str, Any]:
    """Corre los pasos de ``conjunto`` y deja ``base.parquet`` con su manifiesto.

    ``desde`` retoma en ese número de paso y reutiliza las tablas de los anteriores, si son del
    mismo corte y del mismo código. ``solo_revisar`` no se conecta a SAS.
    """
    pasos = leer_pasos(p, conjunto)
    valores = macros(p, conjunto, corte)
    hallazgos = _exigir_codigo(p, pasos, valores)
    if solo_revisar:
        return {
            "conjunto": conjunto,
            "corte": str(corte),
            "macros": valores,
            "pasos": [
                {"archivo": x.nombre, "descripcion": x.descripcion, "crea": x.crea,
                 "llave": x.llave, "fecha": x.fecha, "hallazgos": hallazgos[x.nombre]}
                for x in pasos
            ],
        }  # fmt: skip
    for nombre, lista in hallazgos.items():
        if lista:
            cuantos = "1 consejo" if len(lista) == 1 else f"{len(lista)} consejos"
            anotar(f"{nombre}: {cuantos} sobre el código (míralos con --solo-revisar).")
    if desde is not None and desde not in [x.numero for x in pasos]:
        hay = ", ".join(f"{x.numero:02d}" for x in pasos)
        raise ErrorConfiguracion(f"No hay un paso {desde:02d} en '{conjunto}' (hay: {hay}).")
    if sesion is not None:
        return _Corrida(p, conjunto, corte, valores, sesion, anotar).completa(pasos, desde)
    with abrir(p) as propia:
        return _Corrida(p, conjunto, corte, valores, propia, anotar).completa(pasos, desde)


@dataclass
class _Corrida:
    """Lo que comparten los pasos de una extracción."""

    p: Proyecto
    conjunto: str
    corte: Periodo
    valores: dict[str, str]
    sesion: Sesion
    anotar: Anotar
    # Hasta dónde llega cada tabla que no trae el corte, y el error que toca si no fue un cierre.
    sin_corte: list[tuple[Periodo, DatosNoListos]] = field(default_factory=list)

    @property
    def libreria(self) -> str:
        return self.valores["LIB"]

    def completa(self, pasos: list[Paso], desde: int | None) -> dict[str, Any]:
        inicio, reloj = datetime.now(), time.monotonic()
        final = self.p.conjunto(self.conjunto).tabla.upper()
        registro = _Registro(self.p.estado / "tablas.json")
        fichas = []
        for paso in pasos:
            if desde is not None and paso.numero < desde:
                fichas.append(self._reutilizar(paso, registro))
                continue
            registro.olvidar(self._completo(t) for t in paso.crea)
            try:
                ficha = self._ejecutar(paso, primero=paso is pasos[0])
            except ErrorMLSAS as error:
                if self.sin_corte:  # que falten los datos del corte es lo primero que hay que decir
                    raise self.sin_corte[0][1] from error
                raise
            registro.guardar({self._completo(t): self._huella(paso) for t in paso.crea}, ficha)
            fichas.append(ficha)
            detalle = ", ".join(f"{t} {x['filas']:,} filas" for t, x in ficha["tablas"].items())
            self.anotar(f"{paso.nombre}: {detalle} ({ficha['segundos']} s)")
        filas = next(f["tablas"][final]["filas"] for f in fichas if final in f["tablas"])
        df = self._bajar(final, filas)
        manifiesto = {
            "conjunto": self.conjunto,
            "corte": str(self.corte),
            "metodo": self.sesion.metodo,
            "inicio": inicio.isoformat(timespec="seconds"),
            "segundos": 0.0,
            "filas": len(df),
            "columnas": [{"nombre": str(c), "tipo": str(t)} for c, t in df.dtypes.items()],
            "pasos": fichas,
            "sha256_base": "",
            "historia": self.p.sas.historia,
            "parametros": {
                k: v for k, v in self.valores.items() if k not in consejos.MACROS_DEL_KIT
            },
            "avisos": [
                *self._historia_corta(df),
                *_comparar(self.p, self.conjunto, self.corte, df),
            ],
            "version_kit": __version__,
        }
        manifiesto["segundos"] = round(time.monotonic() - reloj, 1)
        carpeta = _escribir(self.p.carpeta_datos(self.conjunto, self.corte), df, manifiesto)
        for aviso in manifiesto["avisos"]:
            self.anotar(f"Aviso: {aviso}")
        tamano = f"{len(df):,} filas, {df.shape[1]} columnas"
        self.anotar(f"Base guardada en {_corta(self.p, carpeta)}: {tamano}.")
        return manifiesto

    def _completo(self, tabla: str) -> str:
        return f"{self.libreria}.{tabla}"

    def _huella(self, paso: Paso) -> str:
        partes = [self.conjunto, str(self.corte), self.valores, paso.codigo]
        return hashlib.sha256(json.dumps(partes).encode("utf-8")).hexdigest()

    # --- un paso ----------------------------------------------------------------------

    def _reutilizar(self, paso: Paso, registro: _Registro) -> dict[str, Any]:
        """Acepta las tablas que ya están en SAS sólo si se sabe de dónde salieron."""
        hay = {t["nombre"].upper(): t["filas"] for t in self.sesion.tablas(self.libreria)}
        for tabla in paso.crea:
            ficha = registro.buscar(self._completo(tabla), self._huella(paso))
            problema = ""
            if tabla not in hay:
                problema = "ya no existe"
                if self.libreria == "WORK":
                    problema += " (WORK se borra al cerrar la sesión)"
            elif ficha is None:
                problema = "es de otro corte o de otra versión del programa"
            elif hay[tabla] not in (None, ficha["tablas"][tabla]["filas"]):
                problema = "cambió después de la última extracción"
            if problema:
                raise ErrorDatos(
                    f"No se puede reutilizar {self._completo(tabla)}: {problema}.",
                    f"Empieza desde el paso {paso.numero:02d} o quita --desde.",
                )
        for ultimo, *textos in ficha.get("sin_corte", ()):  # type: ignore[union-attr]
            self.sin_corte.append((self.p.periodo(ultimo), DatosNoListos(*textos)))
        self.anotar(f"{paso.nombre}: se reutiliza {', '.join(paso.crea)}")
        return {**ficha, "reutilizado": True}  # type: ignore[dict-item]

    def _ejecutar(self, paso: Paso, primero: bool) -> dict[str, Any]:
        reloj = time.monotonic()
        definiciones = como_let(self.valores)
        borrar = " ".join(f"drop table {self._completo(t)};" for t in paso.crea)
        # Las macros van en su propio envío para que los números de línea sean los del programa.
        previa = bitacora.leer(self.sesion.enviar(f"{definiciones}proc sql; {borrar} quit;"))
        if previa.errores:
            raise ErrorSAS(
                f"No se pudo preparar {paso.nombre}: {previa.errores[0]}",
                _pista(previa.errores) or "Revisa que la librería de trabajo exista.",
            )
        texto = self.sesion.enviar(paso.codigo + _CIERRE)
        archivo = self._guardar_bitacora(paso, definiciones, texto)
        leida = bitacora.leer(texto, paso.avisos_permitidos)
        donde = f"Bitácora: {_corta(self.p, archivo)}"
        retomar = (
            "" if primero or self.libreria == "WORK" else
            f"\nAl corregirlo puedes seguir desde aquí con --desde {paso.numero:02d}."
        )  # fmt: skip
        if leida.errores:
            linea = _linea_del_error(texto, paso.codigo)
            lugar = f", línea {linea[0]}:\n    {linea[1]}" if linea else ":"
            detalle = "\n".join(f"  ERROR: {e}" for e in leida.errores[:5])
            raise ErrorSAS(
                f"SAS se detuvo en {paso.nombre}{lugar}\n{detalle}",
                f"{_pista(leida.errores)}\n{donde}{retomar}".strip(),
            )
        if leida.bloqueos:
            detalle = "\n".join(
                f"  - {r.regla}: {r.porque}\n    SAS dijo: {r.linea}" for r in leida.bloqueos
            )
            reglas = ", ".join(dict.fromkeys(r.regla for r in leida.bloqueos))
            raise ErrorSAS(
                f"{paso.nombre} terminó, pero con notas que cambian el resultado:\n{detalle}",
                f"Corrige el programa. Si es a propósito, agrega al encabezado: "
                f"avisos_permitidos: {reglas}\n{donde}{retomar}",
            )
        tablas = {t: self._exigir_tabla(paso, t, leida, donde) for t in paso.crea}
        avisos, antes = [f"{r.regla}: {r.linea}" for r in leida.avisos[:20]], len(self.sin_corte)
        avisos += self._comprobar(paso, retomar)
        ficha = {
            "archivo": paso.nombre,
            "sha256": _sha(paso.codigo),
            "tablas": tablas,
            "segundos": round(time.monotonic() - reloj, 1),
            "avisos": avisos,
        }
        if nuevos := self.sin_corte[antes:]:
            ficha["sin_corte"] = [[str(u), x.mensaje, x.que_hacer] for u, x in nuevos]
        return ficha

    def _guardar_bitacora(self, paso: Paso, definiciones: str, texto: str) -> Path:
        carpeta = self.p.estado / "bitacoras" / self.conjunto / self.corte.etiqueta
        carpeta.mkdir(parents=True, exist_ok=True)
        archivo = carpeta / f"{paso.archivo.stem}.log"
        limpia = bitacora.para_guardar(texto, paso.codigo + _CIERRE)
        archivo.write_text(f"{bitacora.limpiar(definiciones)}\n{limpia}\n", encoding="utf-8")
        return archivo

    def _exigir_tabla(
        self, paso: Paso, tabla: str, leida: bitacora.Bitacora, donde: str
    ) -> dict[str, int]:
        creada = leida.filas_de(tabla, self.libreria)
        if creada is None:
            otras = [t for t in leida.tablas if t.endswith(f".{tabla}")]
            pista = f"La creó en {otras[0]}: escribe" if otras else "Revisa que el programa diga"
            raise ErrorSAS(
                f"{paso.nombre} no creó {self._completo(tabla)}, como dice su encabezado.",
                f"{pista} create table &LIB..{tabla} as ...\n{donde}",
            )
        minimas = paso.filas_minimas if tabla == paso.tabla else 1
        if creada[0] < minimas:
            v = self.valores
            raise ErrorDatos(
                f"{self._completo(tabla)} quedó con {creada[0]:,} filas y el mínimo es {minimas:,} "
                f"({paso.nombre}).",
                f"Revisa los filtros: se pidió de {v['DESDE']} a {v['HASTA']}.\n{donde}",
            )
        return {"filas": creada[0], "columnas": creada[1]}

    def _comprobar(self, paso: Paso, retomar: str) -> list[str]:
        """Llave y fecha se comprueban dentro de SAS, sin bajar la tabla."""
        if not paso.llave and not paso.fecha:
            return []
        tabla = self._completo(paso.tabla)
        columnas = {c["nombre"].upper(): c for c in self.sesion.columnas(self.libreria, paso.tabla)}
        faltan = [c for c in dict.fromkeys([*paso.llave, paso.fecha]) if c and c not in columnas]
        if faltan:
            raise ErrorConfiguracion(
                f"{paso.nombre}: el encabezado nombra {', '.join(faltan)}, que no está en {tabla}.",
                f"La tabla trae: {', '.join(columnas)}.",
            )
        medidas = [f"nmiss({c}) as V{i}" for i, c in enumerate(paso.llave)]
        if paso.fecha:
            formato = columnas[paso.fecha]["formato"]
            medidas.append(
                f"max({paso.fecha}) as ULTIMA" + (f" format={formato}" if formato else "")
            )
        medido = self.sesion.consultar(f"select {', '.join(medidas)} from {tabla}", "revisión")
        avisos = []
        for i, columna in enumerate(paso.llave):
            vacias = int(medido[f"V{i}"].iloc[0])
            if vacias:
                avisos.append(f"llave_vacia: {vacias:,} filas de {paso.tabla} sin {columna}")
        if paso.llave:
            llave = ", ".join(paso.llave)
            repetidas = self.sesion.consultar(
                f"select count(*) as N from (select {llave} from {tabla} "
                f"group by {llave} having count(*) > 1)",
                "revisión de la llave",
            )
            cuantas = int(repetidas["N"].iloc[0])
            if cuantas:
                raise ErrorDatos(
                    f"{tabla} repite {cuantas:,} valores de la llave ({llave}) en {paso.nombre}.",
                    "Un JOIN multiplicó filas o falta agrupar. Revisa que cada tabla del JOIN "
                    f"tenga una sola fila por llave.{retomar}",
                )
        if paso.fecha:

            def dias() -> pd.Series:
                con_hora = clase_de("num", formato or "") == "fechahora"
                dia = f"datepart({paso.fecha})" if con_hora else paso.fecha
                distintos = f"select distinct {dia} as DIA from {tabla}"
                return self.sesion.consultar(distintos, "días con filas")["DIA"]

            donde = f"la columna {paso.fecha} de {tabla}"
            self._exigir_corte(medido["ULTIMA"], donde, dias)
        return avisos

    def _exigir_corte(
        self, serie: pd.Series, donde: str, dias: Callable[[], pd.Series] | None = None
    ) -> bool:
        """Verdadero si el corte es de los días en que nunca hay filas, como un domingo.

        ``dias`` trae las fechas de la tabla, si en ``serie`` sólo viene la última.
        """
        d = self.p.datos
        ultima = _fechas(serie, self.p).max()
        if str(ultima) == "NaT":
            raise ErrorDatos(
                f"No se entiende la fecha de {donde}.",
                "Debe ser una fecha con formato (format=date9.) o un número como 202601.",
            )
        ultimo = Periodo.desde_fecha(ultima.date(), d.frecuencia, d.inicio_semana)
        if ultimo.inicio < self.corte.inicio:
            fechas = _fechas(serie if dias is None else dias(), self.p)
            if siempre_cerrado(fechas, self.corte):
                if self.p.es_pronostico:
                    return True
                raise DatosNoListos(
                    f"El {self.corte} no trae filas, y ese día de la semana nunca trae: no hay "
                    "casos que predecir.",
                    f"No hay nada que corregir: espera al día siguiente, o usa --corte {ultimo}.",
                )
            por_dia = self.p.es_pronostico and d.frecuencia == "diaria"
            falta = DatosNoListos(
                f"{donde[0].upper()}{donde[1:]} llega hasta {ultimo} y el corte es {self.corte}.",
                f"La fuente todavía no carga ese período. Intenta más tarde o usa --corte {ultimo}."
                + (
                    " Si ese día cerraron, que lo diga una columna de datos.conocidas_futuro, como "
                    "un feriado, y se tomará como cerrado."
                    if por_dia
                    else " Si siempre tarda lo mismo, ponlo en produccion.espera_dias."
                ),
            )
            # Si pudo ser un feriado, lo dice la base: hay que seguir hasta tenerla.
            if not (por_dia and d.conocidas_futuro):
                raise falta
            self.sin_corte.append((ultimo, falta))
        return False

    def _exigir_que_cerrara(self, df: pd.DataFrame, propias: dict[str, Any]) -> None:
        """Si a alguna tabla le falta el corte, la base tiene que decir que fue un cierre."""
        import pandas as pd

        from .datos import numeros, se_cerro

        d = self.p.datos
        if not self.sin_corte:
            return
        primero, falta = min(self.sin_corte, key=lambda x: x[0].inicio)
        if d.fecha not in propias or d.objetivo not in propias:
            raise falta
        base = pd.DataFrame({d.fecha: _fechas(df[propias[d.fecha]], self.p)})
        for c in (d.objetivo, *d.conocidas_futuro):
            if c in propias:
                base[c] = numeros(df[propias[c]])
        se_mueve = base[d.objetivo].notna() & (base[d.objetivo] != 0)
        despues = base[d.fecha] > pd.Timestamp(primero.inicio)
        if (se_mueve & despues).any() or not se_cerro(d, base, self.corte):
            raise falta
        self.anotar(
            f"El {self.corte} no trae movimiento, igual que los otros días que la base marca así: "
            "se toma como cerrado."
        )

    def _historia_corta(self, df: pd.DataFrame) -> list[str]:
        """Una fecha escrita a mano en un programa recorta la base sin que nada falle."""
        d = self.p.datos
        columna = next((c for c in df if str(c).lower() == d.fecha), None)
        if columna is None or not self.p.conjunto(self.conjunto).con_objetivo:
            return []
        primera = Periodo.desde_fecha(
            _fechas(df[columna], self.p).min().date(), d.frecuencia, d.inicio_semana
        )
        pedida = self.corte.mas(1 - self.p.sas.historia)
        # Por día, el primero que se pidió puede haber caído en domingo o en feriado.
        if pedida.distancia(primera) <= (6 if d.frecuencia == "diaria" else 0):
            return []
        return [
            f"la base empieza en {primera} y se pidió desde {pedida}: confirma si la fuente no "
            "guarda más o si un programa no usa &DESDE"
        ]

    # --- bajar ------------------------------------------------------------------------

    def _bajar(self, tabla: str, filas: int) -> pd.DataFrame:
        df = self.sesion.leer(self.libreria, tabla)
        if len(df) != filas:
            raise ErrorDatos(
                f"{self._completo(tabla)} tiene {filas:,} filas en SAS y llegaron {len(df):,}.",
                "Repite la extracción; si vuelve a pasar, alguien más está cambiando esa tabla.",
            )
        d = self.p.datos
        propias = {str(c).lower(): c for c in df.columns}
        columna = propias.get(d.fecha)
        if columna is not None and _fechas(df[columna], self.p, dias=False).isna().all():
            raise ErrorDatos(
                f"La columna {columna} de {tabla} llegó como número y no como fecha.",
                f"En el último paso escribe: ... as {columna} format=date9.",
            )
        if columna is not None and len(df):
            if self._exigir_corte(df[columna], f"{tabla}.{columna}"):
                self.anotar(
                    f"El {self.corte} no trae filas, y ese día de la semana nunca trae: se toma "
                    "como cerrado."
                )
            self._exigir_llave_unica(df, propias, tabla)
        objetivo = propias.get(d.objetivo)
        exige = self.p.es_pronostico and self.p.conjunto(self.conjunto).con_objetivo
        if exige and columna is not None and objetivo is not None:
            # La base trae semanas futuras (promociones planeadas): la fecha sola no basta.
            conocidas = df.loc[df[objetivo].notna(), columna]
            self._exigir_corte(conocidas, f"El último dato de {objetivo} en {tabla}")
        self._exigir_que_cerrara(df, propias)
        return df

    def _exigir_llave_unica(self, df: pd.DataFrame, propias: dict[str, Any], tabla: str) -> None:
        """Un caso repetido en un período, aunque el encabezado no haya declarado ``llave:``."""
        from .datos import texto_clave

        d = self.p.datos
        if not d.entidad or any(c not in propias for c in d.entidad):
            return
        casos = df[[propias[c] for c in d.entidad]].apply(texto_clave)
        repetidas = int(casos.assign(_f=_fechas(df[propias[d.fecha]], self.p)).duplicated().sum())
        if repetidas:
            raise ErrorDatos(
                f"{tabla} trae {repetidas:,} filas que repiten "
                f"{' + '.join([*d.entidad, d.fecha])}.",
                "Un JOIN multiplicó filas o falta agrupar. Pon en el encabezado de cada paso "
                "'llave:' con sus columnas: así se ve en cuál empieza a repetirse.",
            )


class _Registro:
    """Qué programa y qué corte dejaron cada tabla de trabajo. Permite ``--desde`` sin mezclar."""

    def __init__(self, ruta: Path) -> None:
        self.ruta = ruta
        try:
            self.datos = json.loads(ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.datos = {}

    def _escribir(self) -> None:
        _reemplazar(self.ruta, lambda x: x.write_text(json.dumps(self.datos), encoding="utf-8"))

    def olvidar(self, tablas: Any) -> None:
        for tabla in tablas:
            self.datos.pop(tabla, None)
        self._escribir()

    def guardar(self, huellas: dict[str, str], ficha: dict[str, Any]) -> None:
        for tabla, huella in huellas.items():
            self.datos[tabla] = {"huella": huella, "ficha": ficha}
        self._escribir()

    def buscar(self, tabla: str, huella: str) -> dict[str, Any] | None:
        guardado = self.datos.get(tabla) or {}
        return guardado["ficha"] if guardado.get("huella") == huella else None


def _fechas(serie: pd.Series, p: Proyecto, dias: bool = True) -> pd.Series:
    """Fechas de una columna, también si vienen como número de SAS sin formato."""
    import pandas as pd

    numero = pd.api.types.is_numeric_dtype(serie) and not serie.dropna().empty
    if dias and numero and serie.max() < 100_000:
        serie = pd.Timestamp("1960-01-01") + pd.to_timedelta(serie, unit="D")
    elif dias and numero and serie.max() > 100_000_000:
        serie = pd.Timestamp("1960-01-01") + pd.to_timedelta(serie, unit="s")
    return normalizar_fechas(serie, p.datos.frecuencia, p.datos.inicio_semana)


# --- explicar un error de SAS ---------------------------------------------------------------

_PISTAS = (
    (r"simulador", "Para practicar sin SAS, escribe ese cálculo con PROC SQL."),
    (r"base de práctica", "Mira qué base se usa y qué tiene con: mlsas sas probar"),
    (r"\d+-322|[Ss]yntax|[Ss]intaxis|not valid|no v[aá]lid",
     "Suele faltar una coma, un paréntesis o un punto y coma justo antes de ese punto."),
    (r"lock is not available|locked by|in use by|bloque",
     "Alguien tiene abierta la tabla (quizá tú, en Enterprise Guide): ciérrala y repite."),
    (r"[Ll]ibref|libref", "Esa librería no está asignada en la sesión. Mira cuáles hay con: "
     "mlsas sas librerias"),
    (r"does not exist|no existe", "Revisa el nombre de la tabla con: mlsas sas tablas LIBRERIA"),
    (r"[Cc]olumn|columna", "Revisa los nombres con: mlsas sas columnas LIBRERIA.TABLA"),
    (r"data types|numeric|character|num[eé]ric|tipo",
     "Compara texto con texto y número con número; convierte con PUT o INPUT."),
    (r"[Ii]nsufficient space|espacio|damaged",
     "Se llenó el disco de la librería de trabajo: borra tablas que ya no uses."),
    (r"uthoriz|ermission|permiso|autoriza", "Tu usuario no tiene permiso sobre esa tabla."),
)  # fmt: skip


def _pista(errores: list[str]) -> str:
    """Qué hacer ante los errores más comunes de SAS."""
    for patron, consejo in _PISTAS:
        if errores and re.search(patron, errores[0]):
            return consejo
    return ""


def _linea_del_error(texto: str, codigo: str) -> tuple[int, str] | None:
    """Línea del programa donde SAS se quejó por primera vez, y su contenido.

    SAS numera las líneas desde el inicio de la sesión, no del programa, así que se comparan los
    textos. Un error de sintaxis sale justo bajo su línea. Los demás salen al final de la
    sentencia: si el mensaje nombra una columna o una tabla, se busca la línea que la usa.
    """
    lineas = codigo.splitlines()
    ecos: list[str] = []
    mensaje = ""
    for renglon in texto.splitlines():
        if re.match(r"ERROR\b[^:]*:", renglon):
            mensaje = renglon
            break
        eco = re.match(r"\d+\s+(?:[!+]\s*)?(.*)$", renglon)
        if eco and eco[1].strip():
            ecos.append(eco[1].strip())
    if not mensaje or not ecos:
        return None
    # Se recorre el programa a la par de lo que SAS repitió, para no caer en una línea igual.
    posicion = -1
    for eco in ecos:
        siguiente = next(
            (i for i in range(posicion + 1, len(lineas)) if lineas[i].strip() == eco), None
        )
        posicion = posicion if siguiente is None else siguiente
    if posicion < 0:
        return None
    if re.match(r"ERROR \d+-322:", mensaje):
        return posicion + 1, lineas[posicion].strip()
    inicio = max((n for n, _ in guardia.sentencias(codigo) if n <= posicion + 1), default=1)
    tramo = range(inicio - 1, posicion + 1)
    for nombre in reversed(re.findall(r"[A-Za-z_]\w*", mensaje.split(":", 1)[1])):
        for i in tramo:
            propio = nombre.isupper() or "_" in nombre
            if propio and re.search(rf"\b{nombre}\b", lineas[i], re.I):
                return i + 1, lineas[i].strip()
    return posicion + 1, lineas[posicion].strip()


# --- disco ----------------------------------------------------------------------------------


def _corta(p: Proyecto, ruta: Path) -> str:
    """Ruta para mostrar: relativa al proyecto, salvo que MLSAS_TRABAJO la ponga en otro lado."""
    return (ruta.relative_to(p.raiz) if ruta.is_relative_to(p.raiz) else ruta).as_posix()


def _reemplazar(destino: Path, escribir: Callable[[Path], Any]) -> None:
    """Escribe aparte y cambia el nombre al final: nunca queda un archivo a medias."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(f"{destino.name}.tmp")
    try:
        escribir(temporal)
        salida.insistir(lambda: os.replace(temporal, destino))
    except PermissionError as error:
        raise ErrorDatos(
            f"No se pudo escribir {destino}.", "Ciérralo si lo tienes abierto en otro programa."
        ) from error
    finally:
        temporal.unlink(missing_ok=True)


def _escribir(carpeta: Path, df: pd.DataFrame, manifiesto: dict[str, Any]) -> Path:
    base = carpeta / "base.parquet"
    # Si se corta entre los dos archivos, que no quede la base nueva con el manifiesto viejo.
    (carpeta / "manifiesto.json").unlink(missing_ok=True)
    _reemplazar(base, lambda x: df.to_parquet(x, index=False))
    manifiesto["sha256_base"] = hashlib.sha256(base.read_bytes()).hexdigest()
    _reemplazar(carpeta / "manifiesto.json", lambda x: salida.volcar_json(manifiesto, x))
    return carpeta


# --- comparación con el corte anterior ------------------------------------------------------


def _comparar(p: Proyecto, conjunto: str, corte: Periodo, df: pd.DataFrame) -> list[str]:
    """Diferencias grandes con la extracción anterior: suelen ser un cambio en la fuente."""
    import pandas as pd

    from . import datos

    previos = [c for c in datos.cortes_disponibles(p, conjunto) if c.inicio < corte.inicio]
    if not previos:
        return []
    archivo = p.carpeta_datos(conjunto, previos[-1]) / "base.parquet"
    antes, ahora = pd.read_parquet(archivo), df
    antes, ahora = (x.rename(columns=lambda c: str(c).lower()) for x in (antes, ahora))
    avisos = []
    cambio = len(ahora) / len(antes) - 1 if len(antes) else 0.0
    if abs(cambio) > p.monitoreo.filas_alerta:
        avisos.append(f"las filas cambiaron {cambio:+.0%}: de {len(antes):,} a {len(ahora):,}")
    for texto, columnas in (
        ("columnas nuevas", [c for c in ahora if c not in antes]),
        ("columnas que ya no vienen", [c for c in antes if c not in ahora]),
    ):
        if columnas:
            avisos.append(f"{texto}: {', '.join(columnas)}")
    for columna in (c for c in ahora if c in antes and c not in {*p.llave, *p.datos.sensibles}):
        a, b = antes[columna], ahora[columna]
        numerica = pd.api.types.is_numeric_dtype(a)
        if numerica != pd.api.types.is_numeric_dtype(b):
            avisos.append(f"{columna} cambió de tipo: de {a.dtype} a {b.dtype}")
            continue
        vacias = a.isna().mean(), b.isna().mean()
        if vacias[1] - vacias[0] > p.monitoreo.faltantes_alerta:
            avisos.append(f"{columna} viene más vacía: de {vacias[0]:.0%} a {vacias[1]:.0%}")
        if numerica and a.std() > 0 and abs(b.mean() - a.mean()) > a.std() / 4:
            medias = f"de {salida.numero(a.mean())} a {salida.numero(b.mean())}"
            avisos.append(f"la media de {columna} cambió mucho: {medias}")
    return [f"Comparado con {previos[-1]}, {x}" for x in avisos]


# --- publicar predicciones ------------------------------------------------------------------


def publicar(p: Proyecto, df: pd.DataFrame, corte: Periodo, sesion: Sesion) -> dict[str, Any]:
    """Sube las predicciones de un corte a ``produccion.tabla_sas``.

    Se puede repetir: primero borra ese corte de la tabla y después lo agrega. Los demás cortes
    no se tocan. Si la tabla no existe, la crea.
    """
    import pandas as pd

    libreria, _, tabla = p.produccion.tabla_sas.partition(".")
    if not tabla:
        raise ErrorConfiguracion(
            "produccion.tabla_sas debe tener la forma LIBRERIA.TABLA.",
            "Por ejemplo: tabla_sas: TRABAJO.PREDICCIONES",
        )
    libreria, tabla = nombre_valido(libreria), nombre_valido(tabla)
    if libreria not in p.librerias_escribibles:
        raise ErrorGuardia(
            f"No se permite escribir en {libreria}.",
            "Agrégala a sas.librerias_escritura en proyecto.yaml (una persona debe aprobarlo).",
        )
    if df.empty:
        raise ErrorDatos("No hay predicciones que publicar.")
    df = df.rename(columns=lambda c: str(c).upper())
    df = df.assign(CORTE=pd.Timestamp(corte.inicio))
    destino, temporal = f"{libreria}.{tabla}", "_MLSAS_PUBLICAR"
    sesion.subir(df, "WORK", temporal)
    try:
        nombres = ", ".join(df.columns)
        existe = sesion.existe(libreria, tabla)
        if existe:
            _exigir_misma_forma(sesion, temporal, libreria, tabla)
            pasos = (
                f"delete from {destino} where CORTE in (select CORTE from work.{temporal}); "
                f"insert into {destino} ({nombres}) select {nombres} from work.{temporal};"
            )
        else:
            pasos = f"create table {destino} as select {nombres} from work.{temporal};"
        sesion.ejecutar(f"proc sql; {pasos} quit;", "publicar", p.librerias_escribibles)
        quedaron = sesion.consultar(
            f"select count(*) as N from {destino} "
            f"where CORTE in (select CORTE from work.{temporal})"
        )
    finally:
        sesion.enviar(f"proc sql; drop table work.{temporal}; quit;")
    filas = int(quedaron["N"].iloc[0])
    if filas != len(df):
        raise ErrorSAS(
            f"Se enviaron {len(df):,} filas a {destino} y quedaron {filas:,}.",
            "Repite la publicación: borra el corte y lo vuelve a subir.",
        )
    return {"tabla": destino, "corte": str(corte), "filas": filas, "creada": not existe}


def _exigir_misma_forma(sesion: Sesion, temporal: str, libreria: str, tabla: str) -> None:
    """Evita perder el corte por una columna distinta, o cortar textos sin que nadie lo note."""
    nuevas = {c["nombre"].upper(): c for c in sesion.columnas("WORK", temporal)}
    actuales = {c["nombre"].upper(): c for c in sesion.columnas(libreria, tabla)}
    problemas = [f"falta {c} en la tabla" for c in nuevas if c not in actuales]
    problemas += [f"sobra {c} en la tabla" for c in actuales if c not in nuevas]
    for nombre in (c for c in nuevas if c in actuales):
        nueva, actual = nuevas[nombre], actuales[nombre]
        if nueva["tipo"] != actual["tipo"]:
            problemas.append(f"{nombre} es de otro tipo")
        elif nueva["tipo"] == "char" and nueva["largo"] > actual["largo"]:
            problemas.append(f"{nombre} no cabe: mide {nueva['largo']} y hay {actual['largo']}")
    if problemas:
        raise ErrorDatos(
            f"Las predicciones no calzan con {libreria}.{tabla}: {'; '.join(problemas)}.",
            "No se tocó la tabla. Publica en una nueva (produccion.tabla_sas) o cámbiala en SAS.",
        )
