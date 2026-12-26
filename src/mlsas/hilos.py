"""Cuántos hilos usar para entrenar.

LightGBM y scikit-learn preguntan por los núcleos de la máquina, no por los que realmente les
tocan. Dentro de un contenedor con la CPU limitada, o en un servidor ocupado, eso lanza más
hilos de los que pueden correr y el entrenamiento se vuelve muchas veces más lento.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_MAXIMO = 8


def _asignados() -> int:
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


def _limite_del_contenedor() -> float | None:
    """Núcleos que permite cgroup (así limitan la CPU Docker y Kubernetes)."""
    try:
        cuota, periodo = Path("/sys/fs/cgroup/cpu.max").read_text(encoding="ascii").split()
        if cuota != "max":
            return int(cuota) / int(periodo)
    except (OSError, ValueError):
        pass
    try:
        cuota_v1 = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text(encoding="ascii"))
        periodo_v1 = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text(encoding="ascii"))
        if cuota_v1 > 0:
            return cuota_v1 / periodo_v1
    except (OSError, ValueError):
        pass
    return None


def cuantos() -> int:
    """``MLSAS_HILOS`` si está definida; si no, los núcleos disponibles (máximo 8)."""
    pedido = os.environ.get("MLSAS_HILOS", "").strip()
    if pedido.isdigit() and int(pedido) > 0:
        return int(pedido)
    disponibles = float(_asignados())
    limite = _limite_del_contenedor()
    if limite is not None:
        disponibles = min(disponibles, limite)
    return max(1, min(_MAXIMO, int(disponibles)))


@contextmanager
def limitar() -> Iterator[int]:
    """Aplica el límite a scikit-learn (OpenMP) mientras dura el bloque."""
    n = cuantos()
    try:
        from threadpoolctl import threadpool_limits
    except ImportError:  # viene con scikit-learn; sin él no hay nada que limitar
        yield n
        return
    with threadpool_limits(limits=n):
        yield n
