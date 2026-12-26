"""La ficha de una tabla: un archivo Markdown que escriben las personas.

Arriba, entre dos líneas ``---``, van los campos que el kit comprueba (grano, clave, corte,
cruces, columnas prohibidas). Abajo va texto libre en secciones. Un escaneo crea la ficha en
blanco una sola vez y nunca vuelve a abrirla para escribir.
"""

from __future__ import annotations

import re
from collections.abc import Container, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..errores import ErrorConfiguracion
from . import yaml_texto
from .nombres import es_familia, nombre_archivo, separar
from .sensibles import CUIDADO, PROHIBIDA, marcas, numeros_de_factura
from .texto import como_lista, leer_texto, normal, plano, una_linea

TIPO = "Tabla SAS"  # marca fija: por ella se reconoce una ficha que se fue a un repo público
ESTADOS = ("draft", "stable", "deprecated")
CARDINALIDADES = ("1:1", "n:1", "1:n", "n:n")
GRANULARIDADES = ("dia", "semana", "mes", "trimestre", "anio")

# Tipo de corte -> tipo que SAS reporta para esa columna ("" si no hay columna).
TIPOS_DE_CORTE = {
    "fecha_sas": "fecha",
    "fecha_hora_sas": "fechahora",
    "yyyymm_num": "num",
    "yyyymmdd_num": "num",
    "yyyymm_char": "char",
    "nombre_tabla": "",
    "sin_corte": "",
}

OBLIGATORIOS = (
    *("type", "title", "description", "status", "tabla"),
    *("grano", "clave", "corte", "sensibilidad"),
)
OPCIONALES = (
    *("privado", "tags", "sinonimos", "dominio", "responsable"),
    *("filtros_siempre", "cruces", "actualizacion"),
    *("sources", "generated", "verified", "stale_after", "superseded_by"),
)
SUBCAMPOS = {
    "corte": ("columna", "tipo", "granularidad", "representa", "vigente"),
    "actualizacion": (
        *("frecuencia", "disponible", "rezago_dias"),
        *("reescribe_historia", "historia_desde"),
    ),
    "sensibilidad": ("nivel", "prohibidas", "cuidado", "permitidas"),
    "cruces": ("con", "por", "cardinalidad", "antes"),
}

_DEL_CORTE = {"corte", "dia", "fecha", "semana", "mes", "periodo", "anio", "ano"}

# Las ocho preguntas que llenan una ficha. Cada una dice qué campos completa.
PREGUNTAS = (
    (
        "¿Qué representa una fila? ¿Qué columnas, juntas, no se repiten? ¿O siempre se repiten?",
        ("grano", "clave"),
    ),
    (
        "¿Qué columna dice de qué fecha es cada fila? ¿Cómo sabes cuál es el último corte "
        "completo y qué día suele estar listo?",
        ("corte", "actualizacion.disponible"),
    ),
    ("¿Qué condición pones siempre, casi sin pensarlo?", ("filtros_siempre",)),
    (
        "¿Con qué otras tablas la cruzas y por cuáles columnas? ¿Alguna duplica filas?",
        ("cruces",),
    ),
    (
        "¿Qué columna engaña: nombre raro, otra unidad, un código que significa «no sé»?",
        ("# Trampas",),
    ),
    ("¿Se corrigen los meses anteriores?", ("actualizacion.reescribe_historia",)),
    (
        "¿Qué columnas identifican a una persona o no se deben mostrar?",
        ("sensibilidad.nivel",),
    ),
    (
        "¿Para qué pregunta usa la gente esta tabla y no debería? ¿Cuál es la correcta?",
        ("# No usar para",),
    ),
)

_ENCABEZADO = re.compile(r"\A(\s*---[ \t]*\n)(.*?)\n---[ \t]*(?:\n(.*))?\Z", re.S)
_COMENTARIO = re.compile(r"<!--.*?-->", re.S)
_HUECO = re.compile(r"<[A-ZÁÉÍÓÚÑ¿][^<>a-záéíóúñ\n]{2,90}>")
_SIN_CLAVE = re.compile(r"(?:ningun[oa]|no (?:tiene|hay)|sin (?:clave|llave)|se repite)\b.*|no")
_PARA_BUSCAR = ("sinonimos", "tags")  # ahí «pendiente» es una palabra más, no una duda

