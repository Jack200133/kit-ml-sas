"""``campeon.yaml`` dice la verdad o el kit se detiene."""

from __future__ import annotations

import shutil

import pytest

from mlsas import campeon, promocion
from mlsas.errores import ErrorModelo


@pytest.fixture
def aprobado(crear_proyecto, guardar_candidato):
    p = crear_proyecto("regresion")
    guardar_candidato(p, "v1")
    promocion.promover(p, "v1", "Ana Prueba")
    return p


def _editar(p, antes: str, despues: str) -> None:
    ruta = campeon.ruta(p)
    texto = ruta.read_text(encoding="utf-8")
    assert antes in texto
    ruta.write_text(texto.replace(antes, despues), encoding="utf-8")


def test_sin_modelo_se_explica_el_siguiente_paso(crear_proyecto):
    p = crear_proyecto("regresion")
    assert campeon.leer(p) is None
    with pytest.raises(ErrorModelo, match="mlsas proponer"):
        campeon.exigir(p)


@pytest.mark.parametrize("tipo", ["regresion", "pronostico"])
def test_con_un_candidato_se_dice_donde_esta_su_reporte(crear_proyecto, guardar_candidato, tipo):
    """Quien pide el pronóstico antes de aprobar lo encuentra, en total, en ese reporte."""
    p = crear_proyecto(tipo)
    guardar_candidato(p, "20260601-080000")
    guardar_candidato(p, "20260602-080000")
    with pytest.raises(ErrorModelo) as error:
        campeon.exigir(p)
    dice = error.value.que_hacer
    assert "reportes/entrenamiento/20260602-080000/reporte.html" in dice
    assert "mlsas proponer 20260602-080000" in dice
    assert ("los totales por venir" in dice) == (tipo == "pronostico")


def test_se_abre_el_aprobado(aprobado):
    modelo, ficha = campeon.cargar(aprobado)
    assert modelo.version == ficha["version"] == "v1"
    assert campeon.ruta(aprobado).read_text(encoding="utf-8").startswith("# Modelo en producción")


def test_editado_con_bloc_de_notas_se_lee_igual(aprobado):
    ruta = campeon.ruta(aprobado)
    ruta.write_text(ruta.read_text(encoding="utf-8"), encoding="utf-8-sig", newline="\r\n")
    assert campeon.cargar(aprobado)[1]["version"] == "v1"


def test_cambiar_la_version_a_mano_se_detecta(aprobado):
    _editar(aprobado, "version: v1", "version: v9")
    with pytest.raises(ErrorModelo, match="editó a mano"):
        campeon.cargar(aprobado)


def test_copiar_otra_carpeta_encima_se_detecta(aprobado, guardar_candidato):
    otra = guardar_candidato(aprobado, "v2")
    shutil.rmtree(campeon.carpeta(aprobado))
    shutil.copytree(otra, campeon.carpeta(aprobado))
    with pytest.raises(ErrorModelo, match="huella"):
        campeon.cargar(aprobado)


def test_si_falta_el_archivo_se_dice_como_recuperarlo(aprobado):
    shutil.rmtree(campeon.carpeta(aprobado))
    with pytest.raises(ErrorModelo, match="Recupéralo con git"):
        campeon.cargar(aprobado)


@pytest.mark.parametrize(
    "texto",
    [
        "<<<<<<< HEAD\nversion: v1\n=======\nversion: v2\n>>>>>>> modelo/v2\n",
        "version: v1\n",
        "- v1\n",
        "version: v1\nsha256: abc\naprobacion: Ana\n",
    ],
)
def test_un_yaml_danado_no_revienta(aprobado, texto):
    campeon.ruta(aprobado).write_text(texto, encoding="utf-8")
    with pytest.raises(ErrorModelo, match="campeon.yaml"):
        campeon.leer(aprobado)


def test_con_el_yaml_danado_y_sin_git_hay_salida(aprobado):
    campeon.ruta(aprobado).write_text("- v1\n", encoding="utf-8")
    with pytest.raises(ErrorModelo, match="campeon.yaml") as error:
        promocion.promover(aprobado, "v1", "Ana Prueba")
    assert "borra ese archivo" in error.value.que_hacer
    campeon.ruta(aprobado).unlink()
    promocion.promover(aprobado, "v1", "Ana Prueba")
    assert campeon.cargar(aprobado)[1]["version"] == "v1"


def test_una_version_que_parece_numero_sigue_siendo_texto(aprobado):
    _editar(aprobado, "version: v1", "version: 20260112")
    assert campeon.leer(aprobado)["version"] == "20260112"


def test_un_modelo_de_otro_tipo_no_sirve(aprobado):
    aprobado.caso.tipo = "clasificacion"
    with pytest.raises(ErrorModelo, match="es de regresion y el proyecto es de clasificacion"):
        campeon.cargar(aprobado)
