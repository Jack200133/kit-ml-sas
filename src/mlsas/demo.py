"""Proyectos de práctica con datos inventados: funcionan sin SAS y sin ningún permiso.

``mlsas demo demanda CARPETA`` crea un pronóstico de ventas y ``mlsas demo cancelacion CARPETA``
una clasificación de clientes. Los programas SAS del demo son correctos también en SAS real.

Cada fila depende sólo de una semilla fija y de su propia fecha. Crear el demo otro día, o pedir
``--solo-datos``, agrega períodos nuevos sin cambiar los anteriores, como haría una fuente de
verdad: así se puede practicar el monitoreo, que necesita ver qué pasó después de predecir.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import config, recursos
from .errores import ErrorConfiguracion
from .periodos import Periodo

CASOS = ("demanda", "cancelacion")
SEMILLA = 2024
_ORIGEN = date(2018, 1, 1)  # lunes: desde aquí se cuentan las semanas y los meses inventados
_MINIMO = date(2022, 1, 1)
_ENTORNO = """\
# Este proyecto usa datos inventados y no se conecta a SAS.
# Para usar tu servidor, copia .env.example sobre este archivo y llénalo.
SAS_METODO=simulado
"""


@dataclass
class Fuente:
    """Una tabla inventada, con lo que SAS sabría de ella."""

    nombre: str
    df: pd.DataFrame
    etiqueta: str
    etiquetas: dict[str, str] = field(default_factory=dict)
    formatos: dict[str, str] = field(default_factory=dict)


# --- crear el proyecto ----------------------------------------------------------------------


def crear(
    caso: str,
    destino: Path | str,
    hasta: date | None = None,
    solo_datos: bool = False,
    anotar: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Crea el proyecto en ``destino`` con datos hasta el último período cerrado antes de ``hasta``.

    ``solo_datos`` pone al día las tablas de un demo que ya existe, sin tocar sus archivos.
    """
    if caso not in CASOS:
        raise ErrorConfiguracion(f"No existe el demo '{caso}'.", f"Elige: {' o '.join(CASOS)}.")
    destino = Path(destino).expanduser().resolve()
    archivos: list[str] = []
    if solo_datos:
        _exigir_demo(destino)
    elif destino.exists() and (not destino.is_dir() or any(destino.iterdir())):
        raise ErrorConfiguracion(
            f"{destino} ya existe y no está vacía.",
            "Elige otra carpeta. Si ya tiene este demo, ponlo al día con --solo-datos.",
        )
    ultimo, fuentes = inventar(caso, hasta or date.today())
    if not solo_datos:
        archivos = _copiar(caso, destino)
        anotar(f"Proyecto copiado en {destino}: {len(archivos)} archivos.")
    p = config.cargar(destino)
    filas = _guardar(p, fuentes)
    anotar(f"Tablas inventadas: {', '.join(f'{n} ({f:,} filas)' for n, f in filas.items())}.")
    avisos = []
    metodo = os.environ.get("SAS_METODO", "").strip().lower()
    if metodo != "simulado":
        avisos.append(
            f"Tu equipo tiene definida SAS_METODO={metodo}, que manda sobre el .env del demo. "
            "Quítala en esta terminal o el demo intentará conectarse a SAS."
        )
    return {
        "caso": caso,
        "carpeta": destino,
        "datos_hasta": str(ultimo),
        "tablas": filas,
        "archivos": archivos,
        "avisos": avisos,
    }


def _exigir_demo(destino: Path) -> None:
    metodo = config.leer_env(destino / ".env").get("SAS_METODO", "")
    if not (destino / config.ARCHIVO).is_file() or metodo.strip().lower() != "simulado":
        raise ErrorConfiguracion(
            f"{destino} no es un proyecto con datos inventados.",
            "Crea uno con: mlsas demo demanda prueba",
        )


def _copiar(caso: str, destino: Path) -> list[str]:
    origen = recursos.carpeta(f"plantillas/demo/{caso}")
    destino.mkdir(parents=True, exist_ok=True)
    _copiar_base(caso, destino)
    for archivo in sorted(origen.rglob("*")):
        relativo = archivo.relative_to(origen)
        if archivo.is_file() and "__pycache__" not in relativo.parts:
            nuevo = destino / relativo
            nuevo.parent.mkdir(parents=True, exist_ok=True)
            nuevo.write_bytes(archivo.read_bytes())  # sin heredar permisos de sólo lectura
    (destino / ".env").write_text(_ENTORNO, encoding="utf-8", newline="\n")
    return sorted(x.relative_to(destino).as_posix() for x in destino.rglob("*") if x.is_file())