# Cómo se anota que algo no está confirmado. «Pendiente» y «por confirmar» también son estados de
# una factura o de un pedido: sólo cuentan donde no pueden ser un código más.
_ABRE = r"(?-i:(?<![A-Z\d] ))[(\[] ?"  # «P (pendiente)» explica un código
_ACCION = r"(?:(?:confirma|defini|valida|verifica)(?:r|ci[oó]n)|revis(?:ar|i[oó]n)|preguntar)\b"
_SIN_HACER = rf"(?:(?:por|sin|a) |falta (?:por )?|pendiente,? (?:de |por )?){_ACCION}"
_PALABRA = r"(?:supuest[oa]|pendiente|provisional)"
_EN_TEXTO = re.compile(
    rf"(?-i:\bSUPUEST[OA]S?\b)|(?:^|{_ABRE}|[.;] ){_SIN_HACER}|{_ABRE}confirmar\b"
    rf"|(?:^|{_ABRE}){_PALABRA} ?:"
    # Tras un punto también, salvo que sea otro código: «PAGADA: ya se cobró. PENDIENTE: aún no».
    r"|(?-i:^(?:(?!\b[A-ZÑ]{2,}:).)*\. (?:PENDIENTE|PROVISIONAL)(?=:|\W*$))",
    re.I,
)
_EN_CAMPO = re.compile(  # un campo es corto: aquí también cuenta lo que va al final o tras una raya
    rf"{_EN_TEXTO.pattern}|(?:, |[—–-] ){_SIN_HACER}"
    rf"|(?:^|{_ABRE}|[—–-] ){_PALABRA}(?=$|[)\].]| [(—–-])"
    r"|(?-i:[a-zñáéíóú\d)]{3}(?<!estado)[,;.]? (?:PENDIENTE|PROVISIONAL)(?=$|[:).;]))",
    re.I,
)
_SOLO_LA_MARCA = re.compile(rf"\W*(?:{_PALABRA}|{_SIN_HACER})\W*", re.I)
_TITULO_PENDIENTE = re.compile(
    rf"(?:supuestos?|pendientes?(?=\W*$| y )|(?:pendientes? )?(?:por|sin|de) {_ACCION})\b", re.I
)
_TRAS_NUMERAL = re.compile(r"""(?:[^"'#]|"[^"]*"|'[^']*'|(?<=\S)#)*(?<!\S)#(.*)""")
_NOTA = re.compile(
    r"\s*[-*]\s+(`[^`]+`(?:\s*(?:,|/|y)\s*`[^`]+`)*|[A-Z_][A-Z0-9_]{1,31}(?=\s*[:—–-]))"
    r"\s*[:—–-]*\s*(.*)"
)


