"""Impresión en consola pensada para dos lectores: una persona y un agente.

- Texto corto, sin colores, en UTF-8 (la consola clásica de Windows usa cp1252 y rompería los
  acentos o detendría el proceso con ``UnicodeEncodeError``).
- Con ``--json`` sólo se imprime un objeto JSON, para que otro programa lo lea.
- Nunca se imprimen filas de datos: sólo conteos, nombres de columnas y agregados.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, is_dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any


@dataclass
class Hallazgo:
    """Resultado de una revisión: algo que corregir (``error``) o que mirar (``aviso``)."""

    gravedad: str  # "error" | "aviso" | "ok"
    donde: str
    mensaje: str
    que_hacer: str = ""

    def __str__(self) -> str:
        marca = {"error": "ERROR", "aviso": "AVISO", "ok": "OK"}.get(self.gravedad, "NOTA")
        texto = f"[{marca}] {self.donde}: {self.mensaje}"
        return f"{texto}\n        Qué hacer: {self.que_hacer}" if self.que_hacer else texto


def hay_errores(hallazgos: Iterable[Hallazgo]) -> bool:
    return any(h.gravedad == "error" for h in hallazgos)


def preparar_consola() -> None:
    """Fuerza UTF-8 en la salida; si la consola no puede, reemplaza en vez de fallar."""
    for flujo in (sys.stdout, sys.stderr):
        reconfigurar = getattr(flujo, "reconfigure", None)
        if reconfigurar is not None:
            try:
                reconfigurar(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def a_json(valor: Any) -> Any:
    """Convierte a tipos de JSON (fechas, rutas, dataclasses, numpy)."""
    if is_dataclass(valor) and not isinstance(valor, type):
        return a_json(asdict(valor))
    if isinstance(valor, dict):
        return {str(k): a_json(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple, set)):
        return [a_json(v) for v in valor]
    if isinstance(valor, (datetime, date)):
        return valor.isoformat()
    if isinstance(valor, Path):
        return valor.as_posix()
    if hasattr(valor, "item") and getattr(valor, "ndim", 1) == 0:
        return a_json(valor.item())
    if isinstance(valor, float) and (valor != valor or valor in (float("inf"), float("-inf"))):
        return None
    return valor


def volcar_json(valor: Any, ruta: Path | None = None) -> str:
    """Texto JSON legible; si se da ``ruta``, también lo escribe en UTF-8."""
    texto = json.dumps(a_json(valor), ensure_ascii=False, indent=2)
    if ruta is not None:
        escribir_texto(ruta, texto + "\n")
    return texto


def escribir_texto(ruta: Path, texto: str) -> None:
    """Escribe en UTF-8 y de una sola vez: quien lea a la mitad ve el archivo anterior."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f"{ruta.name}.{os.getpid()}.tmp")
    try:
        temporal.write_text(texto, encoding="utf-8", newline="\n")
        insistir(lambda: os.replace(temporal, ruta))
    finally:
        temporal.unlink(missing_ok=True)


def leer_json(ruta: Path) -> dict[str, Any] | None:
    """Objeto JSON de un archivo del propio kit; ``None`` si falta, está dañado o es otra cosa."""
    try:
        contenido = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return contenido if isinstance(contenido, dict) else None


def insistir(accion: Callable[[], Any]) -> None:
    """En Windows no se puede reemplazar un archivo mientras otro programa lo lee: se espera."""
    for pausa in (0.1, 0.3, 0.6, 1.0):
        try:
            accion()
            return
        except PermissionError:
            time.sleep(pausa)
    accion()


@contextmanager
def carpeta_temporal() -> Iterator[Path]:
    """Carpeta que se borra al terminar.

    En Windows el antivirus abre por un instante lo recién escrito, y entonces no se puede borrar:
    se insiste y, si de plano no se deja, se dice dónde quedó en vez de perder lo ya hecho.
    """
    carpeta = Path(tempfile.mkdtemp(prefix="mlsas-"))
    try:
        yield carpeta
    finally:
        try:
            insistir(lambda: shutil.rmtree(carpeta))
        except OSError:
            print(f"No se pudo borrar {carpeta}: bórrala a mano.", file=sys.stderr)


def numero(valor: Any, decimales: int = 3) -> str:
    """Número para personas: miles con coma y decimales cortos."""
    if valor is None:
        return "—"
    if isinstance(valor, bool):
        return "sí" if valor else "no"
    if isinstance(valor, int):
        return f"{valor:,}"
    try:
        real = float(valor)
    except (TypeError, ValueError):
        return str(valor)
    if not math.isfinite(real):
        return "—"
    if real == int(real):
        return f"{int(real):,}"
    return f"{real:,.{decimales}f}"


def tabla(encabezados: Sequence[str], filas: Iterable[Sequence[Any]]) -> str:
    """Tabla de texto alineada, también válida como tabla de Markdown."""
    cuerpo = [[_celda(c) for c in fila] for fila in filas]
    anchos = [
        max([len(str(e)), 3, *(len(fila[i]) for fila in cuerpo)]) for i, e in enumerate(encabezados)
    ]

    def linea(celdas: Sequence[str]) -> str:
        return (
            "| " + " | ".join(str(c).ljust(a) for c, a in zip(celdas, anchos, strict=True)) + " |"
        )

    separador = "|" + "|".join("-" * (a + 2) for a in anchos) + "|"
    return "\n".join([linea(encabezados), separador, *(linea(fila) for fila in cuerpo)])


def _celda(valor: Any) -> str:
    """Una barra o un salto de línea dentro de un nombre partiría la tabla."""
    texto = numero(valor) if isinstance(valor, float) else str(valor)
    return " ".join(texto.split()).replace("|", "\\|")
