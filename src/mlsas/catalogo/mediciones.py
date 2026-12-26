"""Lo que se mide de una tabla en un corte: la clave, los cruces y cada columna."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..errores import ErrorConfiguracion
from ..sas.sesion import Sesion
from . import consultas
from .agregados import UMBRAL, conteo, porcentaje, redondear, reparto
from .almacen import Catalogo, Columna
from .corte import Rango, condicion, nombre_sas
from .escaneo import entero, texto
from .ficha import TIPOS_DE_CORTE, Ficha, columnas_del_cruce
from .nombres import es_familia, miembro, separar

GRANDE = 20_000_000  # filas a partir de las cuales no se lee una tabla sin filtro
MAXIMO_VALORES = 20  # con más valores distintos no es un código
_MAXIMO_LARGO = 60  # un texto más largo es una descripción: no se cuentan sus valores


@dataclass
class Fuente:
    """Una tabla con un filtro, lista para pedirle agregados."""

    sesion: Sesion
    tabla: str
    donde: str

    def medir(self, expresiones: Sequence[str], tanda: int = 60) -> list[int]:
        """Evalúa conteos en una lectura por tanda y los devuelve en orden."""
        salida: list[int] = []
        for i in range(0, len(expresiones), tanda):
            parte = expresiones[i : i + tanda]
            salida += self.fila(consultas.agregados(self.tabla, self.donde, parte))
        return salida

    def fila(self, select: str) -> list[int]:
        """La única fila de una consulta cuyas columnas se llaman ``v0``, ``v1``..."""
        df = self.sesion.consultar(select, "el perfil del catálogo").rename(columns=str.lower)
        return [entero(df[f"v{i}"].iloc[0]) or 0 for i in range(len(df.columns))]


def probar_clave(fuente: Fuente, clave: list[str], avisos: list[str]) -> list[dict[str, str]]:
    if not clave:
        avisos.append("No se probó la clave: la ficha no la dice. Pruébala con --clave A,B")
        return []
    repetidas, _, maximo = fuente.fila(consultas.clave_repetida(fuente.tabla, fuente.donde, clave))
    vacias = fuente.fila(consultas.clave_incompleta(fuente.tabla, fuente.donde, clave))[0]
    resultado = "no se repite"
    if repetidas:
        resultado = f"SE REPITE en {conteo(repetidas)} casos (hasta {maximo:,} filas por clave)"
    if vacias:
        resultado += f"; {conteo(vacias)} filas con la clave incompleta"
    if repetidas or vacias:
        pista = ". Busca qué columna falta; si no la hay, en la ficha va clave: ninguna"
        avisos.append(f"La clave {' + '.join(clave)} {resultado}{pista if repetidas else ''}")
    return [{"prueba": "clave", "detalle": " + ".join(clave), "resultado": resultado}]


# --- cruces ---------------------------------------------------------------------------------


def probar_cruces(
    catalogo: Catalogo,
    fuente: Fuente,
    ficha: Ficha | None,
    rango: Rango | None,
    avisos: list[str],
) -> list[dict[str, str]]:
    """Mide los cruces que dice la ficha: cuántas filas encuentran pareja y si se duplican."""
    salida = []
    for cruce in ficha.lista("cruces") if ficha else []:
        if not isinstance(cruce, dict):
            continue
        con = texto(cruce.get("con")).upper()
        try:
            nombre = catalogo.resolver(con)
            comunes = _columnas(catalogo, ficha.tabla) & _columnas(catalogo, nombre)
            pares, del_corte = columnas_del_cruce(texto(cruce.get("por")), comunes)
            otra = _otra_tabla(catalogo, nombre, pares, rango)
            if del_corte and otra == (nombre, "1=1"):
                raise ErrorConfiguracion("la ficha de esa tabla no dice cómo se filtra el corte")
        except ErrorConfiguracion as error:
            avisos.append(f"No se probó el cruce con {con}: {error.mensaje}")
            continue
        filas, con_pareja, maximo, total = fuente.fila(
            consultas.cobertura((fuente.tabla, fuente.donde), otra, pares)
        )
        resultado = f"filas que encuentran pareja: {porcentaje(con_pareja, filas)}"
        if maximo > 1:
            promedio = total / max(con_pareja, 1)
            resultado += f"; DUPLICA: hasta {maximo:,} por llave, {promedio:.1f} en promedio"
            if texto(cruce.get("cardinalidad")) in ("1:1", "n:1"):
                avisos.append(f"El cruce con {con} duplica filas y la ficha dice que no.")
        else:
            resultado += "; no duplica"
        detalle = ", ".join(a if a == b else f"{a}={b}" for a, b in pares)
        detalle += " en el mismo corte" if otra[1] != "1=1" else ""
        salida.append({"prueba": f"cruce {con}", "detalle": detalle, "resultado": resultado})
    return salida


def _columnas(catalogo: Catalogo, tabla: str) -> set[str]:
    return {c["columna"] for c in catalogo.leer(tabla, "columnas")}


def _otra_tabla(
    catalogo: Catalogo, nombre: str, pares: list[tuple[str, str]], rango: Rango | None
) -> tuple[str, str]:
    """Tabla y filtro del otro lado del cruce, en el mismo corte si guarda historia."""
    existentes = _columnas(catalogo, nombre)
    faltan = [b for _, b in pares if existentes and b not in existentes]
    if faltan:
        raise ErrorConfiguracion(f"{nombre} no tiene {', '.join(faltan)}")
    ficha = catalogo.ficha_de(nombre)
    tipo = str(ficha.campo("corte.tipo")) if ficha else ""
    if es_familia(nombre) and rango:
        return tabla_del_corte(nombre, rango), "1=1"
    if ficha and tipo in TIPOS_DE_CORTE and rango:
        return nombre, condicion(str(ficha.campo("corte.columna")), tipo, rango)
    filas = entero(catalogo.auto(nombre).get("filas"))
    if tipo != "sin_corte" and (filas is None or filas > GRANDE):
        raise ErrorConfiguracion("su ficha no dice cómo se filtra el corte y es grande")
    return nombre, "1=1"


def tabla_del_corte(familia: str, rango: Rango) -> str:
    """``DWH.CLIENTES_{AAAAMM}`` en noviembre es ``DWH.CLIENTES_202611``."""
    forma = "%Y%m" if familia.endswith("{AAAAMM}") else "%Y%m%d"
    return miembro(familia, f"{rango.desde:{forma}}")


# --- columnas -------------------------------------------------------------------------------


def medir_columnas(
    fuente: Fuente, columnas: list[Columna], clave: list[str], filas: int
) -> list[dict[str, str]]:
    """Vacíos, valores distintos y, según el caso, valores frecuentes o percentiles."""
    llenas = dict(
        zip(
            (c.nombre for c in columnas),
            fuente.medir([f"count({nombre_sas(c.nombre)})" for c in columnas]),
            strict=True,
        )
    )
    contables = [
        c.nombre
        for c in columnas
        if c.nombre not in clave
        and c.tipo in ("char", "num")
        and (entero(c.largo) or 0) <= _MAXIMO_LARGO
    ]
    # Cada count(distinct) guarda todos los valores en memoria: por eso van de diez en diez.
    cuentas = fuente.medir([f"count(distinct {nombre_sas(c)})" for c in contables], tanda=10)
    distintos = dict(zip(contables, cuentas, strict=True))
    percentiles = _percentiles(
        fuente,
        [
            c.nombre
            for c in columnas
            if c.tipo == "num"
            and distintos.get(c.nombre, 0) > MAXIMO_VALORES
            and llenas[c.nombre] >= 2 * UMBRAL
        ],
    )
    salida = []
    for columna in columnas:
        nombre, llena = columna.nombre, llenas[columna.nombre]
        medida = dict.fromkeys(
            ("columna", "vacios", "distintos", "valores", "p10", "p50", "p90"), ""
        )
        medida["columna"] = nombre
        medida["vacios"] = porcentaje(filas - llena, filas)
        if nombre in distintos:
            cuantos = distintos[nombre]
            medida["distintos"] = f"{cuantos:,}" if cuantos < 1000 else redondear(cuantos)
            if 0 < cuantos <= MAXIMO_VALORES and not columna.sensible:
                medida["valores"] = _valores(fuente, nombre)
        if nombre in percentiles:
            p10, p50, p90 = map(redondear, percentiles[nombre])
            medida["p50"] = p50
            if llena >= 10 * UMBRAL:  # para que queden al menos 11 casos a cada lado
                medida["p10"], medida["p90"] = p10, p90
        salida.append(medida)
    return salida


def _valores(fuente: Fuente, columna: str) -> str:
    df = fuente.sesion.consultar(
        consultas.valores(fuente.tabla, fuente.donde, columna), "los valores de un código"
    )
    return reparto(
        (texto(valor), entero(casos) or 0) for valor, casos in df.itertuples(index=False)
    )


def _percentiles(fuente: Fuente, columnas: list[str]) -> dict[str, tuple[float, ...]]:
    if not columnas:
        return {}
    sesion = fuente.sesion
    if sesion.metodo == "simulado":  # no tiene PROC MEANS
        libreria, tabla = separar(fuente.tabla)
        donde = "" if fuente.donde == "1=1" else fuente.donde
        df = sesion.leer(libreria, tabla, columnas, donde).rename(columns=str.upper)
        return {c: tuple(df[c].astype(float).quantile([0.1, 0.5, 0.9])) for c in columnas}
    sesion.ejecutar(
        consultas.percentiles(fuente.tabla, fuente.donde, columnas, "work._MLSAS_PCT"),
        "los percentiles",
    )
    fila = sesion.leer("WORK", "_MLSAS_PCT").rename(columns=str.lower).iloc[0]
    return {
        c: tuple(float(fila[f"p{n}_{i}"]) for n in (10, 50, 90)) for i, c in enumerate(columnas)
    }