@dataclass
class Ficha:
    """Una ficha ya leída."""

    ruta: Path
    meta: dict[str, Any]
    secciones: dict[str, str] = field(default_factory=dict)  # título -> texto
    notas: dict[str, str] = field(default_factory=dict)  # columna -> qué significa
    comentarios: list[tuple[str, str]] = field(default_factory=list)  # campo y lo que va tras «#»

    @property
    def tabla(self) -> str:
        return una_linea(self.meta.get("tabla")).upper()

    @property
    def estado(self) -> str:
        return una_linea(self.meta.get("status")) or "draft"

    def campo(self, nombre: str) -> Any:
        """Valor de ``grano`` o ``corte.tipo``; vacío si falta, o si sólo dice que falta."""
        valor: Any = self.meta
        for parte in nombre.split("."):
            valor = valor.get(parte) if isinstance(valor, dict) else None
        if isinstance(valor, str):
            return "" if _no_dice_nada(valor) else valor.strip()
        return "" if valor is None else valor

    def lista(self, nombre: str) -> list[Any]:
        valores = [v for v in como_lista(self.campo(nombre)) if v not in (None, "")]
        return valores if nombre in _PARA_BUSCAR else [v for v in valores if not _no_dice_nada(v)]

    @property
    def sin_clave(self) -> bool:
        """``clave: ninguna``: la tabla repite filas. Es una respuesta, no un campo por llenar."""
        valores = [plano(una_linea(valor)) for valor in self.lista("clave")]
        return bool(valores) and all(map(_SIN_CLAVE.fullmatch, valores))

    @property
    def clave(self) -> list[str]:
        """Las columnas que juntas no se repiten; vacía si no se sabe o si no hay."""
        return [] if self.sin_clave else [una_linea(c).upper() for c in self.lista("clave")]

    def seccion(self, titulo: str) -> str:
        """Texto de la sección cuyo título empieza así, sin importar acentos ni mayúsculas."""
        for nombre, texto in self.secciones.items():
            if plano(nombre).startswith(plano(titulo)):
                return texto
        return ""

    def faltantes(self) -> list[str]:
        """Campos imprescindibles que siguen vacíos."""
        campos = ["title", "description", "grano", "clave", "corte.tipo", "sensibilidad.nivel"]
        if self.campo("corte.tipo") not in ("sin_corte", "nombre_tabla"):
            campos.insert(4, "corte.columna")
        return [campo for campo in campos if not self.lista(campo)]

    def pendientes(self) -> list[str]:
        """Lo que alguien escribió como SUPUESTO, PENDIENTE, PROVISIONAL o «por confirmar»."""
        encabezado = [*_textos(self.meta), *self.comentarios]
        dudas = [campo for campo, texto in encabezado if _EN_CAMPO.search(texto)]
        dudas += [
            f"columna {columna}"
            for columna, nota in self.notas.items()
            if _EN_TEXTO.search(_sin_codigo(nota))
        ]
        for titulo, texto in self.secciones.items():
            if self.notas and plano(titulo).startswith("columnas"):
                continue  # ya se vio, columna por columna
            lineas = [re.sub(r"^[-*+>] +", "", linea) for linea in _sin_codigo(texto).splitlines()]
            por_el_titulo = texto and _TITULO_PENDIENTE.match(titulo)
            if por_el_titulo or any(map(_EN_TEXTO.search, lineas)):
                dudas.append(titulo)
        return list(dict.fromkeys(dudas))

    def huecos(self) -> list[str]:
        """Los ``<TEXTO EN MAYÚSCULAS>`` que nadie ha reemplazado."""
        vistos = _HUECO.findall(yaml_texto.escalar(self.meta))
        for texto in self.secciones.values():
            vistos += _HUECO.findall(re.sub(r"```.*?(?:```|\Z)", "", texto, flags=re.S))
        return list(dict.fromkeys(vistos))

    def preguntas(self) -> list[str]:
        """Lo que falta saber o confirmar, como pregunta para quien conoce la tabla."""
        dudas = [plano(duda) for duda in self.pendientes()]
        return [
            pregunta
            for pregunta, campos in PREGUNTAS
            if any(self._falta(campo, dudas) for campo in campos)
        ]

    def _falta(self, campo: str, dudas: list[str]) -> bool:
        if any(duda.startswith(plano(campo.removeprefix("# "))) for duda in dudas):
            return True
        if campo.startswith("# "):
            return not self.seccion(campo[2:]).strip()
        if campo == "corte":
            return self.campo("corte.tipo") not in TIPOS_DE_CORTE
        if campo == "actualizacion.reescribe_historia":
            return self.campo(campo) in ("", "desconocido")
        return not self.lista(campo)


def _textos(valor: Any, campo: str = "") -> Iterator[tuple[str, str]]:
    """Cada texto del encabezado con el nombre de su campo: ``corte.representa``, ``cruces.por``."""
    if isinstance(valor, dict):
        for hijo, dentro in valor.items():
            yield from _textos(dentro, f"{campo}.{hijo}".lstrip("."))
    elif isinstance(valor, list):
        for dentro in valor:
            yield from _textos(dentro, campo)
    elif campo not in _PARA_BUSCAR:
        yield campo, una_linea(valor)


