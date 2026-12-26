"""Compara un programa SAS con lo que el catálogo sabe de sus tablas, antes de enviarlo.

Es una ayuda, no un control: no ve los nombres que arma una macro ni el SQL que se manda directo
a otra base. El control de verdad es que la cuenta de SAS no tenga permiso sobre esas columnas.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import cached_property

from ..config import Proyecto
from ..salida import Hallazgo
from . import codigo_sas, corte, sensibles
from .almacen import DEL_FUTURO, Catalogo
from .codigo_sas import Fuente, Pieza, Unidad
from .nombres import generalizar
from .texto import recortar

_SIN_FICHA = ("SASHELP", "DICTIONARY", "SASUSER")
_NO_LEEN_FILAS = ("CONTENTS", "DATASETS")
_NUMERICOS = ("num", "fecha", "fechahora")
_MENOR = ("<", "<=", "LT", "LE")
_DESCARTAN = (">", ">=", "GT", "GE", "=", "EQ", "IN", "BETWEEN", "IS")
_DISTINTO = ("NE", "<>", "^=", "~=", "¬=")
_PREGUNTAN = ("MISSING", "NMISS", "N", "COALESCE")


def revisar_codigo(p: Proyecto | None, codigo: str) -> list[Hallazgo]:
    """Errores (columnas prohibidas) y avisos de un programa. Sin catálogo no hay qué comparar."""
    catalogo = Catalogo.abrir(p)
    if not catalogo.tablas:
        return []
    propias = p.librerias_escribibles if p else {"WORK"}
    return _Revision(catalogo, propias).todo(codigo)


class _Revision:
    def __init__(self, catalogo: Catalogo, propias: set[str]) -> None:
        self.catalogo = catalogo
        self.sin_revisar = {*propias, *_SIN_FICHA}  # tablas que hizo el programa, o de SAS
        self.prohibidas: dict[str, dict[str, sensibles.Marca]] = {}
        self.tipos: dict[str, dict[str, str]] = {}
        self.lineas: dict[tuple[str, str, str], list[int]] = {}

    def todo(self, codigo: str) -> list[Hallazgo]:
        programa = codigo_sas.leer(codigo, {})
        for unidad in programa.unidades:
            tablas = [(f, t) for f in unidad.fuentes for t in self._en_catalogo(f)]
            for fuente, tabla in tablas:
                self._estado(fuente, tabla)
                self._sin_clave(unidad, fuente, tabla)
                if unidad.clase not in _NO_LEEN_FILAS:
                    self._trae_todo(unidad, fuente, tabla)
                    self._sin_corte(unidad, fuente, tabla)
            if tablas:
                self._columnas(unidad)
        for linea in programa.directas:
            self._anotar(
                "aviso",
                linea,
                "este SQL va directo a otra base y no se revisa contra el catálogo",
                "Comprueba tú sus columnas y su filtro de fecha.",
            )
        return [
            Hallazgo(gravedad, _en_lineas(lineas), mensaje, que_hacer)
            for (gravedad, mensaje, que_hacer), lineas in sorted(
                self.lineas.items(), key=lambda x: (x[0][0] != "error", min(x[1]))
            )
        ]

    def _anotar(self, gravedad: str, linea: int, mensaje: str, que_hacer: str) -> None:
        lineas = self.lineas.setdefault((gravedad, mensaje, que_hacer), [])
        if linea not in lineas:
            lineas.append(linea)

    # --- qué tabla es -----------------------------------------------------------------

    @cached_property
    def _por_nombre(self) -> dict[str, str]:
        """``DWH.CLIENTES_{}`` -> ``DWH.CLIENTES_{AAAAMM}``: así se halla la tabla de un mes."""
        return {generalizar(t): t for t in self.catalogo.tablas}

    def _en_catalogo(self, fuente: Fuente) -> list[str]:
        """Las tablas del catálogo que nombra una fuente; avisa si no hay ninguna."""
        libreria = fuente.tabla.partition(".")[0]
        if not fuente.tabla or libreria in self.sin_revisar or "&" in libreria:
            return []
        if fuente.tabla.endswith(":"):
            comienzo = fuente.tabla[:-1].rstrip("0123456789")
            return [t for t in self.catalogo.tablas if t.startswith(comienzo)]
        tabla = fuente.tabla if fuente.tabla in self.catalogo.tablas else ""
        tabla = tabla or self._por_nombre.get(generalizar(fuente.tabla), "")
        if tabla:
            return [tabla]
        self._anotar(
            "aviso",
            fuente.linea,
            f"{fuente.tabla} no está en el catálogo",
            self.catalogo.sugerir(fuente.tabla),
        )
        return []

    def _estado(self, fuente: Fuente, tabla: str) -> None:
        ficha = self.catalogo.ficha_de(tabla)
        if ficha is None:
            mensaje = f"{tabla} no tiene ficha: nadie ha dicho su clave ni su corte"
            que_hacer = "Pregunta a quien la conoce y escribe su ficha antes de confiar en ella."
        elif ficha.estado == "deprecated":
            mensaje = f"{tabla} está retirada"
            que_hacer = f"Usa {ficha.campo('superseded_by') or 'otra: la ficha no dice cuál'}."
        elif ficha.estado == "draft":
            mensaje = f"la ficha de {tabla} es un borrador"
            que_hacer = "Confirma su clave y su corte con quien la conoce."
        else:
            return
        self._anotar("aviso", fuente.linea, mensaje, que_hacer)

    def _sin_clave(self, unidad: Unidad, fuente: Fuente, tabla: str) -> None:
        """Una tabla que repite filas, unida tal cual a otra, repite también las de esa otra."""
        ficha = self.catalogo.ficha_de(tabla)
        unida = unidad.clase == "SQL" and fuente not in unidad.fuentes[:1]
        if unida and ficha and ficha.sin_clave:
            self._anotar(
                "aviso",
                fuente.linea,
                f"{tabla} no tiene clave: unida así, repite las filas de las otras tablas",
                "Agrúpala antes por las columnas del cruce, en otro paso o en una subconsulta con "
                "group by. Si no, lo que sumes de las otras sale inflado.",
            )

    # --- columnas -----------------------------------------------------------------------

    def _prohibidas(self, tabla: str) -> dict[str, sensibles.Marca]:
        if tabla not in self.prohibidas:
            marcas = self.catalogo.marcas(tabla).items()
            self.prohibidas[tabla] = {c: m for c, m in marcas if m.nivel == sensibles.PROHIBIDA}
        return self.prohibidas[tabla]

    def _del_futuro(self, tabla: str, columna: str) -> bool:
        """Lo advierte un diccionario y la ficha todavía no explica esa columna."""
        notas = self.catalogo.notas(tabla).get(columna, [])
        if not any(nota.startswith(DEL_FUTURO) for nota in notas):
            return False
        ficha = self.catalogo.ficha_de(tabla)
        return not ficha or columna not in ficha.notas or f"columna {columna}" in ficha.pendientes()

    def _tipo(self, tabla: str, columna: str) -> str:
        if tabla not in self.tipos:
            columnas = self.catalogo.leer(tabla, "columnas")
            self.tipos[tabla] = {c["columna"].upper(): c["tipo"] for c in columnas}
        return self.tipos[tabla].get(columna, "")

    def _columnas(self, unidad: Unidad) -> None:
        """Columnas prohibidas o del futuro que se nombran, y comparaciones con faltantes."""
        for tabla, columna, linea in self._usadas(unidad):
            marca = self._prohibidas(tabla).get(columna)
            if marca:
                self._anotar(
                    "error",
                    linea,
                    f"{columna} de {tabla} está prohibida"
                    + ("" if marca.decidida else ": parece un dato personal y nadie la clasificó"),
                    "Quítala del programa. Si hace falta y no identifica a nadie, una persona la "
                    "pasa a cuidado o a permitidas en la ficha.",
                )
            elif self._del_futuro(tabla, columna):
                self._anotar(
                    "aviso",
                    linea,
                    f"{columna} de {tabla} puede traer información del futuro, según su "
                    "diccionario",
                    "Pregunta cuándo se conoce y anótalo en la ficha, en «Columnas importantes». "
                    "Si es después de predecir, no sirve para el modelo.",
                )
        cuidadas = set(_con_cuidado(unidad.piezas))
        for tabla, columna, i in self._ubicadas(unidad, unidad.piezas):
            sigue = unidad.piezas[i + 1].texto if i + 1 < len(unidad.piezas) else ""
            if (
                sigue in _MENOR
                and columna not in cuidadas
                and self._tipo(tabla, columna) in _NUMERICOS
            ):
                self._anotar(
                    "aviso",
                    unidad.piezas[i].linea,
                    f"{columna} {sigue} ... incluye las filas donde {columna} falta: para SAS un "
                    "faltante es menor que cualquier número",
                    f"Si no las quieres, agrega: and {corte.nombre_sas(columna)} is not missing",
                )

    def _usadas(self, unidad: Unidad) -> Iterator[tuple[str, str, int]]:
        """``(tabla, columna, línea)`` de lo que usa el paso, también en ``keep=`` y ``where=``."""
        for tabla, columna, i in self._ubicadas(unidad, unidad.piezas):
            yield tabla, columna, unidad.piezas[i].linea
        for fuente in unidad.fuentes:
            for tabla in self._en_catalogo(fuente):
                for pieza in (x for o in ("KEEP", "WHERE", "RENAME") for x in fuente.opcion(o)):
                    yield tabla, pieza.texto, pieza.linea

    def _ubicadas(self, unidad: Unidad, piezas: list[Pieza]) -> Iterator[tuple[str, str, int]]:
        """``(tabla, columna, posición)``: a qué tablas puede pertenecer cada nombre del paso."""
        for alias, i in codigo_sas.columnas_usadas(piezas):
            if alias in ("FIRST", "LAST"):
                alias = ""
            for fuente in _de_donde(unidad, alias):
                for tabla in self._en_catalogo(fuente):
                    yield tabla, piezas[i].texto, i

    def _trae_todo(self, unidad: Unidad, fuente: Fuente, tabla: str) -> None:
        quitadas = {x.texto for x in fuente.opcion("DROP")} | unidad.descartadas
        if unidad.clase == "SQL":
            completa = any(
                x.texto == "*" or fuente in _de_donde(unidad, x.texto) for x in unidad.estrellas
            )
        else:
            completa = not unidad.elige_columnas
        if not completa or fuente.opcion("KEEP"):
            return
        prohibidas = [c for c in self._prohibidas(tabla) if c not in quitadas]
        if prohibidas:
            self._anotar(
                "error",
                fuente.linea,
                f"trae todas las columnas de {tabla}, también las prohibidas: "
                + recortar(", ".join(prohibidas), 120),
                "Escribe sólo las columnas que necesitas, o elígelas con (keep=...).",
            )
        elif unidad.clase == "SQL":
            self._anotar(
                "aviso",
                fuente.linea,
                f"SELECT * trae todas las columnas de {tabla}",
                "Escribe las que necesitas: así una columna nueva no entra sin que nadie la vea.",
            )

    # --- corte --------------------------------------------------------------------------

    def _sin_corte(self, unidad: Unidad, fuente: Fuente, tabla: str) -> None:
        ficha = self.catalogo.ficha_de(tabla)
        columna = str(ficha.campo("corte.columna")).upper() if ficha else ""
        if not columna:
            return
        filtros = [*unidad.filtro, *unidad.grupo, *fuente.opcion("WHERE")]
        if any(pieza.texto == columna for pieza in filtros):
            return
        ejemplo = corte.en_programas(tabla, columna, str(ficha.campo("corte.tipo")))
        self._anotar(
            "aviso",
            fuente.linea,
            f"no filtra {tabla} por {columna}: se leen todos los cortes",
            f"Agrega: {ejemplo}" if ejemplo else "Agrega el filtro de fecha.",
        )


def _de_donde(unidad: Unidad, alias: str) -> list[Fuente]:
    """Las fuentes que responden a un alias; sin alias, todas las del SELECT."""
    if not alias:
        return unidad.fuentes
    actual: Unidad | None = unidad
    while actual:
        for fuente in actual.fuentes:
            if alias == (fuente.alias or fuente.tabla.partition(".")[2]):
                return [fuente]
        actual = actual.padre
    return []


def _con_cuidado(piezas: list[Pieza]) -> Iterator[str]:
    """Columnas con otra condición que ya deja fuera los faltantes, o que pregunta por ellos."""
    for _, i in codigo_sas.columnas_usadas(piezas):
        siguientes = [x.texto for x in piezas[i + 1 : i + 3]] + ["", ""]
        inicio = i - 2 if piezas[i - 1].texto == "." else i  # donde empieza «t.SALDO»
        antes = [x.texto for x in piezas[max(0, inicio - 2) : inicio]]
        if (
            siguientes[0] in _DESCARTAN
            or (siguientes[0] in _DISTINTO and siguientes[1] == ".")
            or (antes[-1:] == ["("] and antes[0] in _PREGUNTAN)
            or (antes[-1:] and antes[-1] in _MENOR)  # 0 < SALDO
        ):
            yield piezas[i].texto


def _en_lineas(lineas: list[int]) -> str:
    lineas = sorted(lineas)
    if len(lineas) == 1:
        return f"línea {lineas[0]}"
    resto = f" y {len(lineas) - 5} más" if len(lineas) > 5 else ""
    return f"líneas {', '.join(map(str, lineas[:5]))}{resto}"
