"""La tabla base: leerla, normalizarla, revisarla y resumirla sin mostrar filas.

Todo pasa por :func:`normalizar`, tanto al entrenar como al predecir. Así un código que llega
como ``1`` en una extracción y como ``1.0`` en la siguiente sigue siendo la misma categoría.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import Datos, Proyecto
from .errores import DatosNoListos, ErrorDatos
from .periodos import Periodo, normalizar_fechas, rango, siempre_cerrado
from .salida import Hallazgo, hay_errores

SIN_DATO = "(sin dato)"
SIN_NADIE = "períodos"  # dónde dice ``validar`` que en un período nadie trae datos
MINIMO_GRUPO = 11  # no se muestra un grupo con menos casos: podría señalar a una persona
_ROTO = re.compile("[\u00c2\u00c3][\u0080-\u00bf\u0152-\u2122]|\ufffd")
_CENTINELAS = (-9999999, -999999, -99999, -9999, 9999999, 99999999, 999999999)


@dataclass
class Base:
    """Una extracción guardada en disco."""

    df: pd.DataFrame
    conjunto: str
    corte: Periodo
    carpeta: Path
    manifiesto: dict[str, Any] = field(default_factory=dict)

    @property
    def simulada(self) -> bool:
        """Salió de la base de práctica, no de un SAS de verdad."""
        return self.manifiesto.get("metodo") == "simulado"


# --- lectura --------------------------------------------------------------------------------


def cortes_disponibles(p: Proyecto, conjunto: str) -> list[Periodo]:
    """Cortes ya extraídos de un conjunto, del más antiguo al más reciente."""
    carpeta = p.ruta("datos", "crudo", conjunto)
    salida = []
    for hija in sorted(carpeta.glob("*")) if carpeta.is_dir() else []:
        if (hija / "base.parquet").is_file():
            try:
                salida.append(p.periodo(hija.name))
            except Exception:  # una carpeta con otro nombre no es un corte
                continue
    return sorted(salida)


def cargar(p: Proyecto, conjunto: str, corte: Periodo | None = None) -> Base:
    """Lee la base de un corte; sin corte, la más reciente. Devuelve los datos normalizados."""
    if corte is None:
        disponibles = cortes_disponibles(p, conjunto)
        if not disponibles:
            raise DatosNoListos(
                f"No hay datos extraídos del conjunto '{conjunto}'.",
                f"Ejecuta: mlsas extraer --conjunto {conjunto}",
            )
        corte = disponibles[-1]
    carpeta = p.carpeta_datos(conjunto, corte)
    archivo = carpeta / "base.parquet"
    if not archivo.is_file():
        raise DatosNoListos(
            f"No están los datos de '{conjunto}' para el corte {corte}.",
            f"Ejecuta: mlsas extraer --conjunto {conjunto} --corte {corte}",
        )
    manifiesto = {}
    try:
        if (carpeta / "manifiesto.json").is_file():
            manifiesto = json.loads((carpeta / "manifiesto.json").read_text(encoding="utf-8"))
        df = pd.read_parquet(archivo)
    except ValueError as error:  # también los de pyarrow y json: un archivo a medio copiar
        raise ErrorDatos(
            f"Los datos de '{conjunto}' para el corte {corte} están dañados o incompletos.",
            f"Extráelos otra vez: mlsas extraer --conjunto {conjunto} --corte {corte}",
        ) from error
    return Base(normalizar(p.datos, df), conjunto, corte, carpeta, manifiesto)


# --- normalización --------------------------------------------------------------------------


def texto_clave(serie: pd.Series) -> pd.Series:
    """Texto estable para identificadores y categorías.

    ``1``, ``1.0`` y ``" 1 "`` quedan como ``"1"``; los ceros a la izquierda de un texto se
    conservan; los vacíos quedan como ``"(sin dato)"``.
    """
    serie = _con_su_tipo(serie)
    if pd.api.types.is_bool_dtype(serie):
        serie = serie.astype("Int64")
    if pd.api.types.is_float_dtype(serie):
        enteros = serie.dropna()
        if (enteros.abs() < 2**63).all() and (enteros == enteros.round()).all():
            serie = serie.astype("Int64")
    # Se limpia cada valor distinto y no cada fila: con millones de filas ocupa la décima parte.
    # Con pyarrow, porque en otros textos pandas compara sólo hasta el primer carácter nulo.
    codigos, distintos = pd.factorize(serie.astype("string[pyarrow]"), use_na_sentinel=False)
    texto = pd.Series(distintos, dtype="string").str.strip()
    texto = texto.str.replace(r"^(-?\d+)\.0+$", r"\1", regex=True)
    texto = texto.mask(texto.isna() | (texto == ""), SIN_DATO).astype(object)
    valores = texto.to_numpy(dtype=object)[codigos]
    return pd.Series(valores, index=serie.index, name=serie.name, dtype=object)


def sin_valor(serie: pd.Series) -> pd.Series:
    """Qué filas vienen vacías. En una categoría ya normalizada, el vacío es ``SIN_DATO``."""
    if pd.api.types.is_numeric_dtype(serie) or pd.api.types.is_datetime64_any_dtype(serie):
        return serie.isna()
    return texto_clave(serie) == SIN_DATO


def _con_su_tipo(serie: pd.Series) -> pd.Series:
    """Números, lógicos y fechas que llegaron como objetos sueltos (Decimal, lógicos con vacíos)."""
    if serie.dtype != object:
        return serie
    clase = pd.api.types.infer_dtype(serie, skipna=True)
    if clase == "boolean":
        return serie.astype("boolean")
    if clase in ("integer", "floating", "mixed-integer-float", "decimal", "empty"):
        return pd.to_numeric(serie, errors="coerce")
    if clase in ("date", "datetime", "datetime64"):
        return pd.to_datetime(serie, errors="coerce")
    return serie


def numeros(serie: pd.Series) -> pd.Series:
    """Convierte a número; un texto que no lo es (``12,5``) detiene en vez de quedar vacío."""
    salida = pd.to_numeric(serie, errors="coerce")
    perdidos = salida.isna() & serie.notna()
    if perdidos.any():
        texto = serie[perdidos].astype("string").str.strip()
        cuantos = int((~texto.isin(["", "."])).sum())  # así escribe SAS un vacío
        if cuantos:
            raise ErrorDatos(
                f"La columna '{serie.name}' trae {cuantos:,} valores que no son números.",
                "Conviértela en SAS con input(): suele ser un texto o un número con coma decimal.",
            )
    return salida


def normalizar(d: Datos, df: pd.DataFrame) -> pd.DataFrame:
    """Columnas en minúscula, llaves como texto, fecha al inicio del período y orden fijo."""
    df = df.rename(columns={c: str(c).strip().lower() for c in df.columns})
    if df.columns.duplicated().any():
        repetidas = sorted(set(df.columns[df.columns.duplicated()]))
        raise ErrorDatos(f"Hay columnas repetidas: {', '.join(repetidas)}.")
    faltan = [c for c in [*d.entidad, d.fecha] if c not in df.columns]
    if faltan:
        raise ErrorDatos(
            f"La base no trae las columnas {', '.join(faltan)}.",
            "Revisa datos.entidad y datos.fecha en proyecto.yaml, o el SELECT del último paso.",
        )
    df = df.copy()
    for columna in d.entidad:
        df[columna] = texto_clave(df[columna])
    for columna in d.categoricas:
        if columna in df:
            df[columna] = texto_clave(df[columna])
    df[d.fecha] = normalizar_fechas(df[d.fecha], d.frecuencia, d.inicio_semana)
    if d.objetivo in df:
        numero = numeros(df[d.objetivo]).astype(float)
        df[d.objetivo] = numero.replace([np.inf, -np.inf], np.nan)
    for columna in df.columns:
        if columna in {*d.entidad, *d.categoricas, d.fecha, d.objetivo}:
            continue
        df[columna] = _con_su_tipo(df[columna])
        if pd.api.types.is_numeric_dtype(df[columna]):  # también los lógicos
            df[columna] = df[columna].astype(float).replace([np.inf, -np.inf], np.nan)
    return df.sort_values([*d.entidad, d.fecha], kind="stable").reset_index(drop=True)


def periodo_de(d: Datos, marca: Any) -> Periodo:
    return Periodo.desde_fecha(pd.Timestamp(marca).date(), d.frecuencia, d.inicio_semana)


# A cuántos períodos queda el mismo momento de otro año. Por día no hay: los feriados se mueven, y
# van en una columna conocida a futuro.
_UN_ANIO = {"semanal": (51, 52, 53), "mensual": (12,)}

# Una columna con más valores que éstos es una medida, como la temperatura. Que uno de ellos
# coincida con un día vacío no lo anuncia.
_VALORES_DE_UN_ANUNCIO = 20

# Con una probabilidad menor que ésta, que nadie se moviera en esos días no fue suerte.
_CASUALIDAD = 0.01


def cierres(cuantas: np.ndarray, frecuencia: str) -> np.ndarray:
    """Períodos en que nadie se movió y lo normal son muchos: un cierre general o un hueco.

    ``cuantas`` son los casos con movimiento de cada período, en orden y sin saltos. Se compara
    con las cuatro veces anteriores (por día, el mismo día de la semana): un feriado se nota; un
    domingo en que siempre se cierra, no. Con menos de 10 no se sabe: quizá abrieron y nadie
    compró.

    Tampoco cuenta la semana o el mes en que se cierra cada año, como el fin de diciembre: eso sí
    lo aprende el modelo, y sin esos ceros pronosticaría una venta normal.
    """
    ciclo = 7 if frecuencia == "diaria" else 1
    vacio = cuantas == 0
    salida = np.zeros(len(cuantas), dtype=bool)
    desde = np.arange(4 * ciclo, len(cuantas))
    if len(desde):
        antes = np.median([cuantas[desde - k * ciclo] for k in (1, 2, 3, 4)], axis=0)
        salida[desde] = vacio[desde] & (antes >= 10)
    for n in _UN_ANIO.get(frecuencia, ()):
        salida[n:] &= ~vacio[:-n]
        salida[:-n] &= ~vacio[n:]
    return salida


def anunciados(
    df: pd.DataFrame, fecha: str, columnas: Iterable[str], vacios: Iterable[pd.Timestamp]
) -> pd.DatetimeIndex:
    """Cuáles de los períodos ``vacios`` anuncia una columna conocida a futuro, como un feriado.

    Que traigan filas no basta, porque una carga que falta también puede traerlas: la columna
    tiene que decir algo que casi nunca dice en los demás.
    """
    es_vacio = df[fecha].isin(vacios)
    dicho = pd.Series(False, index=df.index)
    for c in columnas:
        en_vacios = es_vacio.groupby(df[c]).mean()
        if len(en_vacios) <= _VALORES_DE_UN_ANUNCIO:
            dicho |= df[c].isin(en_vacios.index[en_vacios >= 0.5])
    parte = dicho[es_vacio].groupby(df.loc[es_vacio, fecha]).mean()
    return pd.DatetimeIndex(parte.index[parte >= 0.5])


def cierran(d: Any, df: pd.DataFrame, fechas: pd.DatetimeIndex, ultimo: pd.Timestamp) -> np.ndarray:
    """Cuáles de ``fechas`` son de cierre después de ``ultimo``, por lo que pasó en las parecidas.

    Se parecen las del mismo día de la semana, y las que dicen lo mismo en una columna conocida a
    futuro, como un feriado. Vale si en ninguna se movió nadie y no pudo ser casualidad.
    ``fechas`` son todos los períodos desde el primero, sin saltos.
    """
    salida = np.zeros(len(fechas), dtype=bool)
    pasado, abre = np.asarray(fechas <= ultimo), np.ones(len(fechas), dtype=bool)
    vacio = ~fechas.isin(df.loc[df[d.objetivo].notna() & (df[d.objetivo] != 0), d.fecha])

    def nunca(parecidas: np.ndarray, minimo: int) -> bool:
        n, otras = int(parecidas.sum()), vacio[pasado & abre & ~parecidas]
        if n < minimo or not vacio[parecidas].all() or not len(otras):
            return False
        return bool(otras.mean() ** n <= _CASUALIDAD)

    if d.frecuencia == "diaria":
        dia = fechas.day_of_week.to_numpy()
        recientes = pasado & np.asarray(fechas > ultimo - pd.Timedelta(weeks=26))
        cerrados = [n for n in range(7) if nunca(recientes & (dia == n), 4)]
        # Lo que diga una columna en un domingo en que siempre se cierra no prueba nada.
        abre = ~np.isin(dia, cerrados)
        salida = ~abre & ~pasado
    if not (vacio & pasado & abre).any():
        return salida
    for c in (c for c in d.conocidas_futuro if c in df):
        cuantas = df.groupby([d.fecha, c]).size().unstack(fill_value=0)
        if cuantas.shape[1] > _VALORES_DE_UN_ANUNCIO:
            continue
        parte = cuantas.div(df.groupby(d.fecha).size(), axis=0)
        for valor in parte:
            dicen = np.asarray(fechas.isin(parte.index[parte[valor] >= 0.5]))
            if nunca(dicen & pasado & abre, 2):
                salida |= dicen & ~pasado
    return salida


def se_cerro(d: Datos, df: pd.DataFrame, corte: Periodo) -> bool:
    """¿Los períodos sin movimiento que faltan para llegar al corte son todos de cierre?"""
    y = df[d.objetivo]
    con_venta = df.loc[y.notna() & (y != 0) & (df[d.fecha] <= pd.Timestamp(corte.inicio)), d.fecha]
    if con_venta.empty or con_venta.max() == pd.Timestamp(corte.inicio):
        return False
    todos = rango(periodo_de(d, con_venta.min()), corte)
    fechas = pd.DatetimeIndex([pd.Timestamp(x.inicio) for x in todos])
    return bool(cierran(d, df, fechas, con_venta.max())[fechas > con_venta.max()].all())


def ultimo_con_objetivo(d: Datos, df: pd.DataFrame, corte: Periodo) -> Periodo:
    """Último período del que ya se conoce el objetivo, sin pasar de ``corte``."""
    conocido = df.loc[df[d.objetivo].notna() & (df[d.fecha] <= pd.Timestamp(corte.inicio)), d.fecha]
    if conocido.empty:
        raise ErrorDatos(
            f"No hay ningún valor de '{d.objetivo}' hasta el corte {corte}.",
            "Revisa el filtro de fechas del último paso SAS.",
        )
    ultimo = periodo_de(d, conocido.max())
    if d.maduracion:
        ultimo = min(ultimo, corte.mas(-d.maduracion))
        primero = periodo_de(d, conocido.min())
        if ultimo < primero:
            raise ErrorDatos(
                f"Con datos.maduracion: {d.maduracion}, sólo se conoce el resultado hasta "
                f"{ultimo}, y la base empieza en {primero}.",
                "Pide más historia (sas.historia). Si el objetivo de esta base ya está completo, "
                "pon datos.maduracion: 0.",
            )
    return ultimo


# --- revisión -------------------------------------------------------------------------------


def validar(
    d: Datos,
    df: pd.DataFrame,
    tipo: str,
    corte: Periodo,
    con_objetivo: bool = True,
    en_marcha: bool = False,
) -> list[Hallazgo]:
    """Problemas de la base ya normalizada. Los errores impiden entrenar o predecir.

    ``en_marcha`` es la revisión de cada corrida: calla los huecos viejos de la historia.
    """
    h: list[Hallazgo] = []

    def error(donde: str, mensaje: str, que_hacer: str = "") -> None:
        h.append(Hallazgo("error", donde, mensaje, que_hacer))

    def aviso(donde: str, mensaje: str, que_hacer: str = "") -> None:
        h.append(Hallazgo("aviso", donde, mensaje, que_hacer))

    if df.empty:
        error("filas", "la base está vacía", "Revisa los filtros de los pasos SAS.")
        return h

    sin_fecha = int(df[d.fecha].isna().sum())
    if sin_fecha:
        error(d.fecha, f"{sin_fecha:,} filas tienen una fecha que no se entiende")
    for columna in d.entidad:
        vacios = int((df[columna] == SIN_DATO).sum())
        if vacios:
            error(columna, f"{vacios:,} filas no tienen identificador")
    repetidas = int(df.duplicated([*d.entidad, d.fecha]).sum())
    if repetidas:
        error(
            "llave",
            f"{repetidas:,} filas repiten {' + '.join([*d.entidad, d.fecha])}",
            "Busca el JOIN que multiplica filas, o agrega un GROUP BY en el último paso.",
        )
    for columna in [*d.categoricas, *d.conocidas_futuro]:
        if columna not in df:
            error(columna, "la columna no viene en la base")
    for campo in ("excluir", "sensibles"):
        for columna in (c for c in getattr(d, campo) if c not in df):
            aviso(
                columna,
                f"está en datos.{campo}, pero no viene en la base",
                "¿Está bien escrita? Si la crea src/variables.py, no hagas nada.",
            )

    inicio_corte = pd.Timestamp(corte.inicio)
    ultimo = df[d.fecha].max()
    cerrado = tipo == "pronostico" and siempre_cerrado(df[d.fecha], corte)
    if ultimo < inicio_corte and not cerrado:
        error(
            d.fecha,
            f"los datos llegan hasta {periodo_de(d, ultimo)} y el corte es {corte}",
            "La fuente todavía no carga ese período; intenta más tarde.",
        )
    if tipo == "pronostico":
        futuras = df[df[d.fecha] > inicio_corte]
        for columna in (c for c in d.conocidas_futuro if c in df):
            if not pd.api.types.is_numeric_dtype(df[columna]):
                error(columna, "está en conocidas_futuro y no es un número", "Conviértela a 0 y 1.")
            elif futuras[columna].isna().all():
                error(
                    columna,
                    f"está en conocidas_futuro, pero no trae nada después del corte {corte}",
                    "Agrega en SAS las filas de los períodos que vienen, con el objetivo vacío.",
                )
    elif (df[d.fecha] > inicio_corte).any():
        aviso(d.fecha, f"hay filas posteriores al corte {corte}; se ignoran")

    if con_objetivo:
        _validar_objetivo(d, df, tipo, corte, error, aviso)
    por_aprender = tipo == "pronostico" and con_objetivo and d.conocidas_futuro
    if por_aprender and not en_marcha and not hay_errores(h):
        _validar_conocidas(d, df, corte, aviso)
    _validar_columnas(d, df, aviso)
    # En pronóstico puede haber una fila por serie y semana aunque la venta aún no haya cargado.
    llenas = df[df[d.objetivo].notna()] if tipo == "pronostico" and d.objetivo in df else df
    _validar_huecos(d, df, llenas, tipo, corte, en_marcha, aviso)
    _validar_volumen(d, llenas, inicio_corte, aviso)
    if tipo == "pronostico" and con_objetivo and d.objetivo in df:
        _validar_total(d, llenas, inicio_corte, aviso)
    return h


def _validar_objetivo(
    d: Datos, df: pd.DataFrame, tipo: str, corte: Periodo, error: Any, aviso: Any
) -> None:
    if d.objetivo not in df:
        error(d.objetivo, "falta la columna objetivo")
        return
    y = df.loc[df[d.fecha] <= pd.Timestamp(corte.inicio), d.objetivo]
    conocidos = y.dropna()
    if conocidos.empty:
        error(d.objetivo, "no hay ningún valor conocido")
        return
    fechas = df.loc[conocidos.index, d.fecha]
    llega = periodo_de(d, fechas.max())
    # Con filas de períodos futuros la fecha sí llega al corte, y lo que falta se leería como cero.
    falta = llega < corte and df[d.fecha].max() >= pd.Timestamp(corte.inicio)
    if (
        tipo == "pronostico"
        and falta
        and not siempre_cerrado(fechas, corte)
        and not se_cerro(d, df, corte)
    ):
        error(
            d.objetivo,
            f"sólo trae valores hasta {llega} y el corte es {corte}",
            "La fuente todavía no carga ese período; intenta más tarde.",
        )
    if tipo == "clasificacion":
        valores = sorted(conocidos.unique())
        if valores not in ([0.0, 1.0], [0.0], [1.0]):
            error(d.objetivo, "en clasificación debe valer 0 o 1", "Créalo con CASE WHEN en SAS.")
        elif len(valores) == 1:
            error(d.objetivo, "todas las filas tienen el mismo valor")
        elif not 0.005 <= conocidos.mean() <= 0.995:
            aviso(d.objetivo, f"un solo valor domina ({conocidos.mean():.2%} son 1)")
        return
    if conocidos.nunique() == 1:
        error(d.objetivo, "es constante: no hay nada que aprender")
    if (conocidos < 0).any():
        aviso(
            d.objetivo,
            f"{(conocidos < 0).mean():.1%} de los valores son negativos",
            "¿Son devoluciones? Decide si se restan o se excluyen y anótalo en docs/decisiones.md.",
        )
    if tipo == "regresion" and len(y) and y.isna().mean() > 0.5:
        aviso(d.objetivo, f"{y.isna().mean():.0%} de las filas no tiene objetivo")
    fuera = pd.Series(False, index=conocidos.index)
    if d.objetivo_minimo is not None:
        fuera |= conocidos < d.objetivo_minimo
    if d.objetivo_maximo is not None:
        fuera |= conocidos > d.objetivo_maximo
    if fuera.any():
        aviso(d.objetivo, f"{fuera.mean():.1%} de los valores está fuera del rango definido")


def _validar_conocidas(d: Datos, df: pd.DataFrame, corte: Periodo, aviso: Any) -> None:
    """¿Trae la historia lo necesario para aprender de las columnas conocidas a futuro?"""
    from .pronostico import Ajustes, Panel

    comunes = ("entidad", "fecha", "objetivo", "frecuencia", "conocidas_futuro")
    ajustes = Ajustes(
        **{campo: getattr(d, campo) for campo in (*comunes, "rellenar", "vigencia")},
        inicio_semana=d.inicio_semana,
    )
    panel = Panel(df, ajustes, ultimo_con_objetivo(d, df, corte))
    # Un domingo en que siempre se cierra no trae filas, y no hacen falta.
    usadas = np.isfinite(panel.y) & panel.vigentes(np.arange(len(panel.fechas))) & panel.traen
    pasado = df[df[d.fecha] <= pd.Timestamp(corte.inicio)]
    for columna in panel.futuras:
        if pasado[columna].nunique(dropna=False) == 1:
            aviso(
                columna,
                f"vale lo mismo en todas las filas hasta el corte {corte}: el modelo no puede "
                "aprender de ella",
                "Si marca feriados u otros períodos sin ventas, también necesitan su fila, con el "
                "objetivo vacío.",
            )
        elif columna in panel.sin_saber:
            parte = float(panel.sin_saber[columna][usadas].mean())
            if parte > 0.05:
                aviso(
                    columna,
                    f"no se sabe cuánto valía en el {parte:.0%} de los períodos, porque no traen "
                    "fila; se toma el último valor conocido",
                    "Agrega en SAS una fila por cada período, con el objetivo vacío si no hubo "
                    "ventas.",
                )


def _validar_columnas(d: Datos, df: pd.DataFrame, aviso: Any) -> None:
    propias = {*d.entidad, d.fecha, d.objetivo, *d.excluir}
    vistas: dict[int, str] = {}  # huella de los valores en orden: columna
    for columna in (c for c in df.columns if c not in propias):
        serie = df[columna]
        vacios = float(sin_valor(serie).mean())
        if vacios == 1:
            aviso(columna, "viene completamente vacía")
            continue
        if vacios > 0.5:
            aviso(columna, f"{vacios:.0%} vacía")
        if serie.nunique(dropna=True) == 1 and vacios == 0:
            if columna not in d.conocidas_futuro:  # de esas ya se dijo, con qué hacer
                aviso(columna, "tiene un solo valor: no aporta")
            continue
        if pd.api.types.is_numeric_dtype(serie):
            raros = [v for v in _CENTINELAS if (serie == v).mean() > 0.001]
            if raros:
                aviso(
                    columna,
                    f"trae {raros[0]:,}, que parece un código de «sin dato»",
                    "Conviértelo a vacío en SAS o en src/variables.py.",
                )
            valores = pd.util.hash_pandas_object(serie.round(9), index=False)
            huella = hash(valores.to_numpy().tobytes())
            if huella in vistas:
                aviso(columna, f"es idéntica a '{vistas[huella]}'", "Revisa el filtro copiado.")
            vistas.setdefault(huella, columna)
        elif not pd.api.types.is_datetime64_any_dtype(serie):
            muestra = serie.dropna().astype(str)
            if muestra.str.contains(_ROTO).any():
                aviso(
                    columna,
                    "tiene acentos rotos",
                    "Define SAS_ENCODING con la codificación del servidor (latin1, cp1252, utf-8).",
                )


def _validar_huecos(
    d: Datos,
    df: pd.DataFrame,
    llenas: pd.DataFrame,
    tipo: str,
    corte: Periodo,
    en_marcha: bool,
    aviso: Callable[..., None],
) -> None:
    # Con ``rellenar: cero`` da igual que falte la fila o que venga en cero.
    en_cero = tipo == "pronostico" and d.rellenar == "cero" and d.objetivo in df
    filas = llenas[llenas[d.objetivo] != 0] if en_cero else llenas
    por_periodo = filas[filas[d.fecha] <= pd.Timestamp(corte.inicio)].groupby(d.fecha).size()
    if len(por_periodo) < 4:
        return
    periodos = rango(periodo_de(d, por_periodo.index[0]), corte)
    cuantas = por_periodo.reindex([pd.Timestamp(x.inicio) for x in periodos], fill_value=0)
    # Por día es normal que falten los domingos: sólo se dicen los que no se esperaban.
    diaria = d.frecuencia == "diaria"
    vacio = cierres(cuantas.to_numpy(), d.frecuencia) if diaria else cuantas.to_numpy() == 0
    if en_cero and vacio.any():
        visto = df[df[d.fecha] <= pd.Timestamp(corte.inicio)]
        futuras = [c for c in d.conocidas_futuro if c in df]
        vacio = vacio & ~cuantas.index.isin(
            anunciados(visto, d.fecha, futuras, cuantas.index[vacio])
        )
    if en_marcha:  # los de antes ya se dijeron al entrenar, o en una corrida anterior
        ultimos = 4 if diaria else 2
        if not diaria and vacio[:-ultimos].mean() > 0.05:
            return  # con pocos productos que se venden poco, una semana sin venta es normal
        periodos, vacio = periodos[-ultimos:], vacio[-ultimos:]
    cuales = [str(x) for x, falta in zip(periodos, vacio, strict=True) if falta]
    if not cuales:
        return
    que_hacer = "Confirma si cerraron o si falta esa carga."
    if en_cero:
        que_hacer += " Si lo normal son 10 casos o más, no cuenta como venta cero"
        que_hacer += "." if diaria else ", salvo que pase cada año."
    aviso(
        SIN_NADIE,
        f"{len(cuales)} de los {'últimos ' if en_marcha else ''}{len(periodos)} no "
        f"{'traen' if len(cuales) > 1 else 'trae'} {'movimiento' if en_cero else 'ninguna fila'} "
        f"({'..., ' if len(cuales) > 4 else ''}{', '.join(cuales[-4:])})",
        que_hacer,
    )


def _anteriores(por_periodo: pd.Series, d: Datos) -> pd.Series:
    """Los ocho valores de antes que se parecen al último: por día, del mismo día de la semana."""
    antes = por_periodo.iloc[:-1]
    if d.frecuencia == "diaria":
        antes = antes[antes.index.day_of_week == por_periodo.index[-1].day_of_week]
    return antes.iloc[-8:]


def _validar_volumen(d: Datos, df: pd.DataFrame, corte: pd.Timestamp, aviso: Any) -> None:
    por_periodo = df.loc[df[d.fecha] <= corte].groupby(d.fecha).size()
    antes = _anteriores(por_periodo, d)
    if len(antes) < 3:
        return
    normal, ultimo = float(antes.median()), int(por_periodo.iloc[-1])
    if ultimo < 0.7 * normal:
        aviso(
            "filas",
            f"el último período trae {ultimo:,} filas y lo normal son {normal:,.0f}",
            "Puede ser una carga incompleta: confírmalo antes de usarla.",
        )


def _validar_total(d: Datos, df: pd.DataFrame, corte: pd.Timestamp, aviso: Any) -> None:
    """Una semana cargada hasta el miércoles trae todas sus filas, pero con la mitad de la venta."""
    total = df.loc[df[d.fecha] <= corte].groupby(d.fecha)[d.objetivo].sum()
    if se_cerro(d, df, periodo_de(d, corte)):  # un feriado escrito como cero
        total = total[: total[total != 0].index[-1]]
    antes = _anteriores(total, d)
    normal = float(antes.median()) if len(antes) >= 4 else 0.0
    if normal > 0 and total.iloc[-1] < 0.5 * normal:
        aviso(
            d.objetivo,
            f"el último período suma {total.iloc[-1] / normal:.0%} de lo normal",
            "Puede ser una carga incompleta, o que en SAS la semana empiece otro día que en "
            "datos.inicio_semana."
            if d.frecuencia == "semanal"
            else "Puede ser una carga incompleta: confírmalo antes de usarla.",
        )


def exigir_valida(hallazgos: list[Hallazgo], que: str) -> None:
    """Lanza un error si hay hallazgos graves."""
    graves = [x for x in hallazgos if x.gravedad == "error"]
    if graves:
        detalle = "\n".join(f"  - {x.donde}: {x.mensaje}" for x in graves)
        pasos = [x.que_hacer for x in graves if x.que_hacer]
        raise ErrorDatos(
            f"La base de {que} no se puede usar:\n{detalle}", pasos[0] if pasos else ""
        )


# --- resúmenes ------------------------------------------------------------------------------


def _caso_de_cada_fila(d: Datos, df: pd.DataFrame, pronostico: bool) -> np.ndarray:
    """A qué caso pertenece cada fila, para no contar dos veces a la misma persona.

    En regresión y clasificación un caso suele ser una persona que aparece una vez por período:
    tres clientes en 24 meses son tres, no 72. En pronóstico es una serie, casi siempre un
    producto o una bodega, y cada fila cuenta.
    """
    if pronostico:
        return np.arange(len(df))
    return df.groupby(d.entidad, sort=False, dropna=False).ngroup().to_numpy()


def _alcanzan(casos: np.ndarray) -> bool:
    return len(pd.unique(casos)) >= MINIMO_GRUPO


def _visibles(valores: pd.Series, casos: np.ndarray) -> pd.Series:
    """Filas de cada valor, sólo de los que tienen detrás suficientes casos distintos."""
    pares = pd.DataFrame({"valor": valores.to_numpy(), "caso": casos}).drop_duplicates()
    distintos = pares["valor"].value_counts()
    conteo = valores.value_counts()
    return conteo[distintos.reindex(conteo.index).to_numpy() >= MINIMO_GRUPO]


def perfil(d: Datos, df: pd.DataFrame, pronostico: bool = False) -> dict[str, Any]:
    """Resumen por columna. Sólo cifras agregadas: nunca filas ni identificadores."""
    casos = _caso_de_cada_fila(d, df, pronostico)
    columnas = []
    for columna in df.columns:
        serie = df[columna]
        ficha: dict[str, Any] = {
            "columna": columna,
            "vacios": round(float(sin_valor(serie).mean()), 4),
        }
        if columna in d.entidad:
            ficha |= {"rol": "entidad", "distintos": int(serie.nunique())}
        elif columna in d.sensibles:
            ficha |= {"rol": "sensible", "nota": "no se muestra su contenido"}
        elif columna == d.fecha:
            ficha |= {
                "rol": "fecha",
                "desde": str(periodo_de(d, serie.min())) if serie.notna().any() else None,
                "hasta": str(periodo_de(d, serie.max())) if serie.notna().any() else None,
                "periodos": int(serie.nunique()),
            }
        elif pd.api.types.is_numeric_dtype(serie):
            limpio = serie.dropna()
            mostrar = _alcanzan(casos[serie.notna().to_numpy()])
            ficha |= {
                "rol": "objetivo" if columna == d.objetivo else "número",
                "ceros": round(float((limpio == 0).mean()), 4) if mostrar else None,
                "media": _redondo(limpio.mean()) if mostrar else None,
            }
            if mostrar:
                cuantiles = limpio.quantile([0.01, 0.25, 0.5, 0.75, 0.99])
                ficha |= {f"p{int(q * 100)}": _redondo(v) for q, v in cuantiles.items()}
        else:
            con_dato = ~sin_valor(serie)
            valores = texto_clave(serie[con_dato])
            grandes = _visibles(valores, casos[con_dato.to_numpy()])
            ficha |= {
                "rol": "categoría",
                "distintos": int(valores.nunique()),
                "frecuentes": {str(k): int(v) for k, v in grandes.head(8).items()},
            }
        columnas.append(ficha)
    return {
        "filas": len(df),
        "entidades": int(df[d.entidad].drop_duplicates().shape[0]),
        "columnas": columnas,
    }


def columna_por_periodo(
    d: Datos, df: pd.DataFrame, columna: str, pronostico: bool = False
) -> list[dict[str, Any]]:
    """Cómo viene una columna en cada período: es como se ve desde cuándo cambió."""
    casos = pd.Series(_caso_de_cada_fila(d, df, pronostico), index=df.index)
    numerica = pd.api.types.is_numeric_dtype(df[columna])
    lista = []
    for fecha, serie in df[columna].groupby(df[d.fecha]):
        vacia = sin_valor(serie)
        con_dato = serie[~vacia]
        ficha: dict[str, Any] = {
            "periodo": str(periodo_de(d, fecha)),
            "filas": len(serie),
            "vacios": round(float(vacia.mean()), 4),
        }
        if not numerica:
            valores = texto_clave(con_dato)
            grandes = _visibles(valores, casos[con_dato.index].to_numpy())
            ficha |= {
                "distintos": int(valores.nunique()),
                "frecuentes": {str(k): int(v) for k, v in grandes.head(5).items()},
            }
        elif _alcanzan(casos[con_dato.index].to_numpy()):
            ficha |= {
                "ceros": round(float((con_dato == 0).mean()), 4),
                "media": _redondo(con_dato.mean()),
                **{f"p{int(q * 100)}": _redondo(con_dato.quantile(q)) for q in (0.01, 0.5, 0.99)},
            }
        lista.append(ficha)
    return lista


def _redondo(valor: float) -> float | None:
    if not math.isfinite(valor):
        return None
    return float(f"{valor:.6g}")


def referencia(d: Datos, df: pd.DataFrame, pronostico: bool = False) -> dict[str, Any]:
    """Distribución de cada columna al entrenar, para detectar después si algo cambió.

    Viaja con el modelo a git: tampoco guarda valores que describan a muy pocos casos.
    """
    casos = _caso_de_cada_fila(d, df, pronostico)
    propias = {*d.entidad, d.fecha, *d.excluir, *d.sensibles}
    columnas: dict[str, Any] = {}
    por_fecha = df.groupby(d.fecha)
    for columna in (c for c in df.columns if c not in propias):
        serie = df[columna]
        ficha: dict[str, Any] = {"vacios": float(sin_valor(serie).mean())}
        if pd.api.types.is_numeric_dtype(serie):
            limpio = serie.dropna().to_numpy(dtype=float)
            if len(limpio) == 0:
                continue
            if por_fecha.ngroups > 1 and por_fecha[columna].nunique().max() <= 1:
                # Vale lo mismo para todos en cada período (mes, feriado): cambia por definición.
                columnas[columna] = ficha | {"tipo": "calendario", "partes": {}}
                continue
            if not _alcanzan(casos[serie.notna().to_numpy()]):
                columnas[columna] = ficha | {"tipo": "pocos", "partes": {}}
                continue
            bordes = np.unique(np.quantile(limpio, np.linspace(0, 1, 11)))
            if len(bordes) < 4:  # casi constante o de pocos valores: una clase por valor
                valores = np.unique(limpio)
                if len(valores) <= 10:
                    ficha |= {
                        "tipo": "valores",
                        "partes": {repr(float(v)): float((limpio == v).mean()) for v in valores},
                        "media": float(limpio.mean()),
                        "maximo": float(valores[-1]),
                    }
                    columnas[columna] = ficha
                    continue
            internos = bordes[1:-1]
            conteo = np.bincount(
                np.searchsorted(internos, limpio, side="right"), minlength=len(internos) + 1
            )
            ficha |= {
                "tipo": "número",
                "bordes": [float(b) for b in internos],
                "partes": [float(c) / len(limpio) for c in conteo],
                "media": float(limpio.mean()),
                "maximo": float(np.quantile(limpio, 0.999)),
            }
        elif pd.api.types.is_datetime64_any_dtype(serie):
            continue
        else:
            conteo = _visibles(texto_clave(serie), casos)
            comunes = conteo[conteo >= 0.001 * len(serie)].head(50)
            ficha |= {
                "tipo": "categoría",
                "partes": {str(k): float(v) / len(serie) for k, v in comunes.items()},
            }
        columnas[columna] = ficha
    por_periodo = por_fecha.size()
    normal = por_periodo.iloc[-12:].median()
    if d.frecuencia == "diaria" and len(por_periodo):
        # Semanas completas: un sábado no trae lo mismo que un lunes.
        cuatro_semanas = por_periodo.index[-1] - pd.Timedelta(days=28)
        normal = por_periodo[por_periodo.index > cuatro_semanas].mean()
    return {
        "filas": len(df),
        "filas_por_periodo": float(normal) if len(por_periodo) else 0.0,
        "columnas": columnas,
    }
