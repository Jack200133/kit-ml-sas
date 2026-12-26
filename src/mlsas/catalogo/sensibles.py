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
    if _NOMBRE_DE_COSA.search(etiqueta):
        nombre = re.sub(r"\bnom(?:b(?:re)?)?s?\b", " ", nombre)
    for texto in (nombre, etiqueta):
        if not _HABLA_DE.search(texto) and _IDENTIFICA.search(_NOMBRE_DE_COSA.sub(" ", texto)):
            return PROHIBIDA
    return CUIDADO if _DELICADA.search(f"{nombre} | {etiqueta}") else ""


def dice_que_si(valor: object) -> bool:
    """Interpreta la columna «¿Sensible?» de un diccionario."""
    return plano(valor).strip() in _SI


def marcas(
    meta: dict[str, Any], columnas: Iterable[dict[str, str]], en_diccionario: Iterable[str] = ()
) -> dict[str, Marca]:
    """Marca de cada columna sensible. ``en_diccionario`` son las que un diccionario señala."""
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
    for columna in columnas:
        nombre = columna["columna"].upper()
        if nombre in decididas or nombre in salida:
            continue
        nivel = clasificar(nombre, columna.get("etiqueta", ""))
        if nivel:
            salida[nombre] = Marca(nivel, "nombre")
    return salida
