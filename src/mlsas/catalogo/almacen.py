"""El catálogo visto como uno solo, aunque esté en varias carpetas y en tres capas.

Las capas son la ficha (personas), el escaneo (SAS) y los diccionarios importados. Nunca se
copian entre sí: se unen aquí, al leer, y cada dato recuerda de dónde salió.

==============================  ==================================================
Dato                            Quién manda
==============================  ==================================================
Tipo, largo, formato, filas     el escaneo
Significado de una columna      la ficha; si no, el diccionario; si no, la etiqueta de SAS
Grano, clave, corte, cruces     sólo la ficha
Columnas prohibidas             la ficha; lo que nadie clasificó y parece personal, también
==============================  ==================================================
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from ..config import Proyecto
from ..errores import ErrorConfiguracion, ErrorMLSAS
from . import automatico, carpetas, codigos, ficha, sensibles
from .agregados import montos
from .nombres import es_familia, generalizar, nombre_archivo, separar
from .texto import leer_csv, plano, una_linea

SIN_DOCUMENTAR = "sin documentar"
DEL_FUTURO = "PUEDE TRAER INFORMACIÓN DEL FUTURO"
# «Se calcula con la compra del mes siguiente»: al predecir, ese dato todavía no existe.
_HABLA_DEL_FUTURO = re.compile(
    r"\b(?:mes(?:es)?|semanas?|dias|anos?|trimestres?|periodos?|cortes?|cierres?)"
    r" (?:siguiente|proxim|posterior)"
    r"|\b(?:siguientes?|proxim[oa]s?|posterior(?:es)?) (?:\d+ )?"
    r"(?:mes|semana|dias|ano|trimestre|periodo|corte|cierre)"
    r"|(?<!uso )(?<!usos )\bfutur[oa]s?\b(?! uso)"
    r"|\b(?:despues del|posterior(?:es)? al) (?:mes|corte|cierre)"
)
_FECHA_DE_CARGA = re.compile(
    r"\bdia (?:\w+ ){0,2}del? (?:mes|semana|trimestre) (?:siguiente|proxim)"
)


@dataclass
class Columna:
    """Una columna con lo que se sabe de ella en todas las capas."""

    nombre: str
    tipo: str = ""
    largo: str = ""
    formato: str = ""
    desde: str = ""
    significado: str = ""
    origen: str = SIN_DOCUMENTAR
    unidad: str = ""
    codigos: str = ""
    perfil: dict[str, str] = field(default_factory=dict)
    sensible: str = ""  # "prohibida" | "cuidado" | ""
    decidida: bool = True  # False: lo dice el nombre de la columna, no una persona
    otros: list[str] = field(default_factory=list)  # significados que no coinciden
    notas: list[str] = field(default_factory=list)  # lo que advierten los diccionarios
    existe: bool = True

    @property
    def documentada(self) -> bool:
        return self.origen != SIN_DOCUMENTAR

    def linea(self, con_notas: bool = True) -> str:
        """``SEGMENTO | char 1 | A premium, B masivo [ficha]``."""
        tipo = " ".join(t for t in (self.tipo or "?", self.largo) if t)
        detalles = [self.significado or "sin documentar"]
        if self.unidad:
            detalles.append(f"unidad: {self.unidad}")
        if self.codigos:
            detalles.append(f"códigos: {self.codigos}")
        texto = f"{self.nombre} | {tipo} | {'; '.join(detalles)}"
        if self.documentada:
            texto += f" [{self.origen}]"
        if medido := self._medido():
            texto += f" · {'; '.join(medido)} [perfil {self.perfil['corte']}]"
        if self.desde:
            texto += f" · existe desde {self.desde}"
        if self.otros:
            texto += f" · DICCIONARIOS EN CONFLICTO, otro dice: {' / '.join(self.otros)}"
        if self.sensible == sensibles.PROHIBIDA:
            texto += " · PROHIBIDA" + ("" if self.decidida else " (parece personal; clasifícala)")
        elif self.sensible == sensibles.CUIDADO:
            texto += " · SÓLO EN TOTALES DE 11 O MÁS"
        if not self.existe:
            texto += " · YA NO EXISTE EN SAS"
        if con_notas and self.notas:  # al final: quien recorta la línea no pierde «PROHIBIDA»
            texto += f" · nota: {' / '.join(self.notas)}"
        return texto

    def _medido(self) -> list[str]:
        vacios, valores = self.perfil.get("vacios", ""), self.perfil.get("valores", "")
        partes = [f"valores: {valores}" if valores else montos(self.perfil)]
        partes.append(f"vacía en {vacios}" if vacios not in ("", "0%") else "")
        return [parte for parte in partes if parte]


class Catalogo:
    """Lee cada archivo una sola vez. Si dos carpetas tienen el mismo dato, gana la primera."""

    def __init__(self, carpetas: list[Path], raiz: Path | None = None) -> None:
        self.carpetas = carpetas
        self.raiz = raiz
        self.ilegibles: dict[Path, ErrorMLSAS] = {}
        self._leidas: dict[Path, ficha.Ficha | None] = {}

    @classmethod
    def abrir(cls, p: Proyecto | None) -> Catalogo:
        return cls(carpetas.de_lectura(p), p.raiz if p else None)

    # --- fichas -----------------------------------------------------------------------

    @cached_property
    def archivos(self) -> dict[str, Path]:
        """Archivos de ficha por nombre (``dwh.clientes_mes``)."""
        salida: dict[str, Path] = {}
        for carpeta in self.carpetas:
            for ruta in sorted((carpeta / "tablas").glob("*.md")):
                salida.setdefault(ruta.stem.lower(), ruta)
        return salida

    def leer_ficha(self, ruta: Path) -> ficha.Ficha | None:
        """La ficha de un archivo, o ``None`` si no se puede leer (ver ``ilegibles``)."""
        if ruta not in self._leidas:
            try:
                self._leidas[ruta] = ficha.leer(ruta)
            except (ErrorMLSAS, OSError) as error:
                propio = error if isinstance(error, ErrorMLSAS) else ErrorMLSAS(str(error))
                self.ilegibles[ruta] = propio
                self._leidas[ruta] = None
        return self._leidas[ruta]

    @cached_property
    def fichas(self) -> dict[str, ficha.Ficha]:
        """Todas las fichas que se pueden leer, por nombre de tabla."""
        salida: dict[str, ficha.Ficha] = {}
        for ruta in self.archivos.values():
            leida = self.leer_ficha(ruta)
            if leida:
                salida.setdefault(leida.tabla, leida)
        return salida

    def ficha_de(self, tabla: str) -> ficha.Ficha | None:
        ruta = self.archivos.get(nombre_archivo(tabla))
        leida = self.leer_ficha(ruta) if ruta else None
        if leida and leida.tabla == tabla:
            return leida
        return self.fichas.get(tabla)  # el archivo puede llamarse de otra forma

    # --- lo automático ----------------------------------------------------------------

    @cached_property
    def automaticas(self) -> dict[str, tuple[Path, dict[str, str]]]:
        salida: dict[str, tuple[Path, dict[str, str]]] = {}
        for carpeta in self.carpetas:
            for tabla, fila in automatico.leer_tablas(carpeta).items():
                salida.setdefault(tabla, (carpeta, fila))
        return salida

    @cached_property
    def librerias(self) -> dict[str, dict[str, str]]:
        salida: dict[str, dict[str, str]] = {}
        for carpeta in self.carpetas:
            for libreria, fila in automatico.leer_librerias(carpeta).items():
                salida.setdefault(libreria, fila)
        return salida

    def auto(self, tabla: str) -> dict[str, str]:
        return self.automaticas.get(tabla, (None, {}))[1]

    def leer(self, tabla: str, clase: str) -> list[dict[str, str]]:
        """Un archivo de ``auto/`` de la tabla: ``columnas``, ``periodos``, ``perfil``..."""
        for carpeta in self.carpetas:
            filas = automatico.leer(carpeta, tabla, clase)
            if filas:
                return filas
        return []

    # --- diccionarios -----------------------------------------------------------------

    @cached_property
    def _diccionarios(self) -> dict[str, list[dict[str, str]]]:
        salida: dict[str, list[dict[str, str]]] = {}
        for carpeta in self.carpetas:
            for ruta in sorted((carpeta / "importado").glob("*.csv")):
                for fila in leer_csv(ruta):
                    nombre = fila.get("tabla", "").partition(".")[2]
                    salida.setdefault(generalizar(nombre), []).append(fila)
        return salida

    def diccionario(self, tabla: str) -> dict[str, list[dict[str, str]]]:
        """Lo importado para una tabla, por columna. En ``""`` va lo que dice de toda la tabla.

        ``?.CLIENTES`` es una tabla importada sin librería: sirve a la de cualquiera.
        """
        libreria, nombre = separar(tabla)
        salida: dict[str, list[dict[str, str]]] = {}
        for fila in self._diccionarios.get(generalizar(nombre), []):
            if fila["tabla"].partition(".")[0] in ("?", libreria):
                salida.setdefault(fila["columna"], []).append(fila)
        return salida

    def notas(self, tabla: str) -> dict[str, list[str]]:
        """Observaciones de los diccionarios, por columna. Primero, en ``""``, las de la tabla."""
        salida: dict[str, list[str]] = {"": []}
        for columna, filas in self.diccionario(tabla).items():
            textos = (_nota(f["notas"], f["fuente"]) for f in filas if f.get("notas"))
            salida[columna] = list(dict.fromkeys(textos))
        return {columna: textos for columna, textos in salida.items() if textos}

    # --- listas de códigos --------------------------------------------------------------

    @cached_property
    def listas(self) -> dict[str, Path]:
        """Archivos de ``codigos/``, por nombre."""
        salida: dict[str, Path] = {}
        for carpeta in self.carpetas:
            for ruta in sorted((carpeta / "codigos").glob("*.csv")):
                salida.setdefault(ruta.stem.lower(), ruta)
        return salida

    # --- unión ------------------------------------------------------------------------

    @cached_property
    def tablas(self) -> list[str]:
        return sorted({*self.fichas, *self.automaticas})

    def resolver(self, nombre: str) -> str:
        """Nombre completo de una tabla escrita como sea: sin librería, o con el mes al final."""
        buscada = una_linea(nombre).strip("'\"").upper()
        if buscada in self.automaticas:
            return buscada
        if "." in buscada and (familia := self.familia_de(buscada)):
            return familia
        if "." in buscada and (ruta := self.archivos.get(nombre_archivo(buscada))):
            if self.ficha_de(buscada):
                return buscada
            if ruta in self.ilegibles:
                error = self.ilegibles[ruta]
                raise ErrorConfiguracion(
                    f"La ficha {self.mostrar(ruta)} no se puede leer: {error.mensaje}",
                    error.que_hacer,
                )
        for forma in (str, generalizar):
            iguales = [t for t in self.tablas if forma(buscada) in (forma(t), forma(separar(t)[1]))]
            if len(iguales) == 1:
                return iguales[0]
            if iguales:
                raise ErrorConfiguracion(
                    f"Hay varias tablas con el nombre {buscada}: {', '.join(iguales)}.",
                    "Escribe el nombre con su librería.",
                )
        raise ErrorConfiguracion(
            f"No hay ninguna tabla {buscada} en el catálogo.", self.sugerir(buscada)
        )

    def como_empezar(self) -> str:
        """Qué hacer cuando todavía no hay ninguna tabla."""
        if self._diccionarios:
            return (
                "Lo importado se usa cuando SAS confirma qué tablas existen. Sigue con: "
                "mlsas catalogo escanear LIBRERIA"
            )
        return (
            "El catálogo está vacío. Empieza con: mlsas catalogo escanear LIBRERIA. Si todavía no "
            "hay conexión con SAS: mlsas catalogo importar DICCIONARIO.xlsx, o escribe la ficha en "
            "catalogo/tablas/libreria.tabla.md"
        )

    def sugerir(self, buscada: str) -> str:
        if not self.tablas:
            return self.como_empezar()
        cortos: dict[str, str] = {}
        for tabla in self.tablas:
            cortos.setdefault(separar(tabla)[1], tabla)
        parecidas = difflib.get_close_matches(buscada.rpartition(".")[2], cortos, 3)
        if parecidas:
            return "¿Quisiste decir " + " o ".join(cortos[c] for c in parecidas) + "?"
        return (
            'Búscala por tema con: mlsas catalogo buscar "tema". Si es nueva, escanea su '
            "librería. No adivines nombres de tablas."
        )

    def sin_clave(self, nombre: str) -> bool:
        """¿La ficha de esa tabla dice ``clave: ninguna``? Entonces cruzarla duplica filas."""
        try:
            leida = self.ficha_de(self.resolver(nombre))
        except ErrorMLSAS:  # no existe o está mal escrita: eso lo dice «validar»
            return False
        return bool(leida and leida.sin_clave)

    def familia_de(self, tabla: str) -> str:
        """La familia que hoy reúne a una tabla mensual, si la hay."""
        general = generalizar(tabla)
        for otra in self.automaticas:
            if es_familia(otra) and otra != tabla and generalizar(otra) == general:
                return otra
        return ""

    def marcas(self, tabla: str) -> dict[str, sensibles.Marca]:
        """Columnas prohibidas y de cuidado, y quién lo decidió."""
        leida = self.ficha_de(tabla)
        senaladas = [
            columna
            for columna, filas in self.diccionario(tabla).items()
            if columna and any(sensibles.dice_que_si(f.get("sensible")) for f in filas)
        ]
        return sensibles.marcas(
            leida.meta if leida else {}, self.leer(tabla, "columnas"), senaladas
        )

    def descripcion(self, tabla: str) -> tuple[str, str]:
        """Qué guarda la tabla y quién lo dice: ficha, diccionario o etiqueta de SAS."""
        leida = self.ficha_de(tabla)
        if leida and leida.campo("description"):
            return str(leida.campo("description")), "ficha"
        for fila in self.diccionario(tabla).get("", []):
            if fila.get("significado"):
                return fila["significado"], fila["fuente"] or "diccionario"
        etiqueta = self.auto(tabla).get("etiqueta", "")
        return etiqueta, "etiqueta de SAS" if etiqueta else ""

    def columnas(self, tabla: str) -> list[Columna]:
        """Las columnas de la tabla con todo lo que se sabe de cada una."""
        leida, fisicas = self.ficha_de(tabla), self.leer(tabla, "columnas")
        notas = leida.notas if leida else {}
        diccionario, observaciones = self.diccionario(tabla), self.notas(tabla)
        diccionario.pop("", None)
        perfil = {fila["columna"]: fila for fila in self.leer(tabla, "perfil")}
        marcas = self.marcas(tabla)
        por_nombre = {c["columna"].upper(): c for c in fisicas}
        salida = []
        for nombre in dict.fromkeys([*por_nombre, *notas, *diccionario]):
            fisica = por_nombre.get(nombre, {})
            columna = Columna(
                nombre,
                tipo=fisica.get("tipo", ""),
                largo=fisica.get("largo", ""),
                formato=fisica.get("formato", ""),
                desde=fisica.get("desde", ""),
                perfil=perfil.get(nombre, {}),
                notas=observaciones.get(nombre, []),
                existe=nombre in por_nombre or not fisicas,
            )
            _documentar(columna, notas.get(nombre, ""), diccionario.get(nombre, []), fisica)
            columna.codigos = columna.codigos or codigos.resumen(self, columna.formato)
            if nombre in marcas:
                columna.sensible = marcas[nombre].nivel
                columna.decidida = marcas[nombre].decidida
            salida.append(columna)
        return salida

    def mostrar(self, ruta: Path) -> str:
        """Ruta corta para mensajes: relativa al proyecto si se puede."""
        if self.raiz and ruta.is_relative_to(self.raiz):
            return ruta.relative_to(self.raiz).as_posix()
        return str(ruta)


def _nota(texto: str, fuente: str) -> str:
    """La observación con su fuente; delante, el aviso si la columna parece mirar adelante."""
    aviso = f"{DEL_FUTURO}, pregunta cuándo se conoce. "
    # «Listo el día 5 del mes siguiente» dice cuándo se carga, no con qué se calcula.
    parece = _HABLA_DEL_FUTURO.search(_FECHA_DE_CARGA.sub(" ", plano(texto)))
    return f"{aviso if parece else ''}{texto} [{fuente or 'diccionario'}]"


def _documentar(
    columna: Columna, nota: str, filas: list[dict[str, str]], fisica: dict[str, Any]
) -> None:
    """Elige el significado: ficha, diccionario o etiqueta, en ese orden."""
    significados = list(dict.fromkeys(f["significado"] for f in filas if f.get("significado")))
    for fila in filas:
        columna.unidad = columna.unidad or fila.get("unidad", "")
        columna.codigos = columna.codigos or fila.get("codigos", "")
    etiqueta = una_linea(fisica.get("etiqueta"))
    if nota:
        columna.significado, columna.origen = nota, "ficha"
    elif significados:
        columna.significado = significados[0]
        columna.origen = next(f["fuente"] for f in filas if f.get("significado")) or "diccionario"
        distintos = {re.sub(r"\W+", " ", plano(s)).strip(): s for s in significados}
        columna.otros = list(distintos.values())[1:]
    elif etiqueta and plano(etiqueta) != plano(columna.nombre):
        columna.significado, columna.origen = etiqueta, "etiqueta de SAS"
