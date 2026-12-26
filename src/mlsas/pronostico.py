"""Pronóstico de muchas series a la vez con un solo modelo.

Cada fila de entrenamiento responde: «parado en el período *o*, sabiendo sólo lo ocurrido
hasta ahí, ¿cuánto fue *h* períodos después?». Se entrena un modelo para todas las series y
todos los horizontes, y se predice en la escala reciente de cada serie; así un producto que
vende 10,000 y otro que vende 10 aprenden uno del otro sin que el grande lo decida todo.

Todas las variables se calculan con posiciones menores o iguales a *o*. La única excepción son
las columnas de ``datos.conocidas_futuro`` (una promoción ya planificada, un feriado), que se
leen en la fecha que se pronostica.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

import numpy as np
import pandas as pd

from . import estimadores
from .datos import anunciados, cierran, cierres, numeros
from .errores import ErrorDatos, ErrorModelo
from .periodos import Periodo

TEMPORADA = {"diaria": 7, "semanal": 52, "mensual": 12}
_REZAGOS = {"diaria": 14, "semanal": 8, "mensual": 6}
_VENTANAS = {"diaria": (7, 28, 91), "semanal": (4, 13, 52), "mensual": (3, 6, 12)}
_ESCALA = {"diaria": 28, "semanal": 13, "mensual": 6}
_PASO_PANDAS = {"diaria": "D", "semanal": "7D", "mensual": "MS"}
# Con ``rellenar: nada``, cuántos períodos dice una fila que la serie sigue. Por día, una semana:
# un domingo pocas traen, y no por eso se fueron.
_DURA_UNA_FILA = {"diaria": 7, "semanal": 1, "mensual": 1}
_PARA_UN_RANGO = 20  # errores que hacen falta para decir entre cuánto y cuánto
_LAS_DEMAS = -1  # el rango de los casos de los que se vieron muy pocos: el de todos juntos
MAX_CATEGORIAS = 200
MAX_FILAS = 600_000


@dataclass
class Ajustes:
    """Lo que el modelo necesita saber del proyecto. Viaja dentro del modelo guardado."""

    entidad: list[str]
    fecha: str
    objetivo: str
    frecuencia: str
    inicio_semana: str = "lunes"
    horizonte: int = 1
    temporada: int = 52
    categoricas: list[str] = field(default_factory=list)
    conocidas_futuro: list[str] = field(default_factory=list)
    excluir: list[str] = field(default_factory=list)
    rellenar: str = "cero"
    vigencia: int | None = None
    transformacion: str = "ninguna"
    semilla: int = 42


class Panel:
    """La tabla puesta como matriz: una fila por serie y una columna por período."""

    def __init__(self, df: pd.DataFrame, a: Ajustes, ultimo: Periodo):
        """``ultimo`` es el último período ya ocurrido: después sólo hay datos planificados."""
        self.a = a
        self.ultimo = ultimo
        grupos = df.groupby(a.entidad, sort=True, observed=True, dropna=False)
        serie = grupos.ngroup().to_numpy()
        self.entidades = (
            df[a.entidad].drop_duplicates().sort_values(a.entidad).reset_index(drop=True)
        )
        primero = df[a.fecha].min()
        fin = max(df[a.fecha].max(), pd.Timestamp(ultimo.mas(a.horizonte).inicio))
        self.fechas = pd.date_range(primero, fin, freq=_PASO_PANDAS[a.frecuencia])
        tiempo = self.fechas.get_indexer(df[a.fecha])
        if (tiempo < 0).any():
            raise ErrorModelo(
                "Hay fechas que no caen al inicio de un período; usa datos.normalizar."
            )
        self.con_filas = int(tiempo.max())
        self.o_ultimo = int(self.fechas.get_indexer([pd.Timestamp(ultimo.inicio)])[0])
        if self.o_ultimo < 0:
            raise ErrorModelo(f"No hay datos hasta el corte {ultimo}.")

        forma = (len(self.entidades), len(self.fechas))

        def matriz(columna: str) -> np.ndarray:
            m = np.full(forma, np.nan)
            m[serie, tiempo] = df[columna].to_numpy(dtype=float, na_value=np.nan)
            return m

        con_fila = np.zeros(forma, dtype=bool)
        con_fila[serie, tiempo] = True
        self.y = matriz(a.objetivo) if a.objetivo in df else np.full(forma, np.nan)
        self.y[:, self.o_ultimo + 1 :] = np.nan
        observado = np.isfinite(self.y)
        self.inicio = np.where(observado.any(axis=1), observado.argmax(axis=1), forma[1])
        self.cerrado = np.zeros(forma[1], dtype=bool)
        if a.rellenar == "cero":
            posicion = np.arange(forma[1])
            hueco = ~observado & (posicion >= self.inicio[:, None]) & (posicion <= self.o_ultimo)
            self.y[hueco] = 0.0
            # Un feriado en que todo cerró no es demanda cero: el modelo creería que así será el
            # mismo día de la semana siguiente.
            movidas = (np.isfinite(self.y) & (self.y != 0)).sum(axis=0)[: self.o_ultimo + 1]
            self.cerrado[: self.o_ultimo + 1] = cierres(movidas, a.frecuencia)
            self.y[:, self.cerrado] = np.nan
        self.siguen: np.ndarray | None = None
        if a.vigencia:
            self.siguen = _hace_poco(np.isfinite(self.y) & (self.y != 0), a.vigencia)
        elif a.rellenar == "nada":
            # Un período en que nadie trajo filas no dice quién se fue: se mira el anterior.
            hay = np.where(con_fila.any(axis=0), np.arange(forma[1]), 0)
            recientes = _hace_poco(con_fila, _DURA_UNA_FILA[a.frecuencia])
            self.siguen = recientes[:, np.maximum.accumulate(hay)]

        propias = {*a.entidad, a.fecha, a.objetivo, *a.excluir, *a.categoricas}
        numericas = [
            c for c in df.columns if c not in propias and pd.api.types.is_numeric_dtype(df[c])
        ]
        self.futuras = {c: matriz(c) for c in a.conocidas_futuro if c in numericas}
        self.pasadas = {c: matriz(c) for c in numericas if c not in self.futuras}
        self.traen = con_fila.any(axis=0)  # los períodos en que alguna serie trae fila
        visto = df[df[a.fecha] <= pd.Timestamp(ultimo.inicio)]
        self.anunciado = self.fechas.isin(
            anunciados(visto, a.fecha, self.futuras, self.fechas[self.cerrado])
        )
        # Períodos por venir en que no abre nadie: el modelo da casi cero y se entrega cero.
        self.cierra = np.zeros(forma[1], dtype=bool)
        if a.rellenar == "cero" and a.objetivo in df:
            self.cierra = cierran(a, df, self.fechas, pd.Timestamp(ultimo.inicio))
        self.sin_saber: dict[str, np.ndarray] = {}
        if a.rellenar == "cero" and self.futuras:
            grupos = self._grupos()
            for c, m in self.futuras.items():
                self.sin_saber[c] = _completar(m, con_fila, grupos)
        for m in self.pasadas.values():
            m[:, self.o_ultimo + 1 :] = np.nan

        # Categorías: la última conocida de cada serie, sin mirar después del corte.
        self.categorias: dict[str, np.ndarray] = {}
        for c in [*a.entidad, *a.categoricas]:
            if c in a.entidad:
                self.categorias[c] = self.entidades[c].astype(str).to_numpy(dtype=object)
            elif c in df:
                ultima = (
                    visto.sort_values(a.fecha)
                    .groupby(a.entidad, sort=True, observed=True)[c]
                    .last()
                )
                clave = (
                    pd.MultiIndex.from_frame(self.entidades)
                    if len(a.entidad) > 1
                    else (pd.Index(self.entidades[a.entidad[0]]))
                )
                self.categorias[c] = ultima.reindex(clave).astype("string").to_numpy(dtype=object)

    @property
    def series(self) -> int:
        return len(self.entidades)

    def _grupos(self) -> list[np.ndarray]:
        """Grupo de cada serie según las partes de su llave, del más general al más fino."""
        columnas = self.a.entidad
        partes = [list(p) for n in range(1, len(columnas)) for p in combinations(columnas, n)]
        return [
            np.zeros(self.series, dtype=int),
            *(self.entidades.groupby(p, dropna=False).ngroup().to_numpy() for p in partes),
        ]

    def vigentes(self, origenes: np.ndarray | int) -> np.ndarray:
        """Qué series se pronostican desde cada origen (series × orígenes).

        Hace falta haber visto la serie alguna vez. Con ``vigencia``, además, que se haya movido
        hace poco; con ``rellenar: nada``, que siga trayendo su fila, aunque el objetivo venga
        vacío. Pronosticar a las demás sería inventarle compras a quien se fue hace un año.
        """
        origenes = np.atleast_1d(origenes)
        vistas = origenes >= self.inicio[:, None]
        return vistas if self.siguen is None else vistas & self.siguen[:, origenes]

    def ocurrido(self) -> np.ndarray:
        """El objetivo con que se entrena y se mide.

        Un cierre general no enseña nada ni se le reprocha a nadie, salvo que una columna conocida
        a futuro lo anuncie: así el modelo aprende que en el próximo feriado no se vende, y se le
        puede pedir. ``y`` lo deja vacío siempre, para que no pase por historia.
        """
        if not self.anunciado.any():
            return self.y
        y = self.y.copy()
        y[(np.arange(y.shape[1]) >= self.inicio[:, None]) & self.anunciado] = 0.0
        return y

    def observado(self) -> pd.DataFrame:
        """Lo que ocurrió, en filas: entidad, fecha y ``real``, con los ceros ya rellenados."""
        y = self.ocurrido()
        serie, tiempo = np.nonzero(np.isfinite(y))
        salida = self.entidades.iloc[serie].reset_index(drop=True)
        salida[self.a.fecha] = self.fechas[tiempo]
        salida["real"] = y[serie, tiempo]
        return salida


def _completar(m: np.ndarray, con_fila: np.ndarray, grupos: list[np.ndarray]) -> np.ndarray:
    """Pone en ``m``, una columna conocida a futuro, su valor donde la serie no trae fila.

    Con ``rellenar: cero`` esa fila que falta es una venta en cero, y un vacío ahí delataría la
    respuesta: el error medido saldría muy bajo y después se pronosticaría de más, porque a los
    períodos que vienen no les falta ninguna. Se copia de otra serie del mismo período si la
    columna vale igual para todas (un feriado) o para su grupo (la promoción de un producto en
    cada bodega). Si no, vale lo último que se supo. Devuelve dónde hubo que suponerlo.
    """
    falta = ~con_fila
    valor = np.where(con_fila & np.isnan(m), -np.inf, m)  # en una fila, venir vacía es un dato
    for grupo in grupos:
        orden = np.argsort(grupo, kind="stable")
        inicios = np.flatnonzero(np.diff(grupo[orden], prepend=-1))
        bajo = np.fmin.reduceat(valor[orden], inicios, axis=0)
        alto = np.fmax.reduceat(valor[orden], inicios, axis=0)
        with np.errstate(invalid="ignore"):
            igual = (bajo == alto) | (alto - bajo <= 1e-9 * np.abs(alto)) | np.isnan(bajo)
        if igual.all():
            valor = np.where(falta, bajo[grupo], valor)
            break
    sin_saber = np.isnan(valor)
    ultima = np.maximum.accumulate(np.where(sin_saber, -1, np.arange(m.shape[1])), axis=1)
    anterior = np.take_along_axis(valor, np.maximum(ultima, 0), axis=1)
    valor = np.where(sin_saber & (ultima >= 0), anterior, valor)
    m[:] = np.where(np.isneginf(valor), np.nan, valor)
    return sin_saber


def _hace_poco(m: np.ndarray, ventana: int) -> np.ndarray:
    """Dónde hay al menos un verdadero en los últimos ``ventana`` períodos, ése incluido."""
    cuenta = np.cumsum(m, axis=1, dtype=np.int32)
    cuenta[:, ventana:] = cuenta[:, ventana:] - cuenta[:, :-ventana].copy()
    return cuenta > 0


def _media_movil(m: np.ndarray, ventana: int) -> np.ndarray:
    """Media de los últimos ``ventana`` valores en cada posición, sin contar vacíos."""
    valido = np.isfinite(m)
    suma = np.cumsum(np.where(valido, m, 0.0), axis=1)
    cuenta = np.cumsum(valido, axis=1).astype(float)
    if ventana < m.shape[1]:
        suma[:, ventana:] = suma[:, ventana:] - suma[:, :-ventana].copy()
        cuenta[:, ventana:] = cuenta[:, ventana:] - cuenta[:, :-ventana].copy()
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(cuenta > 0, suma / cuenta, np.nan)


def _tomar(m: np.ndarray, posiciones: np.ndarray) -> np.ndarray:
    """Columnas de ``m`` en ``posiciones``; vacío donde la posición cae antes del inicio."""
    dentro = (posiciones >= 0) & (posiciones < m.shape[1])
    salida = m[:, np.where(dentro, posiciones, 0)]
    return np.where(dentro, salida, np.nan)


class _Variables:
    """Calcula las variables de un panel para cualquier combinación de origen y horizonte."""

    def __init__(self, panel: Panel):
        self.p = panel
        a = panel.a
        self.temporada = a.temporada
        y = panel.y
        self.medias = {w: _media_movil(y, w) for w in _VENTANAS[a.frecuencia]}
        larga = _VENTANAS[a.frecuencia][1]
        cuadrado = _media_movil(y**2, larga)
        with np.errstate(invalid="ignore"):
            self.desviacion = np.sqrt(np.maximum(0, cuadrado - self.medias[larga] ** 2))
        self.ceros = _media_movil(np.where(np.isfinite(y), (y == 0).astype(float), np.nan), larga)

        absoluto = np.abs(y)
        tipica = np.nanmean(absoluto) if np.isfinite(absoluto).any() else 1.0
        piso = max(1e-9, 0.05 * float(tipica))
        corta = _media_movil(absoluto, _ESCALA[a.frecuencia])
        anual = _media_movil(absoluto, _VENTANAS[a.frecuencia][2])
        with np.errstate(invalid="ignore"):
            self.escala = np.fmax(np.fmax(corta, 0.3 * anual), piso)

        posicion = np.where(np.isfinite(y) & (y != 0), np.arange(y.shape[1]), -1)
        self.ultima = np.maximum.accumulate(posicion, axis=1)
        self.medias_pasadas = {c: _media_movil(m, larga) for c, m in panel.pasadas.items()}
        self.medias_futuras = {c: _media_movil(m, larga) for c, m in panel.futuras.items()}

    def _calendario(self, posiciones: np.ndarray) -> dict[str, np.ndarray]:
        fechas = self.p.fechas[posiciones]
        frecuencia = self.p.a.frecuencia
        if frecuencia == "semanal":
            fechas = fechas + pd.Timedelta(days=3)  # el jueves decide a qué año y mes pertenece
        dia = fechas.day_of_year.to_numpy(dtype=float)
        salida = {
            "mes": fechas.month.to_numpy(dtype=float),
            "anual_sen": np.sin(2 * math.pi * dia / 365.25),
            "anual_cos": np.cos(2 * math.pi * dia / 365.25),
        }
        if frecuencia == "diaria":
            salida["dia_semana"] = fechas.day_of_week.to_numpy(dtype=float)
            salida["dia_mes"] = fechas.day.to_numpy(dtype=float)
        elif frecuencia == "semanal":
            salida["semana_del_mes"] = np.ceil(fechas.day.to_numpy(dtype=float) / 7)
        return salida

    def tabla(self, origenes: np.ndarray, h: int) -> dict[str, np.ndarray]:
        """Variables para predecir ``h`` períodos después de cada origen.

        Cada valor es una matriz (series × orígenes).
        """
        p, a = self.p, self.p.a
        destino = origenes + h
        forma = (p.series, len(origenes))
        escala = self.escala[:, origenes]
        v: dict[str, np.ndarray] = {"horizonte": np.full(forma, float(h))}

        for k in range(_REZAGOS[a.frecuencia]):
            v[f"rezago_{k}"] = _tomar(p.y, origenes - k) / escala
        for w, media in self.medias.items():
            v[f"media_{w}"] = media[:, origenes] / escala
        v["desviacion"] = self.desviacion[:, origenes] / escala
        v["ceros"] = self.ceros[:, origenes]
        v["sin_movimiento"] = np.minimum(origenes - self.ultima[:, origenes], 2 * self.temporada)
        v["antiguedad"] = np.clip(origenes - p.inicio[:, None], 0, 2 * self.temporada)
        v["nivel"] = np.log1p(escala)

        # La misma época del ciclo anterior, y cuánto se alejó entonces de su nivel normal.
        ciclos = math.ceil(h / self.temporada)
        for n in (0, 1):
            atras = self.temporada * (ciclos + n)
            misma = _tomar(p.y, destino - atras)
            nivel = _tomar(self.medias[_VENTANAS[a.frecuencia][1]], origenes - atras)
            sufijo = "" if n == 0 else "_2"
            v[f"estacional{sufijo}"] = misma / escala
            with np.errstate(invalid="ignore", divide="ignore"):
                v[f"estacional_indice{sufijo}"] = np.where(nivel > 0, misma / nivel, np.nan)
        vecinos = np.stack([_tomar(p.y, destino - self.temporada * ciclos + d) for d in (-1, 0, 1)])
        futuro = destino - self.temporada * ciclos + 1 > origenes
        vecinos[2][:, futuro] = np.nan
        cuenta = np.isfinite(vecinos).sum(axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            suave = np.where(cuenta > 0, np.nansum(vecinos, axis=0) / cuenta, np.nan)
        v["estacional_suave"] = suave / escala

        for nombre, valor in self._calendario(destino).items():
            v[nombre] = np.broadcast_to(valor, forma)
        for c, m in p.pasadas.items():
            actual = m[:, origenes]
            v[f"{c}__origen"] = actual
            with np.errstate(invalid="ignore", divide="ignore"):
                media = self.medias_pasadas[c][:, origenes]
                v[f"{c}__relativo"] = np.where(media != 0, actual / media, np.nan)
        for c, m in p.futuras.items():
            actual = _tomar(m, destino)
            v[f"{c}__destino"] = actual
            media = self.medias_futuras[c][:, origenes]
            v[f"{c}__diferencia"] = actual - media
        return v


GRUPOS = {
    "rezago": "Historia reciente",
    "media": "Historia reciente",
    "desviacion": "Historia reciente",
    "ceros": "Historia reciente",
    "sin_movimiento": "Historia reciente",
    "antiguedad": "Antigüedad de la serie",
    "nivel": "Tamaño de la serie",
    "estacional": "Misma época del ciclo anterior",
    "mes": "Calendario",
    "anual": "Calendario",
    "dia": "Calendario",
    "semana": "Calendario",
    "horizonte": "Qué tan lejos se pronostica",
}


def grupo_de(variable: str) -> str:
    """Nombre entendible del grupo al que pertenece una variable."""
    if "__" in variable:
        return variable.split("__")[0]
    if variable in GRUPOS:
        return GRUPOS[variable]
    return GRUPOS.get(variable.split("_")[0], variable)


class Pronosticador:
    """Un candidato (``hgb``, ``lightgbm`` o ``lineal``) listo para ajustar y predecir."""

    def __init__(self, a: Ajustes, algoritmo: str, parametros: dict[str, Any] | None = None):
        self.a = a
        self.algoritmo = algoritmo
        self.parametros = dict(parametros or {})
        self.codigos: dict[str, dict[str, int]] = {}
        self.nombres: list[str] = []
        self.estimador: Any = None
        self.no_negativo = True
        self.bandas: dict[int, tuple[float, float]] = {}
        self.filas = 0

    # --- matriz -----------------------------------------------------------------------

    def _aprender_categorias(self, panel: Panel) -> None:
        self.codigos = {}
        # Las series que aparecen después del corte todavía no se conocen.
        conocidas = panel.inicio <= panel.o_ultimo
        for c, todas in panel.categorias.items():
            valores = todas[conocidas]
            unicos = sorted({str(x) for x in valores if x is not None and not pd.isna(x)})
            if 1 < len(unicos) <= MAX_CATEGORIAS:
                self.codigos[c] = {u: i for i, u in enumerate(unicos)}

    def _matriz(self, v: dict[str, np.ndarray], panel: Panel) -> tuple[np.ndarray, list[str]]:
        nombres = list(v)
        columnas = [np.asarray(v[n], dtype=float).ravel() for n in nombres]
        origenes = next(iter(v.values())).shape[1]
        for c, mapa in self.codigos.items():
            valores = panel.categorias.get(c)
            codigos = np.array(
                [mapa.get(str(x), np.nan) for x in valores]
                if valores is not None
                else [np.nan] * panel.series,
                dtype=float,
            )
            columnas.append(np.repeat(codigos, origenes))
            nombres.append(f"{c}__categoria")
        return np.column_stack(columnas), nombres

    def _matriz_al_predecir(self, v: dict[str, np.ndarray], panel: Panel) -> np.ndarray:
        """Las mismas columnas del entrenamiento y en el mismo orden, venga como venga la base."""
        faltan = [
            n
            for n in self.nombres
            if n not in v and n.removesuffix("__categoria") not in panel.categorias
        ]
        if faltan:
            columnas = dict.fromkeys(n.split("__")[0] for n in faltan)
            raise ErrorDatos(
                f"Faltan columnas que el modelo necesita: {', '.join(columnas)}.",
                "No vienen, o dejaron de ser números, desde que se entrenó. "
                "No se rellenan solas a propósito.",
            )
        return self._matriz({n: v[n] for n in self.nombres if n in v}, panel)[0]

    def _codificar(self, y: np.ndarray, escala: np.ndarray) -> np.ndarray:
        if self.a.transformacion == "log1p":
            return np.log1p(np.maximum(y, 0)) - np.log1p(escala)
        return y / escala

    def _decodificar(self, r: np.ndarray, escala: np.ndarray) -> np.ndarray:
        if self.a.transformacion == "log1p":
            return np.expm1(r + np.log1p(escala))
        return r * escala

    # --- ajuste -----------------------------------------------------------------------

    def ajustar(self, panel: Panel) -> Pronosticador:
        """Entrena con lo ocurrido hasta ``panel.ultimo`` y nada más."""
        variables = _Variables(panel)
        self._aprender_categorias(panel)
        ocurrido = panel.ocurrido()
        tope = panel.o_ultimo
        disponibles = [
            (o, h) for h in range(1, self.a.horizonte + 1) for o in range(1, tope - h + 1)
        ]
        if not disponibles:
            raise ErrorModelo("No hay suficientes períodos para entrenar.")
        conocidas = max(1, int((panel.inicio <= tope).sum()))
        fraccion = min(1.0, MAX_FILAS / (conocidas * len(disponibles)))
        azar = np.random.default_rng(self.a.semilla)

        bloques, objetivos, pesos = [], [], []
        for h in range(1, self.a.horizonte + 1):
            for inicio in range(1, tope - h + 1, 64):
                origenes = np.arange(inicio, min(inicio + 64, tope - h + 1))
                real = ocurrido[:, origenes + h].ravel()
                escala = variables.escala[:, origenes].ravel()
                usar = np.isfinite(real) & panel.vigentes(origenes).ravel()
                if fraccion < 1:
                    usar[usar] = azar.random(int(usar.sum())) < fraccion
                if not usar.any():
                    continue
                X, self.nombres = self._matriz(variables.tabla(origenes, h), panel)
                bloques.append(X[usar])
                objetivos.append(self._codificar(real[usar], escala[usar]))
                pesos.append(escala[usar])
        if not bloques:
            raise ErrorModelo("Ninguna serie tiene historia suficiente para entrenar.")
        X = np.vstack(bloques)
        r = np.concatenate(objetivos)
        del bloques
        w = np.concatenate(pesos) if self.a.transformacion == "ninguna" else np.ones(len(r))
        w = w / w.mean()
        self.filas = len(r)
        conocidos = panel.y[np.isfinite(panel.y)]
        self.no_negativo = bool((conocidos >= 0).all())
        if self.a.transformacion == "log1p" and not self.no_negativo:
            raise ErrorModelo(*estimadores.LOG_CON_NEGATIVOS)
        categorica = [n.endswith("__categoria") for n in self.nombres]
        self.estimador = estimadores.crear(
            self.algoritmo, categorica, self.a.semilla, parametros=self.parametros
        )
        self.estimador.fit(X, r, w)
        return self

    # --- uso --------------------------------------------------------------------------

    def _exigir_ajustado(self) -> None:
        if self.estimador is None:
            raise ErrorModelo("El modelo todavía no se ha entrenado.")

    def _exigir_planificado(self, panel: Panel) -> None:
        """Las columnas conocidas a futuro deben venir hasta el último período que se pronostica."""
        fin = panel.o_ultimo + self.a.horizonte
        # Por día es normal que no haya filas en un fin de semana o un feriado.
        if panel.futuras and panel.con_filas < fin and self.a.frecuencia != "diaria":
            raise ErrorDatos(
                f"Se pronostica hasta {panel.fechas[fin]:%Y-%m-%d} con {', '.join(panel.futuras)}, "
                f"pero la base sólo llega a {panel.fechas[panel.con_filas]:%Y-%m-%d}.",
                f"Agrega en SAS las filas de los {self.a.horizonte} períodos que siguen al corte, "
                "con el objetivo vacío.",
            )

    def predecir(self, panel: Panel) -> pd.DataFrame:
        """Pronóstico desde ``panel.ultimo`` para todos los horizontes."""
        self._exigir_ajustado()
        self._exigir_planificado(panel)
        variables = _Variables(panel)
        origen = np.array([panel.o_ultimo])
        escala = variables.escala[:, panel.o_ultimo]
        partes = []
        for h in range(1, self.a.horizonte + 1):
            X = self._matriz_al_predecir(variables.tabla(origen, h), panel)
            y = self._decodificar(self.estimador.predict(X), escala)
            abre = 0.0 if panel.cierra[panel.o_ultimo + h] else 1.0
            parte = panel.entidades.copy()
            parte[self.a.fecha] = panel.fechas[panel.o_ultimo + h]
            parte["horizonte"] = h
            parte["prediccion"] = abre * (np.maximum(y, 0) if self.no_negativo else y)
            parte["escala"] = abre * escala  # sin escala, su rango probable también es cero
            parte["vigente"] = panel.vigentes(panel.o_ultimo)[:, 0]
            partes.append(parte)
        salida = pd.concat(partes, ignore_index=True)
        return self._con_bandas(salida)

    def _franja(self, df: pd.DataFrame) -> pd.Series:
        """Con cuáles se compara cada pronóstico para saber cuánto puede fallar.

        Por día no basta el horizonte: los cortes van de semana en semana, así que al validar
        «mañana» fue siempre el mismo día, quizá un domingo cerrado en que no se falla nunca.
        """
        if self.a.frecuencia != "diaria":
            return df["horizonte"]
        semanas = (df["horizonte"] - 1) // 7
        return semanas * 7 + df[self.a.fecha].dt.day_of_week

    def _con_bandas(self, df: pd.DataFrame) -> pd.DataFrame:
        if not self.bandas:
            return df
        franja, resto = self._franja(df), self.bandas.get(_LAS_DEMAS, (0.0, 0.0))
        abajo = franja.map(lambda x: self.bandas.get(x, resto)[0])
        arriba = franja.map(lambda x: self.bandas.get(x, resto)[1])
        df["bajo"] = np.minimum(df["prediccion"], df["prediccion"] + abajo * df["escala"])
        df["alto"] = np.maximum(df["prediccion"], df["prediccion"] + arriba * df["escala"])
        if self.no_negativo:
            df["bajo"] = df["bajo"].clip(lower=0)
        return df

    def aprender_bandas(self, evaluado: pd.DataFrame, cobertura: float = 0.80) -> None:
        """Rango probable, medido con los errores que el modelo tuvo en validación."""
        self.bandas = {}
        cola = (1 - cobertura) / 2

        def rango(errores: pd.Series) -> tuple[float, float]:
            return float(errores.quantile(cola)), float(errores.quantile(1 - cola))

        abre = evaluado[evaluado["escala"] > 0]
        relativo = ((abre["real"] - abre["prediccion"]) / abre["escala"]).dropna()
        if len(relativo) < _PARA_UN_RANGO:
            return
        for franja, grupo in relativo.groupby(self._franja(evaluado)):
            if len(grupo) >= _PARA_UN_RANGO:
                self.bandas[int(franja)] = rango(grupo)
        self.bandas[_LAS_DEMAS] = rango(relativo)

    def importancia(self, panel: Panel, real: np.ndarray) -> dict[str, float]:
        """Cuánto empeora el error si se desordena cada grupo de variables.

        ``real`` es una matriz (series × horizontes) con lo que ocurrió después del corte.
        """
        self._exigir_ajustado()
        variables = _Variables(panel)
        origen = np.array([panel.o_ultimo])
        escala = variables.escala[:, panel.o_ultimo]
        matrices = [
            self._matriz_al_predecir(variables.tabla(origen, h), panel)
            for h in range(1, self.a.horizonte + 1)
        ]
        X = np.vstack(matrices)
        y = real.T.ravel()
        escalas = np.tile(escala, self.a.horizonte)
        usar = np.isfinite(y)
        X, y, escalas = X[usar], y[usar], escalas[usar]
        total = np.abs(y).sum()
        if len(y) < 2 or total == 0:
            return {}

        def error(matriz: np.ndarray) -> float:
            pred = self._decodificar(self.estimador.predict(matriz), escalas)
            return float(np.abs(pred - y).sum() / total)

        base = error(X)
        azar = np.random.default_rng(self.a.semilla)
        grupos: dict[str, list[int]] = {}
        for i, nombre in enumerate(self.nombres):
            grupos.setdefault(grupo_de(nombre), []).append(i)
        salida = {}
        for grupo, columnas in grupos.items():
            perdidas = []
            for _ in range(3):
                movida = X.copy()
                movida[:, columnas] = X[azar.permutation(len(X))][:, columnas]
                perdidas.append(error(movida) - base)
            salida[grupo] = float(np.mean(perdidas))
        return dict(sorted(salida.items(), key=lambda kv: -kv[1]))


# --- línea base -----------------------------------------------------------------------------


def linea_base(
    panel: Panel,
    metodo: str,
    ventana: int = 4,
    planificada: pd.DataFrame | None = None,
    columna: str = "",
) -> pd.DataFrame:
    """Lo que se pronosticaría sin modelo, con el formato de :meth:`Pronosticador.predecir`."""
    a, o = panel.a, panel.o_ultimo
    if metodo == "columna" and planificada is None:
        raise ErrorModelo("La línea base «columna» necesita la tabla con esa columna.")
    media = _media_movil(panel.y, max(1, ventana))[:, o]
    ultimo_valor = _media_movil(panel.y, 1)[:, o]
    escala = _Variables(panel).escala[:, o]
    partes = []
    for h in range(1, a.horizonte + 1):
        if metodo == "ultimo":
            valor = ultimo_valor
        elif metodo == "media_movil":
            valor = media
        elif metodo == "estacional":
            atras = a.temporada * math.ceil(h / a.temporada)
            valor = _tomar(panel.y, np.array([o + h - atras]))[:, 0]
        else:
            valor = np.full(panel.series, np.nan)
        # Una serie más nueva que el ciclo no tiene «año pasado»: se usa su promedio reciente.
        valor = np.where(np.isfinite(valor), valor, media)
        parte = panel.entidades.copy()
        parte[a.fecha] = panel.fechas[o + h]
        parte["horizonte"] = h
        parte["prediccion"] = np.where(np.isfinite(valor), valor, 0.0)
        parte["escala"] = escala
        parte["vigente"] = panel.vigentes(o)[:, 0]
        partes.append(parte)
    salida = pd.concat(partes, ignore_index=True)
    if metodo == "columna" and planificada is not None:
        llave = [*a.entidad, a.fecha]
        propia = planificada[[*llave, columna]].rename(columns={columna: "__plan"})
        propia["__plan"] = numeros(planificada[columna])
        salida = salida.merge(propia, on=llave, how="left")
        propia = salida.pop("__plan")
        # Donde falta queda el promedio reciente: se mide en los mismos casos que el modelo.
        salida["sin_dato"] = propia.isna()
        salida["prediccion"] = propia.fillna(salida["prediccion"])
    return salida


def error_ingenuo(panel: Panel) -> float:
    """Error promedio de repetir el ciclo anterior dentro de la historia (para el MASE)."""
    y = panel.y[:, : panel.o_ultimo + 1]
    atras = panel.a.temporada if y.shape[1] > panel.a.temporada + 4 else 1
    diferencia = np.abs(y[:, atras:] - y[:, :-atras])
    return float(np.nanmean(diferencia)) if np.isfinite(diferencia).any() else math.nan