def _comentarios(encabezado: str) -> Iterator[tuple[str, str]]:
    """Cada comentario con su campo. YAML los descarta, y ``clave`` no deja anotar en otro lado.

    El que va solo, justo arriba de un campo y alineado con él, habla de ese campo.
    """
    campo, padre = "encabezado", ""
    solos: list[tuple[str, str]] = []  # sangría y texto de los que esperan a ver qué sigue
    for linea in [*encabezado.splitlines(), ""]:
        sangria = re.match(r" *", linea)[0]
        comentario = _TRAS_NUMERAL.match(linea)
        if linea.startswith(f"{sangria}#"):
            solos.append((sangria, comentario[1].strip()))
            continue
        anterior, alineado = campo, None
        if nombre := re.match(r" *([\w-]+):", linea):
            padre = padre if sangria else nombre[1]
            campo, alineado = f"{padre}.{nombre[1]}" if sangria else padre, sangria
        yield from ((campo if s == alineado else anterior, texto) for s, texto in solos)
        solos = []
        if comentario:
            yield campo, comentario[1].strip()


def _sin_codigo(texto: str) -> str:
    """En un programa, ``PENDIENTE`` es un valor."""
    return re.sub(r"```.*?(?:```|\Z)|`[^`]*`", " ", texto, flags=re.S).replace("**", "")


def _no_dice_nada(valor: object) -> bool:
    """¿Vacío, con el hueco ``<...>`` de la ficha en blanco, o sólo «pendiente»?"""
    texto = una_linea(valor)
    return bool(not texto or _HUECO.fullmatch(texto) or _SOLO_LA_MARCA.fullmatch(texto))


def columnas_del_cruce(
    por: str, comunes: Container[str] = ()
) -> tuple[list[tuple[str, str]], bool]:
    """``"COD, FECHA = FECHA_MOV"`` -> ``[("COD", "COD"), ("FECHA", "FECHA_MOV")]``.

    También dice si el cruce nombra el corte. En ``"COD y mes"``, ``mes`` es el corte de cada
    tabla, que casi nunca se llama igual en las dos: no cuenta como columna, salvo que esté en
    ``comunes`` (las que tienen ambas).
    """
    pares, del_corte = [], False
    for parte in re.split(r"(?i)\s*(?:,|\by\b|\band\b)\s*", por.strip()):
        if normal(parte) in _DEL_CORTE and parte.islower() and parte.upper() not in comunes:
            del_corte = True
            continue
        columnas = re.fullmatch(r"([A-Z_]\w*)(?:\s*=\s*([A-Z_]\w*))?", parte.upper())
        if not columnas:
            raise ErrorConfiguracion("«por» no es una lista de columnas, como A, B = C")
        pares.append((columnas[1], columnas[2] or columnas[1]))
    if not pares:
        raise ErrorConfiguracion("«por» sólo dice el corte; falta la columna que une las tablas")
    return pares, del_corte


# --- lectura --------------------------------------------------------------------------------


def interpretar(texto: str, ruta: Path) -> Ficha:
    """Lee el texto de una ficha. Los errores dicen en qué línea están."""
    partes = _ENCABEZADO.match(texto)
    if not partes:
        raise ErrorConfiguracion(
            "falta el encabezado",
            "La ficha empieza con una línea ---, siguen los campos y otra línea --- los cierra.",
        )
    meta = yaml_texto.leer(partes[2], lineas_antes=partes[1].count("\n"))
    secciones = _separar_secciones(partes[3] or "")
    ficha = Ficha(ruta, meta, secciones)
    if not ficha.tabla:
        raise ErrorConfiguracion(
            "no dice de qué tabla es", "Agrega «tabla: LIBRERIA.TABLA» en el encabezado."
        )
    separar(ficha.tabla)
    ficha.notas = _leer_notas(ficha.seccion("columnas"))
    ficha.comentarios = list(_comentarios(partes[2]))
    return ficha


def leer(ruta: Path) -> Ficha:
    return interpretar(leer_texto(ruta), ruta)


def _separar_secciones(cuerpo: str) -> dict[str, str]:
    secciones: dict[str, list[str]] = {}
    lineas: list[str] = []
    en_codigo = False
    for linea in _COMENTARIO.sub("", cuerpo).splitlines():
        if linea.lstrip().startswith("```"):
            en_codigo = not en_codigo
        titulo = None if en_codigo else re.match(r"#{1,4}\s+(.+?)\s*#*$", linea)
        if titulo:
            lineas = secciones.setdefault(titulo[1], [])
        else:
            lineas.append(linea)
    return {titulo: "\n".join(texto).strip() for titulo, texto in secciones.items()}


