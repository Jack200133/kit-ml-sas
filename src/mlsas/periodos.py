"""Períodos de tiempo: el «corte» de cada corrida.

Un corte es el último período cerrado que se usa. Se escribe siempre igual en carpetas,
reportes y macros de SAS, y nunca se calcula con ``TODAY()`` dentro de un programa: así una
corrida se puede repetir meses después y da lo mismo.

=========  =======================  ==================
Frecuencia Etiqueta                 Compacta (macros)
=========  =======================  ==================
diaria     ``2026-01-31``           ``20260131``
semanal    ``2026-01-26`` (inicio)  ``20260126``
mensual    ``2026-01``              ``202601``
=========  =======================  ==================
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from .errores import ErrorConfiguracion, ErrorDatos

if TYPE_CHECKING:
    import pandas as pd

FRECUENCIAS = ("diaria", "semanal", "mensual")
INICIOS_SEMANA = ("lunes", "domingo")

_MESES_SAS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_ORIGEN_SAS = date(1960, 1, 1)
# Con ceros a la izquierda y nada más: «2026-1-1» sin separadores se leería como 202611.
_FECHA = r"(\d{4})[-/]?(\d{2})(?:[-/]?(\d{2}))?"


def fecha_sas(fecha: date) -> str:
    """Literal de fecha de SAS: ``date(2026, 1, 31)`` -> ``'31JAN2026'd``."""
    return f"'{fecha.day:02d}{_MESES_SAS[fecha.month - 1]}{fecha.year}'d"


def numero_sas(fecha: date) -> int:
    """Número de días desde el 1 de enero de 1960 (así guarda SAS las fechas)."""
    return (fecha - _ORIGEN_SAS).days


def _inicio_de_semana(fecha: date, inicio_semana: str) -> date:
    corrimiento = fecha.weekday() if inicio_semana == "lunes" else (fecha.weekday() + 1) % 7
    return fecha - timedelta(days=corrimiento)


@dataclass(frozen=True, order=True)
class Periodo:
    """Un día, una semana o un mes."""

    inicio: date
    frecuencia: str = "mensual"
    inicio_semana: str = "lunes"

    def __post_init__(self) -> None:
        if self.frecuencia not in FRECUENCIAS:
            raise ErrorConfiguracion(
                f"Frecuencia desconocida: {self.frecuencia!r}.",
                f"Usa una de: {', '.join(FRECUENCIAS)}.",
            )
        if self.inicio_semana not in INICIOS_SEMANA:
            raise ErrorConfiguracion(
                f"Inicio de semana desconocido: {self.inicio_semana!r}.",
                "Usa 'lunes' o 'domingo' (INTNX('WEEK') de SAS empieza en domingo; "
                "INTNX('WEEK.2'), en lunes).",
            )

    # --- construcción -----------------------------------------------------------------

    @classmethod
    def desde_fecha(
        cls, fecha: date | datetime, frecuencia: str, inicio_semana: str = "lunes"
    ) -> Periodo:
        """Período que contiene a ``fecha``."""
        if isinstance(fecha, datetime):
            fecha = fecha.date()
        if frecuencia == "mensual":
            fecha = fecha.replace(day=1)
        elif frecuencia == "semanal":
            fecha = _inicio_de_semana(fecha, inicio_semana)
        return cls(fecha, frecuencia, inicio_semana)

    @classmethod
    def desde_texto(
        cls, texto: str | int, frecuencia: str, inicio_semana: str = "lunes"
    ) -> Periodo:
        """Acepta ``2026-01``, ``202601``, ``2026-01-31``, ``20260131`` y ``2026-W05`` (ISO)."""
        limpio = str(texto).strip().upper()
        fecha: date | None = None
        try:
            if semana := re.fullmatch(r"(\d{4})-?W(\d{2})", limpio):
                fecha = date.fromisocalendar(int(semana[1]), int(semana[2]), 1)
            elif (partes := re.fullmatch(_FECHA, limpio)) and (
                partes[3] or frecuencia == "mensual"
            ):
                fecha = date(int(partes[1]), int(partes[2]), int(partes[3] or 1))
        except ValueError:
            fecha = None
        if fecha is None:
            ejemplo = "2026-01" if frecuencia == "mensual" else "2026-01-26"
            raise ErrorConfiguracion(
                f"No entiendo el corte {texto!r} para una frecuencia {frecuencia}.",
                f"Escríbelo como {ejemplo}.",
            )
        return cls.desde_fecha(fecha, frecuencia, inicio_semana)

    @classmethod
    def ultimo_cerrado(
        cls, hoy: date, frecuencia: str, espera_dias: int = 0, inicio_semana: str = "lunes"
    ) -> Periodo:
        """Último período terminado cuya fuente ya debería estar cargada.

        ``espera_dias`` es lo que tarda la fuente en estar lista después del cierre.
        """
        referencia = hoy - timedelta(days=max(0, espera_dias))
        actual = cls.desde_fecha(referencia, frecuencia, inicio_semana)
        return actual.mas(-1)

    # --- lectura ----------------------------------------------------------------------

    @property
    def fin(self) -> date:
        """Último día del período."""
        if self.frecuencia == "mensual":
            ultimo = calendar.monthrange(self.inicio.year, self.inicio.month)[1]
            return self.inicio.replace(day=ultimo)
        if self.frecuencia == "semanal":
            return self.inicio + timedelta(days=6)
        return self.inicio

    @property
    def etiqueta(self) -> str:
        """Nombre para carpetas y reportes."""
        if self.frecuencia == "mensual":
            return f"{self.inicio:%Y-%m}"
        return f"{self.inicio:%Y-%m-%d}"

    @property
    def compacta(self) -> str:
        """Nombre sin guiones, como suelen venir las columnas de corte en SAS."""
        return self.etiqueta.replace("-", "")

    @property
    def aaaamm(self) -> str:
        """Mes del último día del período, como ``202601``."""
        return f"{self.fin:%Y%m}"

    def __str__(self) -> str:
        return self.etiqueta

    # --- aritmética -------------------------------------------------------------------

    def mas(self, n: int) -> Periodo:
        """Período ``n`` posiciones después (o antes, si ``n`` es negativo)."""
        if self.frecuencia == "mensual":
            meses = self.inicio.year * 12 + (self.inicio.month - 1) + n
            inicio = date(meses // 12, meses % 12 + 1, 1)
        elif self.frecuencia == "semanal":
            inicio = self.inicio + timedelta(weeks=n)
        else:
            inicio = self.inicio + timedelta(days=n)
        return Periodo(inicio, self.frecuencia, self.inicio_semana)

    def distancia(self, otro: Periodo) -> int:
        """Períodos que hay de ``self`` a ``otro`` (positivo si ``otro`` es posterior)."""
        if self.frecuencia != otro.frecuencia:
            raise ErrorDatos("No se pueden restar períodos de frecuencias distintas.")
        if self.frecuencia == "mensual":
            return (otro.inicio.year - self.inicio.year) * 12 + (
                otro.inicio.month - self.inicio.month
            )
        dias = (otro.inicio - self.inicio).days
        return dias // 7 if self.frecuencia == "semanal" else dias


def rango(inicio: Periodo, fin: Periodo) -> list[Periodo]:
    """Todos los períodos de ``inicio`` a ``fin``, ambos incluidos."""
    return [inicio.mas(i) for i in range(inicio.distancia(fin) + 1)]


def siempre_cerrado(fechas: pd.Series, corte: Periodo) -> bool:
    """¿Los días que faltan hasta el corte son de los que nunca traen filas, como un domingo?

    Se mira ese mismo día en las cuatro semanas anteriores. Así un negocio que cierra los domingos
    puede correr el lunes. Un feriado suelto no pasa: no se distingue de una carga que no llegó.
    """
    con_filas = set(fechas.dropna().dt.date)
    if corte.frecuencia != "diaria" or not con_filas:
        return False
    ultimo = Periodo(max(con_filas), corte.frecuencia, corte.inicio_semana)
    faltan = [ultimo.mas(n).inicio for n in range(1, ultimo.distancia(corte) + 1)]
    antes = {dia - timedelta(weeks=n) for dia in faltan for n in range(1, 5)}
    return not antes & con_filas and (not antes or min(con_filas) <= min(antes))


def normalizar_fechas(serie: pd.Series, frecuencia: str, inicio_semana: str = "lunes") -> pd.Series:
    """Lleva una columna de fechas al inicio de su período (``Timestamp`` sin hora).

    Acepta fechas, texto (``2026-01-31``, ``202601``, ``20260131``) y números con forma de
    ``AAAAMM`` o ``AAAAMMDD``. Lo que no se entiende queda como ``NaT``: quien llama decide si
    eso es un error.
    """
    import pandas as pd

    if isinstance(serie.dtype, pd.PeriodDtype):
        fechas = serie.dt.start_time
    elif pd.api.types.is_datetime64_any_dtype(serie):
        fechas = serie.dt.tz_localize(None) if serie.dt.tz is not None else serie
    else:
        texto = serie.astype("string").str.strip().str.replace(r"\.0+$", "", regex=True)
        # Después del día puede venir la hora, separada por un espacio o una T.
        partes = texto.str.extract(rf"^{_FECHA}(?:[ T].*)?$")
        texto = partes[0] + partes[1] + partes[2].fillna("01")
        fechas = pd.to_datetime(texto, format="%Y%m%d", errors="coerce")

    # SAS usa 31DEC9999 para «sin fecha de fin», y pandas no la puede guardar.
    fuera = (fechas < pd.Timestamp("1700-01-01")) | (fechas > pd.Timestamp("2200-01-01"))
    fechas = fechas.mask(fuera).astype("datetime64[ns]").dt.normalize()
    if frecuencia == "mensual":
        fechas = fechas - pd.to_timedelta(fechas.dt.day - 1, unit="D")
    elif frecuencia == "semanal":
        dia = fechas.dt.day_of_week
        corrimiento = dia if inicio_semana == "lunes" else (dia + 1) % 7
        fechas = fechas - pd.to_timedelta(corrimiento, unit="D")
    return fechas.rename(serie.name)
