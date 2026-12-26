"""La tabla base: leerla, normalizarla, revisarla y resumirla sin mostrar filas.

Todo pasa por :func:`normalizar`, tanto al entrenar como al predecir. Así un código que llega
como ``1`` en una extracción y como ``1.0`` en la siguiente sigue siendo la misma categoría.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import Datos, Proyecto
from .errores import DatosNoListos, ErrorDatos
from .periodos import Periodo, normalizar_fechas
from .salida import Hallazgo

SIN_DATO = "(sin dato)"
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
    texto = serie.astype("string").str.strip()
    texto = texto.str.replace(r"^(-?\d+)\.0+$", r"\1", regex=True)
    return texto.mask(texto.isna() | (texto == ""), SIN_DATO).astype(object)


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
    columnas_modelo: list[str] | None = None,
) -> list[Hallazgo]:
    """Problemas de la base ya normalizada. Los errores impiden entrenar o predecir."""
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
    for columna in [*d.categoricas, *d.conocidas_futuro, *(columnas_modelo or [])]:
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
    if ultimo < inicio_corte:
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
    _validar_columnas(d, df, aviso)
    # En pronóstico puede haber una fila por serie y semana aunque la venta aún no haya cargado.
    llenas = df[df[d.objetivo].notna()] if tipo == "pronostico" and d.objetivo in df else df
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
    llega = periodo_de(d, df.loc[conocidos.index, d.fecha].max())
    # Con filas de períodos futuros la fecha sí llega al corte, y lo que falta se leería como cero.
    if tipo == "pronostico" and llega < corte and df[d.fecha].max() >= pd.Timestamp(corte.inicio):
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


def _validar_columnas(d: Datos, df: pd.DataFrame, aviso: Any) -> None:
    propias = {*d.entidad, d.fecha, d.objetivo, *d.excluir}
    vistas: dict[int, str] = {}  # huella de los valores en orden: columna
    for columna in (c for c in df.columns if c not in propias):
        serie = df[columna]
        vacios = float(serie.isna().mean())
        if vacios == 1:
            aviso(columna, "viene completamente vacía")
            continue
        if vacios > 0.5:
            aviso(columna, f"{vacios:.0%} vacía")
        if serie.nunique(dropna=True) == 1 and vacios == 0:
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


def _validar_volumen(d: Datos, df: pd.DataFrame, corte: pd.Timestamp, aviso: Any) -> None:
    por_periodo = df.loc[df[d.fecha] <= corte].groupby(d.fecha).size()
    if len(por_periodo) < 4:
        return
    esperados = periodo_de(d, por_periodo.index[0]).distancia(periodo_de(d, corte)) + 1
    faltan = esperados - len(por_periodo)
    if faltan > 0 and d.frecuencia != "diaria":  # por día es normal: fines de semana y feriados
        aviso(
            "filas",
            f"{faltan} de los {esperados} períodos no traen ninguna fila",
            "Confirma si de verdad no hubo movimiento o si falta esa carga.",
        )
    normal = float(por_periodo.iloc[-9:-1].median())
    ultimo = int(por_periodo.iloc[-1])
    if normal and ultimo < 0.7 * normal:
        aviso(
            "filas",
            f"el último período trae {ultimo:,} filas y lo normal son {normal:,.0f}",
            "Puede ser una carga incompleta: confírmalo antes de usarla.",
        )


def _validar_total(d: Datos, df: pd.DataFrame, corte: pd.Timestamp, aviso: Any) -> None:
    """Una semana cargada hasta el miércoles trae todas sus filas, pero con la mitad de la venta."""
    total = df.loc[df[d.fecha] <= corte].groupby(d.fecha)[d.objetivo].sum()
    normal = float(total.iloc[-9:-1].median()) if len(total) >= 5 else 0.0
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
            "vacios": round(float(serie.isna().mean()), 4),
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
            grandes = _visibles(texto_clave(serie), casos)
            ficha |= {
                "rol": "categoría",
                "distintos": int(serie.nunique()),
                "frecuentes": {str(k): int(v) for k, v in grandes.head(8).items()},
            }
        columnas.append(ficha)
    return {
        "filas": len(df),
        "entidades": int(df[d.entidad].drop_duplicates().shape[0]),
        "columnas": columnas,
    }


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
        ficha: dict[str, Any] = {"vacios": float(serie.isna().mean())}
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
    return {
        "filas": len(df),
        "filas_por_periodo": float(por_periodo.iloc[-12:].median()) if len(por_periodo) else 0.0,
        "columnas": columnas,
    }
