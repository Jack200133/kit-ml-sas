"""Qué columnas no se pueden mostrar.

Hay dos niveles: **prohibida** (identifica a una persona: ni en el código ni en resultados) y
**cuidado** (sólo en agregados de 11 casos o más, y con una razón para usarla en un modelo).

Lo que diga la ficha manda. Lo que la ficha no menciona se clasifica por el nombre y la etiqueta,
nunca mirando valores, y si parece personal cuenta como prohibida hasta que alguien decida. La
lista de palabras ayuda, pero no reconoce abreviaturas raras: por eso hay que revisarla.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .texto import como_lista, plano

PROHIBIDA = "prohibida"
CUIDADO = "cuidado"

_IDENTIFICA = re.compile(
    r"\b(?:nom(?:b(?:re)?)?s?|ape(?:ll?(?:ido)?s?)?|razon social"
    r"|(?:full|first|last|middle|sur) ?name"
    r"|direc(?:cion(?:es)?)?|domicilios?|address"
    r"|tels?|telefonos?|cel|celular(?:es)?|movil(?:es)?|phones?|mobile|whatsapp"
    r"|correos?|e ?mails?|mail"
    r"|dpi|nit|cui|curp|rfc|dni|nie|cedulas?|rut|cuit|cuil|cpf|ssn|pasaportes?|passport|licencia"
    r"|iban|clabe|cvv|cvc|password|contrasena|pin|huella|biometric\w*|usuario|login|ip|imei"
    r"|placas?)\b"
    r"|^(?:num |numero |nro )?pan$"
    r"|\b(?:num|numero|nro|no|n|id|cod|codigo) (?:de )?(?:la |el )?"
    r"(?:documento|doc|identificacion|identidad)\b"
    r"|\b(?:num|numero|nro|no|n) (?:de )?(?:la |el )?(?:cuenta|cta|tarjeta|tarj|poliza)\b"
    # Nombres pegados, sin guion bajo: NUMDOC, NOMCLIENTE, TELCASA, CORREOELECTRONICO.
    r"|\b(?:num|nro)(?:doc|ident|cta|cuenta|tarj|tel)\w*|\bnom(?:bre)?(?:cli|per|usu|emp|tit)\w*"
    r"|\btel(?:efono)?(?:casa|cel|mov|ofi|trab)\w*|\bcorreo\w+|\bdir(?:casa|cli|res|dom|trab)\w*"
)
_DELICADA = re.compile(
    r"\b(?:nacimiento|nac|f(?:ec(?:ha)?|ch)?nac\w*|birth\w*|edad|age|genero|sexo|gender|etnia|raza"
    r"|religion|estado civil|nacionalidad|salud|diagnostico|discapacidad|salarios?|sueldos?"
    r"|ingresos?|income|patrimonio|latitud|longitud|lat|lon|lng|geo\w*|codigo postal|zip"
    r"|vendedor(?:es)?|ejecutivos?|asesor(?:es)?|gestor(?:es)?|cobrador(?:es)?|cajeros?"
    r"|empleados?|supervisor(?:es)?|medicos?|pacientes?)\b"
)
_NOMBRE_DE_COSA = re.compile(
    r"\bnom(?:b(?:re)?)?s? (?:de |del |la |el |los |las )*(?:producto|articulo|material|marca|linea"
    r"|familia|categoria|grupo|clase|tipo|estado|plan|servicio|promocion|campana|canal|sucursal"
    r"|agencia|oficina|centro|area|unidad|tienda|bodega|almacen|ruta|region|zona|pais|provincia"
    r"|departamento|municipio|ciudad|moneda|segmento|tabla|archivo|columna|campo|proceso"
    r"|variable|modelo)s?\b"
)
# «TIPO_TELEFONO» o «IND_CORREO» hablan de un dato personal, pero no lo contienen.
_HABLA_DE = re.compile(
    r"^(?:ind|indicador|flg|flag|es|tiene|usa|cant|cantidad|tipo|tip|fecha|fec|fch|dias|meses|pct"
    r"|porcentaje|monto|mto|saldo|total|estado)\b"
)
# NUM_DOC es el documento de una persona o el número de una factura, y TIPO_DOC va con los dos.
_NUM = r"(?:num|numero|nro|no|n|id|cod|codigo)"
_NUM_DOC = re.compile(rf"{_NUM} ?(?:documento|doc)(?: (?:ref|referencia|origen))?")
_VENTA = (
    r"(?:facturas?|comprobantes?|notas? (?:de )?(?:credito|debito)"
    r"|doc(?:umento)?s? (?:de )?(?:ventas?|vtas?)|(?:ventas?|vtas?) doc(?:umento)?s?)\b"
)
_FACTURA = re.compile(rf"\b{_VENTA}")
_NUM_FACTURA = re.compile(rf"(?:{_NUM} )?(?:(?:de|la|el|doc|documento) )*{_VENTA}")
_ALGUIEN = re.compile(
    r"\b(?:identi(?:dad|ficacion)|cli(?:ent\w*)?|person\w*|titular\w*|suscript\w*|abonad\w*"
    r"|afiliad\w*|soci[oa]s?|usuari[oa]s?)\b"
)
# Con un renglón por cliente o por mes, el número ya no es de una factura.
_RESUMEN = re.compile(
    r"\b(?:resumen|acum\w*|mensual(?:es)?|por (?:cada )?(?:client|person|titular|suscri|mes)\w*)\b"
)
_COD_CLIENTE = re.compile(rf"(?:{_NUM} ?)?(?:cliente|cli)(?: id)?")
_RENGLON = re.compile(rf"(?:{_NUM} ?)?(?:linea|renglon|item|partida|posicion)")
_OTRO_NUMERO = re.compile(
    rf"(?:{_NUM} ?)?(?:factura|fac|folio|correlativo|consecutivo|comprobante|transaccion)"
    rf"|{_NUM} ?venta|.*\bfacturas"
)
_ATIENDE = re.compile(r"\b(?:vendedor|ejecutivo|asesor|gestor|cobrador|cajero|supervisor)")
_SI = {
    "si",
    "s",
    "x",
    "1",
    "yes",
    "y",
    "true",
    "pii",
    "confidencial",
    "restringido",
    "alta",
    "alto",
}


@dataclass(frozen=True)
class Marca:
    """Nivel de una columna y quién lo dice: ``ficha``, ``diccionario`` o ``nombre``."""

    nivel: str
    origen: str

    @property
    def decidida(self) -> bool:
        return self.origen == "ficha"


def _palabras(valor: object) -> str:
    separado = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)|[\W_]+", " ", str(valor or ""))
    return " ".join(plano(separado).split())


def clasificar(nombre: str, etiqueta: str = "") -> str:
    """``"prohibida"``, ``"cuidado"`` o ``""`` según el nombre y la etiqueta."""
    nombre, etiqueta = _palabras(nombre), _palabras(etiqueta)
    factura = _NUM_DOC.fullmatch(nombre) and _NUM_FACTURA.match(etiqueta)
    if factura and not _IDENTIFICA.search(etiqueta, factura.end()):  # «Factura o NIT»: se marca
        return ""
    if _NOMBRE_DE_COSA.search(etiqueta):
        nombre = re.sub(r"\bnom(?:b(?:re)?)?s?\b", " ", nombre)
    for texto in (nombre, etiqueta):
        if not _HABLA_DE.search(texto) and _IDENTIFICA.search(_NOMBRE_DE_COSA.sub(" ", texto)):
            return PROHIBIDA
    return CUIDADO if _DELICADA.search(f"{nombre} | {etiqueta}") else ""


def numeros_de_factura(meta: dict[str, Any], columnas: list[dict[str, str]]) -> set[str]:
    """Los ``NUM_DOC`` que, por el resto de la tabla, son el número de la factura.

    Tiene que estar claro: la tabla es de facturas, trae al cliente por su código o numera sus
    renglones, y no trae nada personal ni otro número de factura. Ante la duda es el documento de
    una persona.
    """
    otras = {_palabras(c["columna"]): _palabras(c.get("etiqueta")) for c in columnas}
    propias = {nombre: otras.pop(nombre) for nombre in list(otras) if _NUM_DOC.fullmatch(nombre)}
    numeros = {_palabras(c["columna"]) for c in columnas if c.get("tipo") == "num"}
    nombre = _palabras(str(meta.get("tabla") or "").partition(".")[2])
    textos = [nombre, _palabras(meta.get("title")), _palabras(meta.get("description"))]
    if (
        not propias
        or not (any(map(_COD_CLIENTE.fullmatch, otras)) or any(map(_RENGLON.fullmatch, numeros)))
        or any(map(_OTRO_NUMERO.fullmatch, otras))
        or any(map(_ALGUIEN.search, [nombre, *propias.values()]))
        or any(map(_RESUMEN.search, [f"por {palabra}" for palabra in nombre.split()] + textos))
        or any(_es_personal(*columna) for columna in otras.items())
    ):
        return set()
    if any(map(_de_facturas, textos)) or {"fecha factura", "cantidad"} <= otras.keys():
        return {c["columna"].upper() for c in columnas if _palabras(c["columna"]) in propias}
    return set()


def _de_facturas(texto: str) -> bool:
    """«Facturas a clientes» habla de facturas; «Clientes con factura», de clientes."""
    factura, alguien = _FACTURA.search(texto), _ALGUIEN.search(texto)
    return bool(factura and (not alguien or factura.start() < alguien.start()))


def _es_personal(nombre: str, etiqueta: str) -> bool:
    if re.match(r"tipo? ?doc", nombre):  # «Tipo de documento: cédula o pasaporte»
        return bool(_ALGUIEN.search(etiqueta) or _IDENTIFICA.search(etiqueta))
    return bool(clasificar(nombre, etiqueta) and not _ATIENDE.search(nombre))


def dice_que_si(valor: object) -> bool:
    """Interpreta la columna «¿Sensible?» de un diccionario."""
    return plano(valor).strip() in _SI


def marcas(
    meta: dict[str, Any], columnas: Iterable[dict[str, str]], en_diccionario: Iterable[str] = ()
) -> dict[str, Marca]:
    """Marca de cada columna sensible. ``en_diccionario`` son las que un diccionario señala."""
    columnas = list(columnas)
    seccion = meta.get("sensibilidad")
    seccion = seccion if isinstance(seccion, dict) else {}
    salida: dict[str, Marca] = {}
    decididas = {str(c).upper() for c in como_lista(seccion.get("permitidas"))}
    for nivel, campo in ((PROHIBIDA, "prohibidas"), (CUIDADO, "cuidado")):
        for columna in como_lista(seccion.get(campo)):
            salida.setdefault(str(columna).upper(), Marca(nivel, "ficha"))
    decididas |= salida.keys()
    for columna in en_diccionario:
        if columna.upper() not in decididas:
            salida[columna.upper()] = Marca(PROHIBIDA, "diccionario")
    decididas |= numeros_de_factura(meta, columnas)
    for columna in columnas:
        nombre = columna["columna"].upper()
        if nombre in decididas or nombre in salida:
            continue
        nivel = clasificar(nombre, columna.get("etiqueta", ""))
        if nivel:
            salida[nombre] = Marca(nivel, "nombre")
    return salida
