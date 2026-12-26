"""Revisa las fichas: que se puedan leer, que estén completas y que coincidan con SAS.

Un **error** hace que alguien consulte mal (una columna que ya no existe, un corte del tipo
equivocado). Un **aviso** es algo que falta o que conviene mirar. Un borrador incompleto sólo da
avisos; una ficha marcada como revisada (``stable``) responde por lo que dice.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable
from datetime import date
from typing import Any

from ..config import Proyecto
from ..errores import ErrorMLSAS
from ..salida import Hallazgo
from . import indice, sensibles
from .almacen import Catalogo
from .ficha import (
    CARDINALIDADES,
    ESTADOS,
    GRANULARIDADES,
    OBLIGATORIOS,
    OPCIONALES,
    SUBCAMPOS,
    TIPO,
    TIPOS_DE_CORTE,
    Ficha,
    columnas_del_cruce,
)
from .importar import leer_mapeo
from .nombres import es_familia, nombre_archivo, separar
from .texto import contar, leer_texto, normal, una_linea

LARGO_DESCRIPCION = 200  # sale completa en el índice, que se lee muchas veces
_CAMPOS = (*OBLIGATORIOS, *OPCIONALES)
_EN_ESPANOL = {
    **dict.fromkeys(("estado", "estatus"), "status"),
    **dict.fromkeys(("titulo", "nombre"), "title"),
    **dict.fromkeys(("llave", "llaves", "claves"), "clave"),
    **dict.fromkeys(("tema", "area"), "dominio"),
    **dict.fromkeys(("dueno", "propietario"), "responsable"),
    **dict.fromkeys(("revisada", "verificada", "firma"), "verified"),
    **dict.fromkeys(("filtros", "filtro"), "filtros_siempre"),
    **dict.fromkeys(("joins", "relaciones", "cruce"), "cruces"),
    "descripcion": "description",
    "etiquetas": "tags",
    "vence": "stale_after",
    "reemplazo": "superseded_by",
}


def validar(p: Proyecto | None, tabla: str = "", hoy: date | None = None) -> dict[str, Any]:
    """Revisa una ficha, o todas y además lo que las rodea (índice, importaciones)."""
    catalogo, hoy = Catalogo.abrir(p), hoy or date.today()
    if tabla:
        leida = catalogo.ficha_de(catalogo.resolver(tabla))
        fichas = [leida] if leida else []
        hallazgos = []
    else:
        fichas = list(catalogo.fichas.values())
        hallazgos = [
            Hallazgo("error", catalogo.mostrar(ruta), f"no se puede leer: {e.mensaje}", e.que_hacer)
            for ruta, e in catalogo.ilegibles.items()
        ]
        hallazgos += [*_repetidas(catalogo), *_alrededor(catalogo)]
    for ficha in fichas:
        hallazgos += _Revision(catalogo, ficha, hoy).todo()
    orden = {"error": 0, "aviso": 1}
    hallazgos.sort(key=lambda h: (h.donde, orden.get(h.gravedad, 2)))
    return {"fichas": len(fichas) + len(catalogo.ilegibles), "hallazgos": hallazgos}


def como_texto(d: dict[str, Any]) -> str:
    lineas: list[str] = []
    donde = ""
    for h in d["hallazgos"]:
        if h.donde != donde:
            lineas += [""] * bool(lineas) + [h.donde]
            donde = h.donde
        lineas.append(f"  {h.gravedad.upper():5} {h.mensaje}")
        if h.que_hacer:
            lineas.append(f"        {h.que_hacer}")
    errores = sum(h.gravedad == "error" for h in d["hallazgos"])
    avisos = len(d["hallazgos"]) - errores
    resumen = f"{contar(d['fichas'], 'ficha revisada', 'fichas revisadas')}: "
    if d["hallazgos"]:
        resumen += f"{contar(errores, 'error', 'errores')} y {contar(avisos, 'aviso')}."
    elif d["fichas"]:
        resumen += "todo bien."
    else:
        resumen = "Todavía no hay fichas. Se crean con: mlsas catalogo escanear LIBRERIA"
    return "\n".join([*lineas, "", resumen] if lineas else [resumen])


def _parecido(nombre: str, opciones: Iterable[str]) -> str:
    cerca = difflib.get_close_matches(nombre, list(opciones), 1)
    return f"¿Quisiste decir {cerca[0]}?" if cerca else ""


# --- una ficha ------------------------------------------------------------------------------


class _Revision:
    """Junta lo que se encuentra en una ficha."""

    def __init__(self, catalogo: Catalogo, ficha: Ficha, hoy: date) -> None:
        self.catalogo, self.ficha, self.hoy = catalogo, ficha, hoy
        self.donde = catalogo.mostrar(ficha.ruta)
        self.columnas = {c["columna"]: c for c in catalogo.leer(ficha.tabla, "columnas")}
        self.hallazgos: list[Hallazgo] = []

    def error(self, mensaje: str, que_hacer: str = "") -> None:
        self.hallazgos.append(Hallazgo("error", self.donde, mensaje, que_hacer))

    def aviso(self, mensaje: str, que_hacer: str = "") -> None:
        self.hallazgos.append(Hallazgo("aviso", self.donde, mensaje, que_hacer))

    def todo(self) -> list[Hallazgo]:
        self._nombres_de_campos()
        self._completa()
        self._valores()
        self._cruces()
        self._archivo()
        if self.columnas:
            self._columnas_que_no_existen()
            self._tipo_del_corte()
            self._sin_clasificar()
        self._segun_el_escaneo()
        self._vigencia()
        return self.hallazgos

    def _nombres_de_campos(self) -> None:
        for campo in self.ficha.meta:
            if campo not in _CAMPOS and not str(campo).startswith("x-"):
                conocido = _EN_ESPANOL.get(normal(campo), "")
                pista = f"Se llama {conocido}." if conocido else _parecido(str(campo), _CAMPOS)
                self.aviso(f"el campo '{campo}' no se usa", pista or "Bórralo o pásalo al texto.")
        for campo in ("corte", "actualizacion", "sensibilidad"):
            valor = self.ficha.meta.get(campo)
            if valor and not isinstance(valor, dict):
                hijos = ", ".join(SUBCAMPOS[campo])
                self.error(f"{campo} no lleva un valor solo", f"Debajo van: {hijos}.")
            for hijo in valor if isinstance(valor, dict) else ():
                if hijo not in SUBCAMPOS[campo]:
                    pista = _parecido(str(hijo), SUBCAMPOS[campo])
                    self.aviso(f"el campo '{campo}.{hijo}' no se usa", pista)

    def _completa(self) -> None:
        f, faltan = self.ficha, self.ficha.faltantes()
        dudas = [duda for duda in f.pendientes() if duda not in faltan]
        # Cuando es lo único que falta, casi siempre es porque la tabla no tiene.
        sin_clave = "Si no tiene, porque repite filas, escribe clave: ninguna. "
        pista = sin_clave if faltan == ["clave"] else ""
        if f.estado == "stable":
            if faltan:
                self.error(
                    f"dice que está revisada y le falta: {', '.join(faltan)}",
                    f"{pista}Complétala, o cambia status a draft.",
                )
            if dudas:
                self.error(
                    f"dice que está revisada y tiene sin confirmar: {', '.join(dudas)}",
                    "Confírmalo con quien la conoce y borra la marca, o cambia status a draft.",
                )
            if huecos := f.huecos():
                self.error(f"quedó sin llenar: {', '.join(huecos[:4])}", "Escríbelo o bórralo.")
        elif f.estado == "draft":
            partes = [f"falta: {', '.join(faltan)}"] if faltan else []
            partes += [f"sin confirmar: {', '.join(dudas)}"] if dudas else []
            if partes:
                self.aviso(
                    f"borrador; {'; '.join(partes)}",
                    f"{pista}Mira qué preguntar con: mlsas catalogo ver {f.tabla}",
                )
            else:
                self.aviso(
                    "sigue en borrador y ya está completa",
                    "Si una persona la revisó, cambia status a stable y anótala en verified.",
                )

    def _valores(self) -> None:
        f = self.ficha
        if f.estado not in ESTADOS:
            pista = {"borrador": "draft", "revisada": "stable", "retirada": "deprecated"}
            sugerido = pista.get(f.estado.lower(), "")
            self.error(
                f"status dice '{f.estado}'",
                f"Es {sugerido}." if sugerido else f"Usa uno de: {', '.join(ESTADOS)}.",
            )
        if una_linea(f.meta.get("type")) != TIPO or normal(f.meta.get("privado")) != "true":
            self.aviso(
                f"le falta «type: {TIPO}» o «privado: true»",
                "Sin esas dos líneas no se detecta si la ficha termina en un repositorio público.",
            )
        largo = len(str(f.campo("description")))
        if largo > LARGO_DESCRIPCION:
            self.aviso(
                f"description tiene {largo} letras",
                f"Déjala en menos de {LARGO_DESCRIPCION}: el detalle va en el texto de abajo.",
            )
        for campo, opciones in (
            ("corte.tipo", TIPOS_DE_CORTE),
            ("corte.granularidad", GRANULARIDADES),
        ):
            valor = f.campo(campo)
            if valor and valor not in opciones:
                self.error(f"{campo} dice '{valor}'", f"Usa uno de: {', '.join(opciones)}.")

    def _cruces(self) -> None:
        for cruce in self.ficha.lista("cruces"):
            con = una_linea(cruce.get("con")).upper() if isinstance(cruce, dict) else ""
            if not con:
                self.error(
                    "un cruce no dice con qué tabla",
                    'Se escribe {con: LIB.TABLA, por: "COLUMNA", cardinalidad: "n:1"}.',
                )
                continue
            cardinalidad = una_linea(cruce.get("cardinalidad"))
            if cardinalidad not in CARDINALIDADES:
                self.error(
                    f"cruce con {con}: cardinalidad dice '{cardinalidad}'",
                    f"Usa una de: {', '.join(CARDINALIDADES)}. n:1 es muchas filas de esta tabla "
                    "por cada una de la otra.",
                )
            elif cardinalidad in ("1:n", "n:n") and not cruce.get("antes"):
                self.error(
                    f"cruce {cardinalidad} con {con}: duplica filas y no dice cómo evitarlo",
                    'Agrega antes: "cómo resumir la otra tabla primero".',
                )
            elif self.catalogo.sin_clave(con) and not cruce.get("antes"):
                self.error(
                    f"cruce {cardinalidad} con {con}: esa tabla no tiene clave y duplica filas",
                    'Agrega antes: "cómo resumir la otra tabla primero".',
                )
            self._columnas_del_cruce(con, una_linea(cruce.get("por")))

    def _columnas_del_cruce(self, con: str, por: str) -> None:
        try:
            otra = self.catalogo.resolver(con)
            ajenas = {c["columna"] for c in self.catalogo.leer(otra, "columnas")}
            pares, _ = columnas_del_cruce(por, ajenas & self.columnas.keys())
        except ErrorMLSAS as error:
            self.aviso(f"cruce con {con}: {error.mensaje}", error.que_hacer)
            return
        for propia, ajena in pares:
            if self.columnas and propia not in self.columnas:
                self._no_existe(f"cruce con {con}", propia)
            if ajenas and ajena not in ajenas:
                self.error(f"cruce con {con}: {otra} no tiene {ajena}", _parecido(ajena, ajenas))

    def _no_existe(self, donde: str, columna: str) -> None:
        pista = _parecido(columna, self.columnas)
        self.error(
            f"{donde}: {columna} no existe en la tabla",
            pista or f"Mira las que hay: mlsas catalogo columnas {self.ficha.tabla}",
        )

    def _columnas_que_no_existen(self) -> None:
        f = self.ficha
        usos = {
            "clave": f.clave,
            "corte.columna": f.lista("corte.columna"),
            **{
                f"sensibilidad.{campo}": f.lista(f"sensibilidad.{campo}")
                for campo in ("prohibidas", "cuidado", "permitidas")
            },
            "Columnas importantes": f.notas,
        }
        for donde, columnas in usos.items():
            for columna in map(una_linea, columnas):
                if columna.upper() not in self.columnas:
                    self._no_existe(donde, columna)

    def _tipo_del_corte(self) -> None:
        f = self.ficha
        columna, tipo = str(f.campo("corte.columna")).upper(), f.campo("corte.tipo")
        fisica, espera = self.columnas.get(columna), TIPOS_DE_CORTE.get(str(tipo))
        if fisica and espera and fisica["tipo"] != espera:
            posibles = [t for t, clase in TIPOS_DE_CORTE.items() if clase == fisica["tipo"]]
            self.error(
                f"corte.tipo dice {tipo}, pero en SAS {columna} es {fisica['tipo']} "
                f"(formato {fisica['formato'] or 'ninguno'})",
                f"Usa {' o '.join(posibles)}. Con el tipo equivocado SAS no da error: da cero "
                "filas.",
            )

    def _sin_clasificar(self) -> None:
        marcas = self.catalogo.marcas(self.ficha.tabla)
        sueltas = [columna for columna, marca in marcas.items() if not marca.decidida]
        if sueltas and self.ficha.estado == "stable":
            self.aviso(
                f"nadie ha clasificado: {', '.join(sueltas)}",
                "Parecen datos personales. Ponlas en sensibilidad: prohibidas, cuidado o "
                "permitidas. Mientras tanto se tratan como sensibles.",
            )
        permitidas = {una_linea(c).upper() for c in self.ficha.lista("sensibilidad.permitidas")}
        permitidas -= sensibles.numeros_de_factura(self.ficha.meta, [*self.columnas.values()])
        for columna in sorted(permitidas & self.columnas.keys()):
            etiqueta = self.columnas[columna].get("etiqueta", "")
            if sensibles.clasificar(columna, etiqueta) == sensibles.PROHIBIDA:
                self.aviso(
                    f"{columna} parece dato personal y está en permitidas",
                    "Déjala ahí sólo si una persona lo comprobó.",
                )

    def _segun_el_escaneo(self) -> None:
        f, auto = self.ficha, self.catalogo.auto(self.ficha.tabla)
        libreria = separar(f.tabla)[0]
        if auto.get("ausente"):
            self.aviso(
                f"el escaneo ya no la encontró en SAS ({auto['ausente']})",
                "Si la quitaron, cambia status a deprecated y di cuál la reemplaza.",
            )
        elif familia := self.catalogo.familia_de(f.tabla):
            self.aviso(
                f"ahora es parte de la familia {familia}",
                "Pasa lo útil a la ficha de la familia y borra ésta.",
            )
        elif not auto and libreria in self.catalogo.librerias:
            conocidas = [t for t in self.catalogo.automaticas if t.startswith(f"{libreria}.")]
            self.aviso(
                f"{f.tabla} no apareció al escanear {libreria}",
                _parecido(f.tabla, conocidas) or "Revisa el nombre.",
            )
        revisada = max((str(v.get("at", "")) for v in self._firmas()), default="")
        cambio = auto.get("cambio_estructura", "")
        if revisada and cambio[:10] > revisada[:10]:
            self.aviso(
                f"SAS cambió la tabla el {cambio[:10]}, después de la última revisión",
                "Mira qué cambió en cambios.md y vuelve a firmar en verified.",
            )
        for prueba in self.catalogo.leer(f.tabla, "pruebas"):
            repite = prueba["prueba"] == "clave" and "SE REPITE" in prueba["resultado"]
            # Con --clave se prueban otras: que se repita una de ésas no dice nada de la ficha.
            if repite and set(prueba.get("detalle", "").split(" + ")) == set(f.clave):
                self.aviso(
                    f"en el perfil de {prueba['corte']} la clave {prueba['resultado']}",
                    "Busca qué columna falta en clave. Si no la hay, escribe clave: ninguna.",
                )

    def _firmas(self) -> list[dict[str, Any]]:
        return [v for v in self.ficha.lista("verified") if isinstance(v, dict)]

    def _vigencia(self) -> None:
        f = self.ficha
        if vence := str(f.campo("stale_after")):
            try:
                vencida = date.fromisoformat(vence[:10]) < self.hoy
            except ValueError:
                self.aviso(f"stale_after dice '{vence}'", "Escribe la fecha así: 2027-06-30.")
            else:
                if vencida:
                    self.aviso(
                        f"venció el {vence[:10]}", "Revísala y pon una fecha nueva en stale_after."
                    )
        personas = [v for v in self._firmas() if str(v.get("by", "")).startswith(("human", "team"))]
        if f.estado == "stable" and not personas:
            self.aviso(
                "dice que está revisada y no dice por quién",
                'Agrega verified: [{by: "human:usuario", at: "2026-12-03"}].',
            )
        if f.estado == "deprecated" and not f.campo("superseded_by"):
            self.aviso("está retirada y no dice cuál usar", "Escríbela en superseded_by.")

    def _archivo(self) -> None:
        f = self.ficha
        esperado = nombre_archivo(f.tabla)
        if f.ruta.stem.lower() != esperado:
            self.aviso(
                f"el archivo debería llamarse {esperado}.md",
                "Cámbiale el nombre, o corrige el campo tabla.",
            )
        if es_familia(f.tabla) and f.campo("corte.tipo") not in ("", "nombre_tabla"):
            self.aviso(
                f"{f.tabla} es una tabla por fecha",
                "corte.tipo suele ser nombre_tabla: el corte va en el nombre.",
            )


# --- alrededor de las fichas ----------------------------------------------------------------


def _repetidas(catalogo: Catalogo) -> list[Hallazgo]:
    """Archivos que documentan una tabla que ya tiene ficha: el kit no los usa."""
    salida = []
    for ruta in catalogo.archivos.values():
        leida = catalogo.leer_ficha(ruta)
        usada = catalogo.fichas[leida.tabla].ruta if leida else ruta
        if usada != ruta:
            salida.append(
                Hallazgo(
                    "error",
                    catalogo.mostrar(ruta),
                    f"{leida.tabla} ya tiene otra ficha: {catalogo.mostrar(usada)}",
                    "Deja una sola.",
                )
            )
    return salida


def _alrededor(catalogo: Catalogo) -> list[Hallazgo]:
    salida = []
    for carpeta in catalogo.carpetas:
        for ruta in sorted((carpeta / "importado").glob("*.mapeo.yaml")):
            try:
                pendiente = not leer_mapeo(ruta).confirmado
            except ErrorMLSAS as error:
                salida.append(
                    Hallazgo("error", catalogo.mostrar(ruta), error.mensaje, error.que_hacer)
                )
                continue
            if pendiente:
                salida.append(
                    Hallazgo(
                        "aviso",
                        catalogo.mostrar(ruta),
                        "diccionario sin importar: falta confirmar su mapeo",
                        "Revísalo y repite «mlsas catalogo importar» con --confirmar.",
                    )
                )
        ruta = carpeta / indice.ARCHIVO
        if ruta.is_file() and leer_texto(ruta) != indice.para_archivo(carpeta):
            salida.append(
                Hallazgo(
                    "aviso",
                    catalogo.mostrar(ruta),
                    "está atrasado frente a las fichas",
                    "Actualízalo con: mlsas catalogo indice",
                )
            )
    return salida
