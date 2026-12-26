"""Errores frecuentes que se ven leyendo un programa SAS, antes de esperar una hora a que corra.

Son reglas sencillas sobre el texto, no un analizador de SAS, así que a veces se equivocan. Las
de gravedad ``error`` impiden extraer; las demás sólo avisan. Para aceptar una a propósito,
escribe en el programa el nombre de la regla y el motivo::

    /* mlsas-permitir: having_max los empates son legítimos en esta tabla */
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..salida import Hallazgo
from . import guardia

# Variables macro que define el corredor antes de cada paso (ver mlsas.extraccion.macros).
MACROS_DEL_KIT = ("LIB", "CORTE", "CORTE_INI", "CORTE_FIN", "DESDE", "HASTA", "DESDE_DT",
                  "HASTA_DT", "DESDE_AAAAMM", "HASTA_AAAAMM")  # fmt: skip
_CON_COMILLAS = ("CORTE_INI", "CORTE_FIN", "DESDE_DT", "HASTA_DT", "DESDE", "HASTA")

_PERMISO = re.compile(r"/\*\s*mlsas-permitir\s*:\s*([A-Za-z_]\w*)(.*?)\*/", re.S | re.I)
_RESUMEN = (
    r"\b(?:sum|avg|mean|min|max|count|freq|n|nmiss|std|stddev|stderr|var|range|css|uss|cv|median"
    r"|skewness|kurtosis)\s*\("
)

Buscador = Callable[[str], Iterable[int]]


@dataclass(frozen=True)
class Regla:
    """Qué se busca, por qué importa y cómo se corrige."""

    nombre: str
    gravedad: str
    buscar: Buscador
    porque: str
    que_hacer: str


def _patron(texto: str) -> Buscador:
    """Posiciones donde aparece una expresión regular en el programa sin comentarios."""
    compilado = re.compile(texto, re.I | re.S)
    return lambda codigo: [m.start(m.lastindex or 0) for m in compilado.finditer(codigo)]


def _por_sentencia(codigo: str) -> Iterable[tuple[int, str]]:
    """Cada sentencia con su posición en el texto."""
    inicio = 0
    for parte in codigo.split(";"):
        yield inicio + len(parte) - len(parte.lstrip()), parte.strip()
        inicio += len(parte) + 1


# --- búsquedas que no caben en una expresión regular ----------------------------------------


def _comentario_abierto(codigo: str) -> Iterable[int]:
    """Recibe el código original: en el limpio ya no quedan comentarios."""
    marca = "\0"
    if guardia.quitar_comentarios(codigo + marca).endswith(marca):
        return []
    return [i for i in [codigo.rfind("/*")] if i >= 0]


def _macro_entre_comillas(codigo: str) -> Iterable[int]:
    # Se recorren los textos en orden: en intnx('week.2', &HASTA, 1, 'b') la macro va entre dos
    # textos, no dentro de uno.
    for m in re.finditer(r"'[^']*'|\"[^\"]*\"", codigo):
        nombres = _UNIDAS if m[0][0] == "'" else "|".join(_CON_COMILLAS)
        # %BQUOTE('&X') sí reemplaza: es la forma de mandar un texto a otra base de datos.
        if re.search(rf"&(?:{nombres})\b", m[0], re.I) and not (
            m[0][0] == "'" and codigo[: m.start()].lower().endswith("quote(")
        ):
            yield m.start()


def _fecha_a_mano(codigo: str) -> Iterable[int]:
    patron = re.compile(
        r"'\s*\d{1,2}[A-Za-z]{3}\d{2,4}(?::[\d:.]+)?\s*'\s*dt?\b"
        r"|(?<![\w.&-])(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:[0-3]\d)?(?![\w.])"
    )
    for inicio, texto in _por_sentencia(codigo):
        if not re.match(r"%let\b", texto, re.I):  # ahí está a la vista y en un solo lugar
            yield from (inicio + m.start() for m in patron.finditer(texto))


def _agrupa_sin_resumir(codigo: str) -> Iterable[int]:
    for inicio, texto in _por_sentencia(codigo):
        agrupa = re.search(r"\bgroup\s+by\b", texto, re.I)
        if agrupa and not re.search(_RESUMEN, texto, re.I):
            yield inicio + agrupa.start()


def _cuenta_su_llave(codigo: str) -> Iterable[int]:
    for inicio, texto in _por_sentencia(codigo):
        grupo = re.search(r"\bgroup\s+by\b(.*?)(?:\bhaving\b|\border\s+by\b|$)", texto, re.I | re.S)
        if not grupo:
            continue
        for m in re.finditer(r"\bcount\s*\(\s*distinct\s+(?:\w+\.)?(\w+)\s*\)", texto, re.I):
            if re.search(rf"(?:^|[\s,.]){m[1]}\s*(?:,|$)", grupo[1].strip(), re.I):
                yield inicio + m.start()


def _izquierda_anulada(codigo: str) -> Iterable[int]:
    uso = r"\s*(?:=|<|>|\^=|~=|\b(?:eq|ne|gt|ge|lt|le|in|like|between|contains|is\s+not)\b)"
    for inicio, texto in _por_sentencia(codigo):
        filtro = re.search(r"\bwhere\b(?!.*\bwhere\b)(.*)$", texto, re.I | re.S)
        if not filtro:
            continue
        for m in re.finditer(
            r"\bleft\s+(?:outer\s+)?join\s+[\w.&]+\s+(?:as\s+)?(\w+)\s+on\b", texto, re.I
        ):
            uno = re.search(rf"\b{m[1]}\.\w+{uso}(?!\s*\.(?!\w))", filtro[1], re.I)
            if uno and m.start() < filtro.start():
                yield inicio + filtro.start(1) + uno.start()


def _maximo_por_error(codigo: str) -> Iterable[int]:
    en_data = False
    for inicio, texto in _por_sentencia(codigo):
        palabra = (re.match(r"\w+", texto) or [""])[0].upper()
        if palabra in ("DATA", "PROC", "RUN", "QUIT"):
            en_data = palabra == "DATA"
        elif en_data and "<>" in texto:
            yield inicio + texto.index("<>")


_UNIDAS = "|".join(MACROS_DEL_KIT)

REGLAS: tuple[Regla, ...] = (
    Regla(
        "fecha_sistema",
        "error",
        _patron(r"\b(?:today|date|datetime|time)\s*\(\s*\)|&sys(?:date|time)"),
        "la fecha de hoy cambia el resultado cada vez: el corte no se podría repetir",
        "Usa las macros del kit: &CORTE_FIN, &HASTA, &HASTA_DT...",
    ),
    Regla(
        "macro_del_kit",
        "error",
        lambda c: _patron(rf"%let\s+(?:{_UNIDAS})\s*=")(c) if "&LIB" in c.upper() else (),
        "el programa redefine una macro que pone el kit: la base sería de otro corte",
        "Borra ese %LET. Si era para probar en Enterprise Guide, déjalo fuera del paso.",
    ),
    Regla(
        "macro_entre_comillas",
        "error",
        _macro_entre_comillas,
        "SAS no reemplaza &X entre comillas simples, y las macros de fecha ya traen las suyas",
        'Escribe la fecha sola (FECHA <= &HASTA) y el corte de texto con dobles ("&CORTE").',
    ),
    Regla(
        "limite_de_prueba",
        "error",
        _patron(r"\b(?:in|out)?obs\s*=\s*\d+"),
        "quedó un límite de filas: la tabla sale incompleta y SAS no lo marca como error",
        "Quita OBS=, INOBS= u OUTOBS= antes de extraer.",
    ),
    Regla(
        "clave_escrita",
        "error",
        _patron(
            r"\b(?:password|passwd|pwd|pw|pass|\w*contrase\w*)\s*="
            r"\s*[\"']?(?!&|<oculto>)[^\s;\"')&]{3,}"
            r"|\{(?:sas|ecd)\w*\}[0-9a-f]{8,}"
        ),
        "hay una contraseña escrita en el programa",
        "Quítala y cámbiala, porque ya quedó expuesta. Las librerías con clave se asignan al "
        "abrir la sesión, no en el programa.",
    ),
    Regla(
        "coma_antes_from",
        "error",
        _patron(r",\s*from\b"),
        "sobra una coma antes de FROM: el programa no compila",
        "Borra la coma de la última columna.",
    ),
    Regla(
        "like_comillas_dobles",
        "error",
        _patron(r"\blike\s+\"[^\"]*%[A-Za-z]"),
        "entre comillas dobles SAS cree que %TEXTO es una macro",
        "Usa comillas simples: like '%TEXTO%'.",
    ),
    Regla(
        "agrupa_sin_resumir",
        "error",
        _agrupa_sin_resumir,
        "GROUP BY sin SUM, COUNT, MAX... no agrupa: SAS lo convierte en ORDER BY",
        "Agrega la función que falta, o usa SELECT DISTINCT si querías quitar repetidos.",
    ),
    Regla(
        "comentario_abierto",
        "error",
        _comentario_abierto,
        "un comentario /* no se cierra: lo que sigue no se ejecuta",
        "Ciérralo con */.",
    ),
    Regla(
        "mensaje_con_datos",
        "error",
        _patron(r"\bput(?:log)?\s+[\"'](?:error|warning|note)\b[^\"']*[\"']\s*[^\s;]"),
        "escribe valores de una fila como mensaje de SAS, y los mensajes se muestran en pantalla",
        "Cuenta los casos y escribe sólo el número al final, con %PUT.",
    ),
    Regla(
        "fecha_a_mano",
        "aviso",
        _fecha_a_mano,
        "hay una fecha o un período escrito a mano: alguien tendrá que acordarse de cambiarlo",
        "Usa &CORTE, &DESDE o &HASTA; si es una fecha fija del negocio, ponla en sas.parametros.",
    ),
    Regla(
        "ruta_fija",
        "aviso",
        _patron(r"[\"'](?:[A-Z]:[\\/]|\\\\\w|/(?:home|users|mnt)/)"),
        "hay una ruta fija: sólo existe en un equipo, y el servidor SAS no ve tu disco",
        "Lee la fuente desde una librería que esté asignada en la sesión.",
    ),
    Regla(
        "llave_por_prefijo",
        "aviso",
        _patron(r"(?:=\s*:|\beqt\b)\s*\w+\.\w|\bon\b[^;]*?(\bsubstrn?\s*\(\s*\w+\.\w+\s*,)"),
        "compara sólo el comienzo de la llave: 'A1' también calza con 'A10'",
        "Compara la llave completa. Si los largos no coinciden, dale antes la misma forma.",
    ),
    Regla(
        "having_max",
        "aviso",
        _patron(
            r"\bhaving\b[^;]*?(?:\w+\.)?(\w+)\s*(?:=|eq)\s*(?:max|min)\s*\(\s*(?:\w+\.)?\1\s*\)"
        ),
        "si hay empates quedan varias filas por llave",
        "Declara 'llave:' en el encabezado para comprobarlo, o desempata con otra columna.",
    ),
    Regla(
        "todo_de_dos_tablas",
        "aviso",
        _patron(r"\bselect\b[^;]*?\w+\.\*\s*,\s*\w+\.\*"),
        "T1.*, T2.* repite columnas y SAS se queda con la primera sin fallar",
        "Escribe las columnas que necesitas.",
    ),
    Regla(
        "distinct_todo",
        "aviso",
        _patron(r"\bselect\s+distinct\s+(?:\w+\.)?\*"),
        "DISTINCT * borra movimientos iguales que sí ocurrieron y esconde un JOIN que multiplica",
        "Busca por qué se repiten las filas y corrige el JOIN.",
    ),
    Regla(
        "misma_tabla",
        "aviso",
        _patron(r"\bdata\s+([\w.&]+)\s*(?:\([^)]*\))?\s*;\s*set\s+\1\b"),
        "lee y escribe la misma tabla: correrlo dos veces da otro resultado",
        "Escribe en una tabla nueva.",
    ),
    Regla(
        "izquierda_anulada",
        "aviso",
        _izquierda_anulada,
        "el WHERE filtra la tabla del LEFT JOIN: se pierden las filas sin pareja",
        "Pasa esa condición al ON.",
    ),
    Regla(
        "cuenta_su_llave",
        "aviso",
        _cuenta_su_llave,
        "COUNT(DISTINCT X) agrupando por X siempre da 1",
        "¿Querías el número de movimientos? Es COUNT(*).",
    ),
    Regla(
        "tope_con_hora",
        "aviso",
        _patron(r"(?:<=|\ble\b|\band\b)\s*(?:'\s*\w+:0?0:00(?::00)?\s*'\s*dt\b|&HASTA_DT\b)"),
        "con fecha y hora, un tope que incluye las 00:00 pierde o repite un día",
        "Escribe: FECHA_HORA >= &DESDE_DT and FECHA_HORA < &HASTA_DT.",
    ),
    Regla(
        "edad_con_intck",
        "aviso",
        _patron(r"\bintck\s*\(\s*['\"]year['\"](?![^()]*,\s*['\"]c)"),
        "INTCK('YEAR') cuenta cambios de año: del 31 de diciembre al 1 de enero da 1",
        "Para años cumplidos: int(yrdif(NACIMIENTO, FECHA, 'AGE')).",
    ),
    Regla(
        "maximo_por_error",
        "aviso",
        _maximo_por_error,
        "en un paso DATA, <> no es «diferente»: devuelve el mayor de los dos",
        "Usa NE.",
    ),
    Regla(
        "let_sin_sysfunc",
        "aviso",
        _patron(
            r"%let\s+\w+\s*=(?![^;]*%sysfunc)[^;]*?\b(?:intnx|intck|mdy|put|input|year|month)\s*\("
        ),
        "%LET guarda el texto de la función, no su resultado",
        "Escribe %let X = %sysfunc(función(...)); los textos van ahí sin comillas.",
    ),
    Regla(
        "orden_inseguro",
        "aviso",
        _patron(r"\bmonotonic\s*\("),
        "MONOTONIC() no está documentada: el número de fila puede cambiar entre corridas",
        "Numera en un paso DATA con _N_, después de ordenar.",
    ),
)
_NOMBRES = [r.nombre for r in REGLAS]


# --- macros que nadie define ----------------------------------------------------------------

_DEFINEN = re.compile(
    r"%(?:let|global|local|input|symexist)\b\s*\(?([^;=)]+)"
    r"|%do\s+(\w+)\s*="
    r"|%macro\s+\w+\s*\(((?:[^()]|\([^()]*\))*)\)"  # un valor puede ser %str(,)
    r"|\bsymputx?n?\s*\(\s*['\"](\w+)"
    r"|:\s*([A-Za-z_]\w*)",  # into :UNA, :OTRA
    re.I,
)
# Nombres que se arman con un número: into :MES1-:MES12, %let MES&I=, symputx(cats('MES', _n_), x)
_EN_SERIE = re.compile(
    r":\s*([A-Za-z_]\w*?)\d+\s*-"
    r"|%(?:let|global|local)\s+([A-Za-z_]\w*?)&"
    r"|\bsymputx?n?\s*\(\s*(?:\w+\s*\(\s*)+['\"](\w+)['\"]"
    r"|\bsymputx?n?\s*\(\s*['\"](\w+)['\"]\s*\|\|",
    re.I,
)
# Las crea SAS (&SYSDATE, &SQLOBS) o Enterprise Guide (&_CLIENTPROJECTPATH).
_DE_SAS = ("SYS", "SQL", "_")


def macros_que_define(codigo: str) -> set[str]:
    """Nombres de variables macro que el programa crea por su cuenta."""
    limpio = guardia.quitar_comentarios(codigo)
    trozos = (g for m in _DEFINEN.finditer(limpio) for g in m.groups() if g)
    return {x.upper() for trozo in trozos for x in re.findall(r"[A-Za-z_]\w*", trozo)}


def sin_definir(codigo: str, conocidas: Iterable[str]) -> list[Hallazgo]:
    """Avisa de cada ``&NOMBRE`` que no definen el kit, proyecto.yaml ni los programas.

    SAS sólo lo nota al correr, con un error de sintaxis que no menciona el nombre que falta.
    """
    conocidas = {x.upper() for x in conocidas} | macros_que_define(codigo)
    limpio = guardia.quitar_comentarios(codigo)
    en_serie = {g.upper() for m in _EN_SERIE.finditer(limpio) for g in m.groups() if g}
    donde: dict[str, list[int]] = {}
    # Entre comillas simples no se reemplazan, y en &&A&I el nombre se arma al correr.
    for m in re.finditer(r"'[^']*'|(?<!&)&([A-Za-z_]\w*)", limpio):
        nombre = (m[1] or "").upper()
        en_texto = len(nombre) == 1 and limpio[m.start() - 1 : m.start()].isalpha()  # "R&D"
        if nombre in conocidas or nombre.startswith(_DE_SAS) or not nombre or en_texto:
            continue
        if nombre.rstrip("0123456789") in en_serie:
            continue
        donde.setdefault(nombre, []).append(m.start())
    hallazgos = []
    for nombre, posiciones in donde.items():
        parecidas = difflib.get_close_matches(nombre, sorted(conocidas), n=1, cutoff=0.75)
        que_hacer = (
            f"¿Quisiste escribir &{parecidas[0]}?"
            if parecidas
            else f"Ponla en proyecto.yaml, en sas.parametros ({nombre}: valor). Si la define el "
            "servidor o una petición de Enterprise Guide, aquí tampoco llega."
        )
        mensaje = f"&{nombre} no está definida en proyecto.yaml ni en los programas"
        hallazgos.append(Hallazgo("aviso", _lineas(limpio, posiciones), mensaje, que_hacer))
    return hallazgos


def _lineas(codigo: str, posiciones: Iterable[int]) -> str:
    numeros = sorted({codigo.count("\n", 0, i) + 1 for i in posiciones})
    if len(numeros) == 1:
        return f"línea {numeros[0]}"
    mostrados = ", ".join(str(n) for n in numeros[:5])
    return f"líneas {mostrados}" + (f" y {len(numeros) - 5} más" if len(numeros) > 5 else "")


def revisar(codigo: str) -> list[Hallazgo]:
    """Un hallazgo por regla, con las líneas donde aparece."""
    limpio = guardia.quitar_comentarios(codigo)
    hallazgos: list[Hallazgo] = []
    permitidas = set()
    for m in _PERMISO.finditer(codigo):
        nombre, donde = m[1].lower(), _lineas(codigo, [m.start()])
        if nombre not in _NOMBRES:
            parecido = difflib.get_close_matches(nombre, _NOMBRES, n=1)
            sugerencia = f"¿Quisiste escribir '{parecido[0]}'?" if parecido else "Bórralo."
            hallazgos.append(Hallazgo("aviso", donde, f"no existe la regla '{nombre}'", sugerencia))
        elif not re.search(r"\w", m[2]):
            hallazgos.append(
                Hallazgo("aviso", donde, f"falta el motivo para permitir '{nombre}'",
                         "Escríbelo después del nombre: quien lea el programa lo necesita.")
            )  # fmt: skip
        else:
            permitidas.add(nombre)
    for regla in REGLAS:
        if regla.nombre in permitidas:
            continue
        texto = codigo if regla.buscar is _comentario_abierto else limpio
        posiciones = list(regla.buscar(texto))
        if posiciones:
            mensaje = f"{regla.nombre}: {regla.porque}"
            donde = _lineas(texto, posiciones)
            hallazgos.append(Hallazgo(regla.gravedad, donde, mensaje, regla.que_hacer))
    return hallazgos
