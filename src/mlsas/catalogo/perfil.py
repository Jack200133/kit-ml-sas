"""Perfil de una tabla en un corte: filas, clave, cruces y qué trae cada columna.

Lee la tabla lo menos posible. Primero cuenta los últimos cortes en una sola pasada; después, si
la tabla vive en SAS, copia ese corte a WORK (en el servidor) y hace ahí todo lo demás. Si vive en
una base de datos no la copia: ``count`` y ``max`` los resuelve la propia base.

Las columnas prohibidas no se leen nunca. Lo que se guarda y se imprime son agregados.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .. import salida
from ..config import Proyecto
from ..errores import DatosNoListos, ErrorConfiguracion, ErrorDatos
from ..sas.sesion import Sesion, abrir
from . import automatico, carpetas, consultas, sensibles
from .agregados import UMBRAL, conteo, montos
from .almacen import Catalogo, Columna
from .corte import Rango, condicion, interpretar, nombre_sas
from .escaneo import entero, exigir_libreria, falta
from .ficha import GRANULARIDADES, TIPOS_DE_CORTE, Ficha, posibles_cortes
from .mediciones import (
    GRANDE,
    Fuente,
    medir_columnas,
    probar_clave,
    probar_cruces,
    tabla_del_corte,
)
from .nombres import es_familia, separar

CORTES = 13  # los que se cuentan: un año y el mismo mes del año anterior
A_MEDIAS = 0.90  # con menos filas que esto, frente al corte anterior, parece sin terminar
MAXIMO_COLUMNAS = 80
_DEL_PROYECTO = {"diaria": "dia", "semanal": "semana", "mensual": "mes"}
_ES_MES = re.compile(r"\d{4}-?(0[1-9]|1[0-2])")
_EN_SAS = ("", "BASE", "V9", "V8", "V7", "SPDE", "SPDS", "REMOTE", "SASHDAT")
_COPIA = "work._MLSAS_CORTE"


@dataclass
class _Plan:
    """Qué se va a medir, decidido antes de tocar SAS."""

    tabla: str
    corte: str = ""  # columna que dice la fecha
    tipo: str = "sin_corte"
    granularidad: str = "mes"
    inicio_semana: str = "lunes"
    clave: list[str] = field(default_factory=list)
    columnas: list[Columna] = field(default_factory=list)
    fuera: int = 0  # columnas que no caben en un perfil


@dataclass
class _Corte:
    """El corte que se mide y cuántas filas tienen los últimos."""

    tabla: str
    rango: Rango | None = None
    periodos: list[dict[str, str]] = field(default_factory=list)

    @property
    def etiqueta(self) -> str:
        return self.rango.etiqueta if self.rango else "completa"


def perfilar(
    p: Proyecto | None,
    tabla: str,
    corte: str = "",
    *,
    columnas: Sequence[str] = (),
    clave: Sequence[str] = (),
    columna_corte: str = "",
    tipo_corte: str = "",
    completa: bool = False,
    cruces: bool = False,
    sesion: Sesion | None = None,
    hoy: date | None = None,
    avisar: Callable[[str], None] = lambda _: None,
) -> dict[str, Any]:
    """Mide una tabla en un corte (sin ``corte``, el último completo) y guarda el resultado."""
    catalogo = Catalogo.abrir(p)
    nombre = catalogo.resolver(tabla)
    ficha = catalogo.ficha_de(nombre)
    hoy = hoy or date.today()
    plan = _Plan(nombre, inicio_semana=p.datos.inicio_semana if p else "lunes")
    _planear_corte(catalogo, plan, ficha, columna_corte, tipo_corte, completa)
    if plan.tipo != "nombre_tabla":
        plan.granularidad = _granularidad(plan.granularidad, p, corte)
    _planear_columnas(catalogo, plan, ficha, clave, columnas)
    pedido = interpretar(corte, plan.granularidad, plan.inicio_semana) if corte else None

    avisos: list[str] = []
    with contextlib.nullcontext(sesion) if sesion else abrir(p) as abierta:
        exigir_libreria(abierta, separar(nombre)[0])
        avisar("Contando filas por corte...")
        elegido = _elegir_corte(abierta, catalogo, plan, pedido, hoy, avisos)
        filtro = condicion(plan.corte, plan.tipo, elegido.rango) if elegido.rango else "1=1"
        fuente = _preparar(abierta, catalogo, plan, elegido.tabla, filtro, avisar)
        filas = fuente.medir(["count(*)"])[0]
        if not filas:
            raise (DatosNoListos if pedido else ErrorDatos)(
                f"{nombre} no tiene filas en el corte {elegido.etiqueta}.",
                f"El filtro fue: {filtro}. Revisa corte.columna y corte.tipo en la ficha: con el "
                "tipo equivocado SAS no da error, da cero filas.",
            )
        repite = bool(ficha and ficha.sin_clave and not plan.clave)
        pruebas = [] if repite else probar_clave(fuente, plan.clave, avisos)
        if cruces:
            avisar("Probando los cruces de la ficha...")
            pruebas += probar_cruces(catalogo, fuente, ficha, elegido.rango, avisos)
        avisar(f"Midiendo {len(plan.columnas)} columnas...")
        medidas = medir_columnas(fuente, plan.columnas, plan.clave, filas)
        if fuente.tabla == _COPIA:
            abierta.enviar(f"proc sql noprint; drop table {_COPIA}; quit;")

    _guardar(carpetas.de_escritura(p), nombre, elegido, medidas, pruebas, hoy)
    if plan.fuera:
        avisos.append(f"Quedaron {plan.fuera} columnas sin medir. Elígelas con --columnas A,B,C")
    return {
        "tabla": nombre,
        "corte": elegido.etiqueta,
        "filtro": filtro,
        "filas": conteo(filas),
        "periodos": elegido.periodos,
        "pruebas": pruebas,
        "columnas": medidas,
        "prohibidas": [
            c.nombre for c in catalogo.columnas(nombre) if c.sensible == sensibles.PROHIBIDA
        ],
        "avisos": avisos,
    }


# --- plan -----------------------------------------------------------------------------------


def _planear_corte(
    catalogo: Catalogo, plan: _Plan, ficha: Ficha | None, columna: str, tipo: str, completa: bool
) -> None:
    fisicas = {c["columna"]: c for c in catalogo.leer(plan.tabla, "columnas")}
    if not fisicas:
        raise ErrorConfiguracion(
            f"No sé qué columnas tiene {plan.tabla}.",
            f"Escanéala primero: mlsas catalogo escanear {separar(plan.tabla)[0]}",
        )
    if es_familia(plan.tabla):
        plan.tipo = "nombre_tabla"
        plan.granularidad = "mes" if plan.tabla.endswith("{AAAAMM}") else "dia"
        return
    columna, tipo = columna.strip().upper(), tipo.strip().lower()
    if ficha:
        if ficha.campo("corte.granularidad") in GRANULARIDADES:
            plan.granularidad = ficha.campo("corte.granularidad")
        if not columna:
            columna = str(ficha.campo("corte.columna")).upper()
            tipo = tipo or str(ficha.campo("corte.tipo"))
    if completa or tipo == "sin_corte":
        return
    if columna and not tipo:
        tipo = _tipo_de(fisicas.get(columna, {}))
    if columna and TIPOS_DE_CORTE.get(tipo):
        plan.corte, plan.tipo = columna, tipo
        return
    pistas = posibles_cortes(list(fisicas.values()))
    filas = entero(catalogo.auto(plan.tabla).get("filas"))
    if not columna and not pistas and filas is not None and filas < GRANDE:
        return  # ninguna columna parece un corte: es una tabla sin historia
    raise ErrorConfiguracion(
        f"No sé cuál columna dice la fecha de cada fila de {plan.tabla}.",
        (f"Podría ser: {pistas}. " if pistas else "")
        + "Dilo con --columna-corte COLUMNA --tipo-corte TIPO, o en la ficha. Si la tabla no "
        "guarda historia, usa --completa.",
    )


def _granularidad(de_la_tabla: str, p: Proyecto | None, corte: str) -> str:
    """La de la tabla, salvo que el proyecto use períodos más largos o se pida un mes.

    Medir un solo día de facturas no dice si la clave se repite ni qué viene vacío en el mes que
    va a usar el modelo.
    """
    largas = [de_la_tabla]
    if p and p.datos.frecuencia in _DEL_PROYECTO:
        largas.append(_DEL_PROYECTO[p.datos.frecuencia])
    if _ES_MES.fullmatch(corte.strip()):
        largas.append("mes")
    return max(largas, key=GRANULARIDADES.index)


def _tipo_de(columna: dict[str, str]) -> str:
    """Tipo de corte que se deduce solo; vacío si un número podría ser 202611 o 20261130."""
    if columna.get("tipo") == "char" and columna.get("largo") == "6":
        return "yyyymm_char"
    return {"fecha": "fecha_sas", "fechahora": "fecha_hora_sas"}.get(columna.get("tipo", ""), "")


def _planear_columnas(
    catalogo: Catalogo,
    plan: _Plan,
    ficha: Ficha | None,
    clave: Sequence[str],
    pedidas: Sequence[str],
) -> None:
    plan.clave = [c.strip().upper() for c in clave if c.strip()]
    if not plan.clave and ficha:
        plan.clave = ficha.clave
    pedidas = [c.strip().upper() for c in pedidas if c.strip()]
    todas = {c.nombre: c for c in catalogo.columnas(plan.tabla) if c.existe}
    for columna in [*plan.clave, *pedidas, *([plan.corte] if plan.corte else [])]:
        if columna not in todas:
            raise ErrorConfiguracion(
                f"{plan.tabla} no tiene la columna {columna}.",
                f"Míralas con: mlsas catalogo columnas {plan.tabla}",
            )
    for columna in pedidas:
        if todas[columna].sensible == sensibles.PROHIBIDA:
            raise ErrorConfiguracion(
                f"{columna} está prohibida: no se perfila.",
                "Si no identifica a nadie, una persona la pone en sensibilidad.permitidas.",
            )
    medibles = [
        c
        for c in todas.values()
        if c.sensible != sensibles.PROHIBIDA and (not pedidas or c.nombre in pedidas)
    ]
    plan.columnas = medibles[:MAXIMO_COLUMNAS]
    plan.fuera = len(medibles) - len(plan.columnas)


# --- corte ----------------------------------------------------------------------------------


def _elegir_corte(
    sesion: Sesion,
    catalogo: Catalogo,
    plan: _Plan,
    pedido: Rango | None,
    hoy: date,
    avisos: list[str],
) -> _Corte:
    if plan.tipo == "sin_corte":
        return _Corte(plan.tabla)
    if plan.tipo == "nombre_tabla":
        cuentas = _de_la_familia(catalogo, plan, pedido)
    else:
        hasta = pedido or _ultimo(sesion, plan, hoy)
        rangos = [hasta.mover(-i) for i in range(CORTES - 1, -1, -1)]
        select = consultas.filas_por_corte(plan.tabla, plan.corte, plan.tipo, rangos)
        medidas = Fuente(sesion, plan.tabla, "1=1").fila(select)
        cuentas = list(zip(rangos, medidas, strict=True))
        while len(cuentas) > 1 and not cuentas[0][1]:  # anteriores a la historia de la tabla
            cuentas.pop(0)
    rango = _completo(cuentas, bool(pedido), avisos)
    if plan.tipo == "nombre_tabla":  # las filas de cada mes ya las guardó el escaneo
        return _Corte(tabla_del_corte(plan.tabla, rango), rango)
    periodos = [
        {"periodo": r.etiqueta, "filas": f"<{UMBRAL}" if 0 < n < UMBRAL else str(n)}
        for r, n in cuentas
    ]
    return _Corte(plan.tabla, rango, periodos)


def _de_la_familia(
    catalogo: Catalogo, plan: _Plan, pedido: Rango | None
) -> list[tuple[Rango, int | None]]:
    guardados = [
        (interpretar(x["periodo"], plan.granularidad), entero(x["filas"]))
        for x in catalogo.leer(plan.tabla, "periodos")
    ]
    if pedido:
        guardados = [par for par in guardados if par[0].desde <= pedido.desde]
    if not guardados or (pedido and guardados[-1][0].desde != pedido.desde):
        cual = f"el corte {pedido.etiqueta}" if pedido else "ningún corte"
        raise DatosNoListos(
            f"{plan.tabla} no tiene {cual}.",
            f"Hay: {catalogo.auto(plan.tabla).get('miembros') or 'ninguno; escanéala de nuevo'}.",
        )
    return guardados


def _completo(cuentas: list[tuple[Rango, int | None]], pedido: bool, avisos: list[str]) -> Rango:
    """El último corte, o el anterior si el último parece a medio cargar."""
    ultimo, filas = cuentas[-1]
    anterior, antes = cuentas[-2] if len(cuentas) > 1 else (ultimo, None)
    if filas is None or not antes or filas / antes >= A_MEDIAS:
        return ultimo
    aviso = f"{ultimo.etiqueta} trae {filas / antes:.0%} de las filas del corte anterior"
    if pedido:
        avisos.append(f"{aviso}: puede estar a medio cargar.")
        return ultimo
    avisos.append(
        f"{aviso}: parece a medio cargar. Se midió {anterior.etiqueta}; para medir el nuevo usa "
        f"--corte {ultimo.etiqueta}"
    )
    return anterior


def _ultimo(sesion: Sesion, plan: _Plan, hoy: date) -> Rango:
    pronto = (hoy + timedelta(days=31)).isoformat()
    tope = interpretar(pronto, plan.granularidad, plan.inicio_semana)
    df = sesion.consultar(
        consultas.ultimo_corte(plan.tabla, plan.corte, plan.tipo, tope), "el último corte"
    )
    valor = df.iloc[0, 0] if len(df) else None
    ultimo = None if falta(valor) else consultas.a_fecha(valor, plan.tipo)
    if ultimo is None:
        raise ErrorDatos(
            f"{plan.tabla} no tiene cortes anteriores a {tope.hasta}.",
            f"Revisa que {plan.corte} sea de tipo {plan.tipo}: con el tipo equivocado SAS no da "
            "error, da cero filas.",
        )
    return interpretar(ultimo.isoformat(), plan.granularidad, plan.inicio_semana)


def _preparar(
    sesion: Sesion,
    catalogo: Catalogo,
    plan: _Plan,
    tabla: str,
    filtro: str,
    avisar: Callable[[str], None],
) -> Fuente:
    """Copia el corte a WORK si eso ahorra leer la tabla completa en cada consulta."""
    motor = catalogo.auto(plan.tabla).get("motor", "").upper()
    if sesion.metodo == "simulado" or motor not in _EN_SAS or filtro == "1=1":
        return Fuente(sesion, tabla, filtro)
    avisar("Copiando el corte a WORK, en el servidor...")
    columnas = dict.fromkeys([*plan.clave, *(c.nombre for c in plan.columnas)])
    sesion.ejecutar(
        f"options errors=0;\nproc sql noprint;\n  create table {_COPIA} as\n"
        f"    select {', '.join(map(nombre_sas, columnas))}\n"
        f"    from {tabla}\n    where {filtro};\nquit;",
        "la copia del corte a WORK",
    )
    return Fuente(sesion, _COPIA, "1=1")


# --- resultado ------------------------------------------------------------------------------


def _guardar(
    carpeta: Path,
    tabla: str,
    corte: _Corte,
    medidas: list[dict[str, str]],
    pruebas: list[dict[str, str]],
    hoy: date,
) -> None:
    """Agrega lo medido a ``auto/``. Lo que esta vez no se midió se conserva."""
    nuevas = {
        ("perfil", "columna"): [{**m, "corte": corte.etiqueta} for m in medidas],
        ("pruebas", "prueba"): [
            {**x, "corte": corte.etiqueta, "fecha": hoy.isoformat()} for x in pruebas
        ],
        ("periodos", "periodo"): corte.periodos,
    }
    for (clase, campo), filas in nuevas.items():
        if not filas:
            continue
        todas = {f[campo]: f for f in automatico.leer(carpeta, tabla, clase)}
        todas.update({f[campo]: f for f in filas})
        ordenadas = sorted(todas) if clase == "periodos" else list(todas)
        automatico.guardar(carpeta, tabla, clase, [todas[k] for k in ordenadas])


def como_texto(d: dict[str, Any]) -> str:
    bloques = [f"{d['tabla']} · corte {d['corte']} · {d['filas']} filas\nFiltro: {d['filtro']}"]
    if d["periodos"]:
        bloques.append("Filas por corte: " + automatico.filas_por_corte(d["periodos"]))
    if d["pruebas"]:
        bloques.append(
            "\n".join(f"{x['prueba']} ({x['detalle']}): {x['resultado']}" for x in d["pruebas"])
        )
    filas = [
        (m["columna"], m["vacios"], m["distintos"] or "-", m["valores"] or montos(m) or "-")
        for m in d["columnas"]
    ]
    bloques.append(salida.tabla(["Columna", "Vacías", "Distintos", "Valores o montos"], filas))
    if d["prohibidas"]:
        bloques.append(f"No se leyeron, por prohibidas: {', '.join(d['prohibidas'])}")
    if d["avisos"]:
        bloques.append("OJO\n" + "\n".join(f"  - {aviso}" for aviso in d["avisos"]))
    return "\n\n".join(bloques)