def _copiar_base(caso: str, destino: Path) -> None:
    """Lo que tiene todo proyecto (AGENTS.md, .gitignore...). El demo va encima."""
    try:
        from . import proyecto_nuevo
    except ImportError:
        return
    proyecto_nuevo.copiar_base(
        destino,
        {
            "nombre": f"demo-{caso}",
            "tipo": "pronostico" if caso == "demanda" else "clasificacion",
        },
    )


def _guardar(p: config.Proyecto, fuentes: list[Fuente]) -> dict[str, int]:
    from .sas.simulador import SesionSimulada

    with SesionSimulada.desde_entorno(p) as sesion:
        for fuente in fuentes:
            libreria, tabla = fuente.nombre.split(".")
            sesion.subir(
                fuente.df,
                libreria,
                tabla,
                etiqueta=fuente.etiqueta,
                etiquetas=fuente.etiquetas,
                formatos=fuente.formatos,
            )
    return {fuente.nombre: len(fuente.df) for fuente in fuentes}


def inventar(caso: str, hasta: date) -> tuple[Periodo, list[Fuente]]:
    """Las tablas fuente de un caso y el último período que traen completo."""
    if hasta < _MINIMO:
        raise ErrorConfiguracion(f"Los datos inventados empiezan en {_MINIMO}; usa otra fecha.")
    if caso == "demanda":
        ultimo = Periodo.ultimo_cerrado(hasta, "semanal")
        return ultimo, _demanda(ultimo)
    ultimo = Periodo.ultimo_cerrado(hasta, "mensual")
    return ultimo, _cancelacion(ultimo)


def _azar(*partes: int) -> np.random.Generator:
    """Un generador propio para cada cosa: así lo de una semana no depende de las demás."""
    return np.random.default_rng([SEMILLA, *partes])


# --- demanda: ventas de un distribuidor -----------------------------------------------------

SEMANAS = 170  # más que sas.historia, para poder practicar con cortes anteriores
_PLANEADAS = 8
_BODEGAS = {"B01": 1.0, "B02": 0.7, "B03": 0.5, "B04": 0.35}
_DESPACHO = {  # qué parte de la semana sale cada día, de lunes a sábado
    "B01": (0.2, 0.0, 0.25, 0.0, 0.35, 0.2),
    "B02": (0.3, 0.0, 0.3, 0.0, 0.4, 0.0),
    "B03": (0.0, 0.35, 0.0, 0.3, 0.0, 0.35),
    "B04": (0.0, 0.5, 0.0, 0.0, 0.5, 0.0),
}
_CATEGORIAS = ("Bebidas", "Galletas", "Limpieza", "Granos")
_PRODUCTOS = (
    ("Agua 600 ml", 0, 6.0), ("Jugo de naranja 1 L", 0, 18.5), ("Té frío 500 ml", 0, 9.0),
    ("Bebida de avena 1 L", 0, 21.0), ("Galleta de avena", 1, 9.5), ("Galleta salada", 1, 7.0),
    ("Galleta de chocolate", 1, 11.0), ("Barquillo de vainilla", 1, 8.0),
    ("Detergente 1 kg", 2, 32.0), ("Jabón de lavar", 2, 12.0), ("Cloro 1 L", 2, 10.5),
    ("Limpiador multiusos", 2, 24.0), ("Arroz 1 kg", 3, 14.0), ("Frijol 1 kg", 3, 19.0),
    ("Lenteja 500 g", 3, 13.0), ("Maíz para palomitas", 3, 10.0),
)  # fmt: skip
_NUEVOS = (
    ("Galleta de limón", 1, 10.5), ("Agua con gas 600 ml", 0, 8.0), ("Suavizante 1 L", 2, 27.0),
    ("Avena 500 g", 3, 12.0), ("Jugo de manzana 1 L", 0, 18.0), ("Galleta de coco", 1, 10.0),
    ("Garbanzo 500 g", 3, 15.0), ("Jabón líquido 1 L", 2, 29.0),
)  # fmt: skip
_CADA = 52  # cada año sale un producto nuevo