def _leer_notas(texto: str) -> dict[str, str]:
    notas: dict[str, str] = {}
    actuales: list[str] = []
    for linea in texto.splitlines():
        nota = _NOTA.fullmatch(linea)
        if nota:
            actuales = [n.strip().upper() for n in re.findall(r"`([^`]+)`", nota[1]) or [nota[1]]]
            notas.update(dict.fromkeys(actuales, nota[2].strip()))
        elif linea.startswith("  ") and linea.strip() and actuales:  # la nota sigue abajo
            for nombre in actuales:
                notas[nombre] = f"{notas[nombre]} {linea.strip()}".strip()
        else:
            actuales = []
    return notas


# --- ficha en blanco ------------------------------------------------------------------------

_PARECE_CORTE = re.compile(r"corte|cierre|periodo|proceso|carga|foto|aaaamm|yyyymm|anio_?mes|^mes$")


def posibles_cortes(columnas: list[dict[str, str]]) -> str:
    """Columnas que podrían decir de qué fecha es cada fila, para ayudar a quien llena."""
    candidatas = []
    for columna in columnas:
        nombre, tipo = columna["columna"], columna.get("tipo")
        probable = bool(_PARECE_CORTE.search(plano(nombre)))
        if tipo == "fecha":
            candidatas.append((not probable, f"{nombre} es fecha_sas"))
        elif tipo == "fechahora":
            candidatas.append((not probable, f"{nombre} es fecha_hora_sas"))
        elif probable:
            candidatas.append((False, f"{nombre} es {tipo} {columna.get('largo', '')}".strip()))
    return "; ".join(texto for _, texto in sorted(candidatas, key=lambda c: c[0])[:4])


