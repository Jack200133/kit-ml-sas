"""El candado, con procesos de verdad."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mlsas import candado
from mlsas.errores import EnMarcha, ErrorMLSAS

_DUENO = """
import sys, time
from pathlib import Path
from mlsas import candado
with candado.tomar(Path(sys.argv[1]), "mlsas correr 2026-01"):
    print("listo", flush=True)
    time.sleep(60)
"""

# Compite por el candado muchas veces y comprueba que nunca haya dos adentro.
_COMPITE = """
import os, sys, time
from pathlib import Path
from mlsas import candado
from mlsas.errores import EnMarcha
ruta, dentro, hechas = Path(sys.argv[1]), Path(sys.argv[2]), 0
hasta = time.monotonic() + 1.2
while time.monotonic() < hasta:
    try:
        with candado.tomar(ruta, "x"):
            os.close(os.open(dentro, os.O_CREAT | os.O_EXCL))
            dentro.unlink()
            hechas += 1
    except EnMarcha:
        pass
print(hechas)
"""


def _lanzar(codigo: str, *argumentos) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", codigo, *map(str, argumentos)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": str(Path(candado.__file__).parents[1])},
    )


def test_se_toma_y_se_suelta(tmp_path):
    ruta = tmp_path / ".mlsas" / "candado"
    for _ in range(2):
        with candado.tomar(ruta, "mlsas correr 2026-01"):
            assert json.loads(ruta.read_text(encoding="utf-8"))["proceso"] == os.getpid()
            with pytest.raises(EnMarcha), candado.tomar(ruta, "otra"):
                pass
            assert ruta.exists()  # el segundo intento no borra el candado del primero
        assert not ruta.exists()


def test_se_suelta_si_la_corrida_falla(tmp_path):
    ruta = tmp_path / "candado"
    with pytest.raises(ValueError), candado.tomar(ruta, "x"):
        raise ValueError
    with candado.tomar(ruta, "x"):
        pass


@pytest.mark.parametrize("contenido", ["", '{"que": "mls', "[1]", '{"proceso": "abc"}'])
def test_un_archivo_que_quedo_de_antes_no_bloquea(tmp_path, contenido):
    ruta = tmp_path / "candado"
    ruta.write_text(contenido, encoding="utf-8")
    with candado.tomar(ruta, "x"):
        pass


def test_otro_proceso_bloquea_y_al_morir_libera(tmp_path):
    ruta = tmp_path / "candado"
    dueno = _lanzar(_DUENO, ruta)
    try:
        assert dueno.stdout.readline().strip() == "listo"
        with pytest.raises(EnMarcha) as error, candado.tomar(ruta, "x"):
            pass
        assert "mlsas correr 2026-01" in error.value.mensaje
        assert str(dueno.pid) in error.value.que_hacer
        assert error.value.codigo_salida == 4
    finally:
        dueno.kill()  # sin oportunidad de borrar el archivo, como en un apagón
        dueno.communicate()
    assert ruta.exists()
    with candado.tomar(ruta, "x"):
        pass


def test_nunca_hay_dos_adentro(tmp_path):
    procesos = [_lanzar(_COMPITE, tmp_path / "candado", tmp_path / "dentro") for _ in range(3)]
    for proceso in procesos:
        hechas, error = proceso.communicate(timeout=30)
        assert proceso.returncode == 0, error
        assert int(hechas) > 0


def test_carpeta_sin_reservas(tmp_path, monkeypatch):
    def no_se_puede(_):
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(candado, "_bloquear", no_se_puede)
    with pytest.raises(ErrorMLSAS, match="no permite reservar") as error:
        with candado.tomar(tmp_path / "candado", "x"):
            pass
    assert "MLSAS_TRABAJO" in error.value.que_hacer


@pytest.mark.skipif(os.name == "nt", reason="aquí se imita a Windows desde otro sistema")
def test_en_windows_reserva_un_byte_lejos_del_contenido(tmp_path, monkeypatch):
    """Imita ``msvcrt``: el byte reservado no puede estar donde se escribe quién lo tiene."""
    import fcntl

    class Falso:
        LK_NBLCK, LK_UNLCK = 2, 0
        lugares: list[tuple[int, int]] = []

        def locking(self, descriptor, modo, cuantos):
            self.lugares.append((modo, os.lseek(descriptor, 0, os.SEEK_CUR)))
            assert cuantos == 1
            if modo == self.LK_UNLCK:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
                return
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PermissionError(13, "Permission denied") from None

    falso = Falso()
    monkeypatch.setattr(candado, "msvcrt", falso)
    ruta = tmp_path / "candado"
    with candado.tomar(ruta, "una"):
        with pytest.raises(EnMarcha, match="una"), candado.tomar(ruta, "dos"):
            pass
    assert not ruta.exists()
    modos = [m for m, _ in falso.lugares]
    assert modos == [2, 2, 0] and {lugar for _, lugar in falso.lugares} == {candado._LUGAR}