def _lunes(semana: int) -> date:
    return _ORIGEN + timedelta(weeks=int(semana))


def _estreno(producto: int) -> int:
    """Semana en que se empezó a vender; negativa si ya existía al empezar la historia."""
    nuevo = producto - len(_PRODUCTOS)
    return -100 if nuevo < 0 else nuevo * _CADA + 20


def _hay(semana: int) -> int:
    """Cuántos productos se vendían esa semana."""
    return len(_PRODUCTOS) + max(0, (semana - 20) // _CADA + 1)


def _definicion(producto: int) -> tuple[str, int, float]:
    nuevo = producto - len(_PRODUCTOS)
    return _PRODUCTOS[producto] if nuevo < 0 else _NUEVOS[nuevo % len(_NUEVOS)]


def _promociones(semana: int) -> np.ndarray:
    """Descuento planeado de cada producto y si se canceló: dos columnas."""
    azar = _azar(1, semana)
    n = _hay(semana)
    cuanto = azar.choice([0.10, 0.15, 0.20, 0.30], n, p=[0.3, 0.3, 0.25, 0.15])
    hay, cancelada = azar.random(n) < 0.09, azar.random(n) < 0.08
    return np.column_stack([np.where(hay, cuanto, 0.0), hay & cancelada])


def _descuentos(semana: int, n: int) -> np.ndarray:
    """Descuento que de verdad se aplicó a los primeros ``n`` productos."""
    planeado, cancelada = _promociones(semana).T
    real = np.where(cancelada > 0, 0.0, planeado)
    return np.pad(real, (0, max(0, n - len(real))))[:n]


def _temporada(semana: int) -> np.ndarray:
    """Factor de cada categoría en esa época del año."""
    dia = (_lunes(semana) + timedelta(days=3)).timetuple().tm_yday

    def ola(cima: int, altura: float) -> float:
        return 1 + altura * np.cos(2 * np.pi * (dia - cima) / 365.25)

    fin_de_anio = 1.35 if dia >= 335 else 1.0
    return np.array([ola(110, 0.30), ola(350, 0.12) * fin_de_anio, ola(20, 0.05), ola(80, 0.12)])


def _es_de_pago(semana: int) -> bool:
    """Si la semana incluye el día 15 o el último del mes."""
    lunes = _lunes(semana)
    return 9 <= lunes.day <= 15 or _lunes(semana + 1).month != lunes.month


def _ventas_esperadas(semana: int) -> np.ndarray:
    """Unidades esperadas por producto y bodega."""
    n = _hay(semana)
    categoria = np.array([_definicion(k)[1] for k in range(n)])
    fijo = [_azar(2, k) for k in range(n)]
    nivel = np.array([np.exp(a.normal(4.0, 0.55)) for a in fijo])
    reparto = np.array([np.exp(a.normal(0, 0.2, len(_BODEGAS))) for a in fijo])
    fase, ritmo = np.array([(a.uniform(0, 2 * np.pi), a.uniform(150, 260)) for a in fijo]).T
    tendencia = np.exp(0.28 * np.sin(2 * np.pi * semana / ritmo + fase))
    edad = semana - np.array([_estreno(k) for k in range(n)])
    promocion = 1 + 2.4 * _descuentos(semana, n)
    resaca = np.where(_descuentos(semana - 1, n) > 0, 0.84, 1.0)
    resaca *= np.where(_descuentos(semana - 2, n) > 0, 0.94, 1.0)
    # Lo que mueve a toda una categoría en una bodega y dura varias semanas.
    ola = sum(
        0.85**j * _azar(3, semana - j + 1000).normal(0, 0.055, (len(_CATEGORIAS), len(_BODEGAS)))
        for j in range(20)
    )
    por_producto = nivel * tendencia * promocion * resaca * np.minimum(1, 0.25 + edad / 12)
    por_producto *= _temporada(semana)[categoria] * (1 + 0.16 * _es_de_pago(semana))
    return por_producto[:, None] * reparto * np.array([*_BODEGAS.values()]) * np.exp(ola[categoria])


def _movimientos(semana: int) -> pd.DataFrame:
    """Ventas, devoluciones y anulaciones de una semana, repartidas por día."""
    azar = _azar(4, semana)
    esperado = _ventas_esperadas(semana)
    n, bodegas = esperado.shape
    unidades = azar.poisson(esperado * azar.gamma(30, 1 / 30, esperado.shape))
    dias = azar.multinomial(unidades, [_DESPACHO[b] for b in _BODEGAS])
    devueltas = azar.binomial(unidades, 0.015)
    producto, bodega, dia = np.nonzero(dias)
    ventas = pd.DataFrame(
        {"p": producto, "b": bodega, "d": dia, "TIPO": "V", "UNIDADES": dias[producto, bodega, dia]}
    )
    producto, bodega = np.nonzero(devueltas)
    regresos = pd.DataFrame(
        {
            "p": producto,
            "b": bodega,
            "d": azar.integers(0, 6, len(producto)),
            "TIPO": "D",
            "UNIDADES": devueltas[producto, bodega],
        }
    )
    anuladas = ventas[azar.random(len(ventas)) < 0.01].assign(ESTADO="X")
    df = pd.concat([ventas.assign(ESTADO="A"), regresos.assign(ESTADO="A"), anuladas])
    df = df.sort_values(["d", "p", "b", "TIPO", "ESTADO"], kind="stable", ignore_index=True)
    lista = np.array([_definicion(k)[2] for k in range(n)])
    precio = lista * (1 - _descuentos(semana, n))
    df["PRECIO_UNITARIO"] = (precio[df["p"]] * azar.normal(1, 0.01, len(df))).round(2)
    df.loc[azar.random(len(df)) < 0.015, "PRECIO_UNITARIO"] = np.nan
    df["ID_MOVIMIENTO"] = semana * 100_000 + np.arange(1, len(df) + 1)
    df["FECHA"] = pd.Timestamp(_lunes(semana)) + pd.to_timedelta(df["d"], unit="D")
    return df


def _demanda(ultimo: Periodo) -> list[Fuente]:
    fin = (ultimo.inicio - _ORIGEN).days // 7
    semanas = range(fin - SEMANAS + 1, fin + 1)
    codigos = np.array([f"P{k + 1:03d}" for k in range(_hay(fin + _PLANEADAS))])
    movimientos = pd.concat([_movimientos(s) for s in semanas], ignore_index=True)
    movimientos["COD_PRODUCTO"] = codigos[movimientos["p"]]
    movimientos["COD_BODEGA"] = np.array([*_BODEGAS])[movimientos["b"]]
    columnas = ["ID_MOVIMIENTO", "FECHA", "COD_PRODUCTO", "COD_BODEGA", "TIPO", "UNIDADES"]
    movimientos = movimientos[[*columnas, "PRECIO_UNITARIO", "ESTADO"]]

    planes = []
    for semana in range(semanas[0], fin + _PLANEADAS + 1):
        cuanto, cancelada = _promociones(semana).T
        for k in np.flatnonzero(cuanto):
            planes.append((_lunes(semana), codigos[k], cuanto[k], "AC"[int(cancelada[k])]))
    promociones = pd.DataFrame(planes, columns=["SEMANA", "COD_PRODUCTO", "DESCUENTO", "ESTADO"])
    promociones["SEMANA"] = pd.to_datetime(promociones["SEMANA"])

    n = _hay(fin)
    fichas = [_definicion(k) for k in range(n)]
    productos = pd.DataFrame(
        {
            "COD_PRODUCTO": codigos[:n],
            "NOMBRE_PRODUCTO": [f[0] for f in fichas],
            "CATEGORIA": [_CATEGORIAS[f[1]] for f in fichas],
            "PRECIO_LISTA": [f[2] for f in fichas],
            "FECHA_ALTA": pd.to_datetime([_lunes(_estreno(k)) for k in range(n)]),
        }
    )
    if fin - _estreno(n - 1) < _CADA:  # el último en llegar todavía no está clasificado
        productos.loc[n - 1, "CATEGORIA"] = None
    return [
        Fuente(
            "VENTAS.MOVIMIENTOS",
            movimientos,
            "Ventas y devoluciones por día (datos inventados)",
            {
                "TIPO": "V venta, D devolución",
                "ESTADO": "A vigente, X anulado",
                "PRECIO_UNITARIO": "Precio pagado, con descuento",
            },
            {"PRECIO_UNITARIO": "COMMA12.2"},
        ),
        Fuente(
            "VENTAS.PROMOCIONES",
            promociones,
            "Calendario de promociones (datos inventados)",
            {"SEMANA": "Lunes de la semana", "ESTADO": "A aprobada, C cancelada"},
        ),
        Fuente("DWH.PRODUCTOS", productos, "Maestro de productos (datos inventados)"),
    ]


# --- cancelación: clientes de un servicio por suscripción -----------------------------------

MESES = 34
_PLANES = {"BASICO": 45.0, "ESTANDAR": 70.0, "FAMILIAR": 110.0}
_CANALES = ("WEB", "TIENDA", "TELEFONO", "REFERIDO")
_MOTIVOS = ("COBRO", "CALIDAD", "SOPORTE")


def _mes(numero: int) -> date:
    return date(_ORIGEN.year + numero // 12, numero % 12 + 1, 1)


def _altas(mes: int, cuantas: int, primero: int, azar: np.random.Generator) -> pd.DataFrame:
    """Clientes que entran en un mes, con lo que no cambia de cada uno."""
    plan = azar.choice(len(_PLANES), cuantas, p=[0.45, 0.35, 0.20])
    return pd.DataFrame(
        {
            "id": np.arange(primero, primero + cuantas),
            "plan": plan,
            "canal": azar.choice(len(_CANALES), cuantas, p=[0.4, 0.25, 0.2, 0.15]),
            "sin_canal": azar.random(cuantas) < 0.04,
            "alta": mes,
            "dia": azar.integers(1, 29, cuantas),
            "cuota": np.array([*_PLANES.values()])[plan],
            "uso": np.exp(azar.normal(2.7 + 0.25 * plan, 0.45)),
            "animo": azar.normal(0.3, 0.6, cuantas),  # qué tan a gusto está: nadie lo ve
            "alza": -99,
            "quejas": 0,
        }
    )


def _un_mes(mes: int, c: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Avanza un mes: qué hizo cada cliente y quién canceló."""
    azar = _azar(6, mes)
    n = len(c)
    antiguedad = mes - c["alta"]
    # Primero se decide quién se va, con lo que vivió hasta el mes pasado.
    aniversario = (antiguedad % 12 <= 1) & (antiguedad >= 11)
    riesgo = (
        -4.35 - 0.95 * c["animo"] + 0.75 * c["quejas"].clip(upper=3)
        + 0.8 * (mes - c["alza"] <= 2) + 0.35 * (c["plan"] == 0) + 0.3 * (c["canal"] == 2)
        + 0.7 * aniversario + 0.5 * antiguedad.between(1, 3)
    )  # fmt: skip
    se_va = (azar.random(n) < 1 / (1 + np.exp(-riesgo))) & (antiguedad >= 1)

    sube = (antiguedad % 12 == 0) & (antiguedad > 0) & (azar.random(n) < 0.45)
    c = c.assign(
        cuota=np.where(sube, (c["cuota"] * 1.08).round(2), c["cuota"]),
        alza=np.where(sube, mes, c["alza"]),
    )
    quejas = azar.poisson(np.exp(-2.6 - 0.45 * c["animo"] + 0.9 * sube))
    c["animo"] = 0.82 * c["animo"] - 0.28 * quejas + azar.normal(0.03, 0.42, n)
    c["quejas"] = quejas + (c["quejas"] > 0)
    horas = c["uso"] * np.exp(0.45 * c["animo"] + azar.normal(0, 0.18, n))
    horas *= np.where(se_va, 0.4, 1.0)
    c = c.assign(horas=horas, estado=np.where(se_va, "C", "A"))

    web = azar.beta(2, 3, n)
    dos = azar.random(n) < 0.55
    registrado = azar.random(n) >= 0.02  # a veces el uso no llega a registrarse
    partes = []
    for equipo, parte, usa in (
        ("MOVIL", np.where(dos, 1 - web, 1.0), registrado),
        ("WEB", web, registrado & dos),
    ):
        x = pd.DataFrame({"id": c["id"], "HORAS": (horas * parte).round(1), "DISPOSITIVO": equipo})
        x["DIAS_ACTIVOS"] = azar.binomial(28, 1 - np.exp(-(horas * parte) / 14))
        partes.append(x[usa])
    uso = pd.concat(partes)
    uso = uso[uso["HORAS"] > 0]

    reclamos = pd.DataFrame({"id": np.repeat(c["id"].to_numpy(), quejas)})
    segundos = azar.integers(0, 28 * 86_400, len(reclamos))
    reclamos["FECHA_HORA"] = pd.Timestamp(_mes(mes)) + pd.to_timedelta(segundos, unit="s")
    reclamos["MOTIVO"] = azar.choice(_MOTIVOS, len(reclamos), p=[0.45, 0.3, 0.25])
    return c, uso, reclamos


def _cancelacion(ultimo: Periodo) -> list[Fuente]:
    fin = (ultimo.inicio.year - _ORIGEN.year) * 12 + ultimo.inicio.month - 1
    clientes = _altas(0, 1200, 1, _azar(5, 0))
    clientes["alta"] = -_azar(5, 1).integers(1, 60, len(clientes))
    siguiente = len(clientes) + 1
    fotos, usos, reclamos = [], [], []
    for mes in range(fin + 1):
        azar = _azar(5, mes + 2)
        nuevos = _altas(mes, int(azar.poisson(42)), siguiente, azar)
        siguiente += len(nuevos)
        clientes, uso, quejas = _un_mes(mes, pd.concat([clientes, nuevos], ignore_index=True))
        if mes > fin - MESES:
            fotos.append(clientes.assign(FECHA_CORTE=_mes(mes + 1) - timedelta(days=1)))
            usos.append(uso.assign(PERIODO=int(f"{_mes(mes):%Y%m}")))
            reclamos.append(quejas)
        clientes = clientes[clientes["estado"] == "A"].reset_index(drop=True)

    def codigo(ids: pd.Series) -> pd.Series:
        return "C" + ids.astype(str).str.zfill(6)

    f = pd.concat(fotos, ignore_index=True)
    altas = [date(_mes(m).year, _mes(m).month, d) for m, d in zip(f["alta"], f["dia"], strict=True)]
    fotos_mes = pd.DataFrame(
        {
            "FECHA_CORTE": pd.to_datetime(f["FECHA_CORTE"]),
            "ID_CLIENTE": codigo(f["id"]),
            "CORREO": codigo(f["id"]).str.lower() + "@example.com",
            "PLAN": np.array([*_PLANES])[f["plan"]],
            "CANAL_ALTA": np.where(f["sin_canal"], None, np.array(_CANALES)[f["canal"]]),
            "FECHA_ALTA": pd.to_datetime(altas),
            "CUOTA": f["cuota"],
            "ESTADO": f["estado"],
        }
    )
    u = pd.concat(usos, ignore_index=True)
    uso_mes = pd.DataFrame({"PERIODO": u["PERIODO"], "ID_CLIENTE": codigo(u["id"])})
    uso_mes[["DISPOSITIVO", "HORAS", "DIAS_ACTIVOS"]] = u[["DISPOSITIVO", "HORAS", "DIAS_ACTIVOS"]]
    r = pd.concat(reclamos).sort_values("FECHA_HORA", kind="stable", ignore_index=True)
    reclamos_todos = pd.DataFrame(
        {
            "ID_RECLAMO": r["FECHA_HORA"].dt.strftime("%Y%m%d%H%M%S") + r["id"].astype(str),
            "FECHA_HORA": r["FECHA_HORA"],
            "ID_CLIENTE": codigo(r["id"]),
            "MOTIVO": r["MOTIVO"],
        }
    )
    return [
        Fuente(
            "DWH.CLIENTES_MES",
            fotos_mes,
            "Clientes al cierre de cada mes (datos inventados)",
            {
                "FECHA_CORTE": "Último día del mes",
                "CUOTA": "Cuota mensual",
                "ESTADO": "A activo, C canceló ese mes",
            },
            {"CUOTA": "COMMA12.2"},
        ),
        Fuente(
            "DWH.USO_MES",
            uso_mes,
            "Uso mensual por cliente y dispositivo (datos inventados)",
            {"PERIODO": "Mes, como AAAAMM", "HORAS": "Horas de uso en el mes"},
        ),
        Fuente("VENTAS.RECLAMOS", reclamos_todos, "Reclamos recibidos (datos inventados)"),
    ]