def en_blanco(tabla: dict[str, Any], ahora: str) -> str:
    """Ficha nueva a partir de lo que vio el escaneo. Lo que propone lo decide una persona."""
    nombre, columnas = tabla["tabla"], tabla["columnas"]
    meta = {"tabla": nombre, "description": tabla.get("etiqueta")}
    sensibles = marcas(meta, columnas)
    permitidas = "parecen datos personales y no lo son: [NOMBRE_COMERCIAL]"
    if facturas := numeros_de_factura(meta, columnas):
        permitidas = (
            f"{', '.join(sorted(facturas))} parece el número de la factura: si es así, escríbelo "
            "aquí; si es de una persona, en prohibidas"
        )

    def de_nivel(nivel: str) -> str:
        return yaml_texto.escalar(sorted(c for c, m in sensibles.items() if m.nivel == nivel))

    fechas = posibles_cortes(columnas)
    indices = una_linea(tabla.get("indices"))
    orden = una_linea(tabla.get("orden"))
    pistas = [f"índices: {indices}"] if indices else []
    pistas += [f"orden: {orden}"] if orden else []
    clave = (
        "clave: []                   # las que juntas no se repiten: [ID_CLIENTE, FECHA_CORTE]\n"
        "                            # si no hay, porque repite filas, escribe clave: ninguna"
    )
    if pistas:
        clave += f"\n                            # el escaneo vio {'; '.join(pistas)}"
    descripcion = una_linea(tabla.get("etiqueta"))
    if descripcion.upper() in ("", nombre, nombre.split(".")[1]):
        descripcion = "<QUÉ GUARDA, EN UNA FRASE>"
    if es_familia(nombre):
        corte = (
            "corte:                      # hay una tabla por fecha: el corte va en el nombre\n"
            "  tipo: nombre_tabla\n"
            f"  granularidad: {'mes' if nombre.endswith('{AAAAMM}') else 'dia'}"
        )
    else:
        corte = (
            "corte:                      # la columna que dice de qué mes o día es cada fila\n"
            '  columna: "<COLUMNA>"'
            + (f"      # el escaneo vio: {fechas}" if fechas else "")
            + '\n  tipo: "<TIPO>"            # uno de: '
            + ", ".join(t for t in TIPOS_DE_CORTE if t != "nombre_tabla")
            + "\n  granularidad: mes         # dia, semana, mes, trimestre o anio"
            '\n  representa: "<QUÉ DÍA GUARDA>"    # "último día del mes"'
        )
    return f"""---
# FICHA DE {nombre}
# El escaneo la creó una vez y no la vuelve a tocar: desde ahora es tuya.
# Cambia lo que está entre < >. Lo que no sepas, déjalo: «mlsas catalogo validar» te lo recuerda.
# Lo que va después de # es ayuda; puedes borrarlo. Escribe los textos entre comillas dobles.

# 1. Qué es
type: {TIPO}             # no lo cambies: así se reconoce una ficha
privado: true               # no lo cambies: evita que se publique por error
tabla: {yaml_texto.escalar(nombre)}
title: "<NOMBRE CORTO, COMO LE DICE LA GENTE>"
description: {yaml_texto.escalar(descripcion)}      # una frase; sale en el índice
status: draft               # draft: borrador; stable: ya la revisó una persona; deprecated: no usar
dominio: "<TEMA: CLIENTES, VENTAS, INVENTARIO...>"      # agrupa las tablas en el índice
sinonimos: []               # otros nombres que usa la gente: [cartera, base de clientes]

# 2. Cómo leerla sin equivocarse (lo que más errores evita)
grano: "<UNA FILA ES...>"       # "un cliente por mes de cierre"
{clave}
{corte}
filtros_siempre: []         # lo que casi nadie debe omitir: ["ESTADO = 'A'"]
cruces: []                  # con qué tablas se une y si duplica filas. Quita los # para usarlas:
#  - {{con: DWH.PRODUCTOS, por: "COD_PRODUCTO", cardinalidad: "n:1"}}
#  - {{con: DWH.PAGOS, por: "ID_CLIENTE", cardinalidad: "1:n", antes: "sumar por cliente y mes"}}

# 3. Cuándo está lista
actualizacion:
  frecuencia: "<DIARIA, SEMANAL, MENSUAL O EVENTUAL>"
  disponible: "<CUÁNDO QUEDA COMPLETA>"     # "quinto día hábil, antes de las 9:00"
  rezago_dias: 0
  reescribe_historia: desconocido   # si, no o desconocido: ¿corrigen los meses anteriores?

# 4. Qué no se puede mostrar. Es una propuesta por el nombre de las columnas: revísala
sensibilidad:
  nivel: "<PUBLICO, INTERNO, CONFIDENCIAL O RESTRINGIDO>"
  prohibidas: {de_nivel(PROHIBIDA)}     # ni en el código ni en resultados
  cuidado: {de_nivel(CUIDADO)}          # sólo en totales de 11 casos o más
  permitidas: []            # {permitidas}

# 5. Quién responde
responsable: "<EQUIPO O PUESTO, MEJOR QUE UNA PERSONA>"
verified: []                # al revisarla: [{{by: "human:tu-usuario", at: "2026-12-03"}}]
stale_after: ""             # cuándo volver a revisarla: "2027-06-30"
generated: {{by: "mlsas catalogo escanear", at: "{ahora}"}}
---

# Cuál corte usar

<!-- Cómo sabes cuál es el último corte completo y qué hacer si el más nuevo está a medias. -->

# Columnas importantes

<!-- Sólo las que más se usan o confunden, una por línea:
- `SALDO` — saldo al cierre en moneda local; negativo es saldo a favor del cliente.
Di unidad, códigos y trampas. Las demás se ven con: mlsas catalogo columnas {nombre} -->

# Trampas

<!-- Lo que hace que una consulta salga mal sin dar error, y cómo se escribe bien. -->

# Ejemplo

<!-- Una consulta que ya revisó una persona. Que devuelva totales, no filas. -->

# No usar para

<!-- Preguntas que parecen de esta tabla y se responden con otra. Di con cuál. -->
"""


def ruta(carpeta: Path, tabla: str) -> Path:
    """Dónde va la ficha de una tabla."""
    return carpeta / "tablas" / f"{nombre_archivo(tabla)}.md"
