"""El demo tiene que funcionar de punta a punta la primera vez, y dar siempre lo mismo."""

from __future__ import annotations

import re
import shutil
from datetime import date

import pandas as pd
import pytest

from mlsas import (
    campeon,
    config,
    correr,
    datos,
    demo,
    entrenamiento,
    extraccion,
    promocion,
    recursos,
    variables,
)
from mlsas.errores import DatosNoListos, ErrorConfiguracion
from mlsas.sas.simulador import SesionSimulada

HASTA = date(2026, 6, 10)
CORTE = {"demanda": "2026-06-01", "cancelacion": "2026-05"}
CADA_CASO = pytest.mark.parametrize("caso", demo.CASOS)


def callado(_: str) -> None:
    pass


@pytest.fixture(autouse=True)
def _entorno(monkeypatch):
    monkeypatch.setenv("SAS_METODO", "simulado")
    for variable in ("SAS_SIMULADO", "SAS_LIB_TRABAJO", "MLSAS_TRABAJO", "MLSAS_CATALOGO"):
        monkeypatch.delenv(variable, raising=False)


@pytest.fixture(scope="module")
def _originales(tmp_path_factory):
    """Cada demo se crea y se extrae una vez; las pruebas trabajan sobre copias."""
    with pytest.MonkeyPatch.context() as m:
        m.setenv("SAS_METODO", "simulado")
        base = tmp_path_factory.mktemp("Práctica año 1")
        for caso in demo.CASOS:
            demo.crear(caso, base / caso, HASTA, anotar=callado)
            p = config.cargar(base / caso)
            extraccion.extraer(p, "historia", p.periodo(CORTE[caso]), anotar=callado)
    return base


@pytest.fixture
def abrir(_originales, tmp_path):
    def copiar(caso: str) -> config.Proyecto:
        shutil.copytree(_originales / caso, tmp_path / caso)
        return config.cargar(tmp_path / caso)

    return copiar


@CADA_CASO
def test_el_proyecto_nace_valido_y_sin_avisos(abrir, caso):
    p = abrir(caso)
    assert config.revisar(p) == []
    assert "SAS_METODO=simulado" in (p.raiz / ".env").read_text(encoding="utf-8")
    assert (p.raiz / "docs" / "caso.md").is_file()
    revisados = extraccion.extraer(p, "historia", p.periodo(CORTE[caso]), solo_revisar=True)
    assert [x["hallazgos"] for x in revisados["pasos"]] == [[]] * len(revisados["pasos"])


@CADA_CASO
def test_la_base_sirve_y_las_variables_no_miran_el_futuro(abrir, caso):
    p = abrir(caso)
    base = datos.cargar(p, "historia")
    assert str(base.corte) == CORTE[caso]
    assert datos.validar(p.datos, base.df, p.tipo, base.corte) == []
    assert all(not x["avisos"] for x in base.manifiesto["pasos"])
    codigo = variables.leer_codigo(p)
    assert variables.buscar_fuga(codigo, p.datos, base.df, p.tipo) == []
    nuevas = set(variables.aplicar(codigo, p.datos, base.df)) - set(base.df)
    assert 3 <= len(nuevas) <= 6


@CADA_CASO
def test_entrenar_aprobar_y_correr_dos_veces(abrir, caso):
    p = abrir(caso)
    r = entrenamiento.entrenar(p, candidatos=["lineal"])
    assert r.apto, r.datos["motivos"]
    promocion.promover(p, r.datos["version"], "Persona de prueba")
    corte = p.periodo(CORTE[caso])
    primera = correr.correr(p, corte, avisar=False)
    assert primera["estado"] == "bien" and not primera["repetida"]
    with SesionSimulada.desde_entorno(p) as sesion:
        publicadas = {t["nombre"]: t["filas"] for t in sesion.tablas("TRABAJO")}
    assert publicadas[p.produccion.tabla_sas.split(".")[1]] == primera["prediccion"]["filas"]

    def fechas() -> dict:
        archivos = (x for x in p.raiz.rglob("*") if x.is_file() and x.name != "candado")
        return {x: x.stat().st_mtime_ns for x in archivos}

    antes = fechas()
    assert correr.correr(p, corte, avisar=False)["repetida"]
    assert fechas() == antes

    # Un mes después llegan datos nuevos: ya hay con qué comparar lo que se predijo.
    demo.crear(caso, p.raiz, date(2026, 9, 10), solo_datos=True, anotar=callado)
    assert campeon.leer(p)["version"] == r.datos["version"]
    nuevo = p.periodo(CORTE[caso]).mas(4 if caso == "demanda" else 3)
    assert correr.correr(p, nuevo, avisar=False)["monitoreo"]["valor"] is not None


def test_el_demo_de_demanda_cumple_en_la_semana_mas_dificil(tmp_path):
    """El modelo simple solo pasa también en febrero, la fecha con más error de las probadas."""
    demo.crear("demanda", tmp_path, date(2027, 2, 3), anotar=callado)
    p = config.cargar(tmp_path)
    extraccion.extraer(p, "historia", p.periodo("2027-01-25"), anotar=callado)
    assert entrenamiento.entrenar(p, candidatos=["lineal"]).apto


@CADA_CASO
def test_los_datos_viejos_no_cambian_al_agregar_nuevos(caso):
    _, antes = demo.inventar(caso, HASTA)
    _, despues = demo.inventar(caso, date(2026, 8, 3))
    fechas = {"VENTAS.MOVIMIENTOS": "FECHA", "VENTAS.PROMOCIONES": "SEMANA",
              "DWH.CLIENTES_MES": "FECHA_CORTE", "DWH.USO_MES": "PERIODO",
              "VENTAS.RECLAMOS": "FECHA_HORA"}  # fmt: skip
    for a, d in zip(antes, despues, strict=True):
        if a.nombre not in fechas:
            continue
        columna = fechas[a.nombre]
        comunes = [
            x[x[columna].between(d.df[columna].min(), a.df[columna].max())]
            .sort_values(list(x.columns)).reset_index(drop=True)
            for x in (a.df, d.df)
        ]  # fmt: skip
        assert len(comunes[0]) > 0
        pd.testing.assert_frame_equal(*comunes)


@CADA_CASO
def test_las_fichas_del_catalogo_cuadran_con_un_escaneo(abrir, caso):
    from mlsas.catalogo import escaneo, perfil, validar

    p = abrir(caso)
    for libreria in ("DWH", "VENTAS"):
        escaneo.escanear(p, libreria)
    assert [str(h) for h in validar.validar(p)["hallazgos"]] == []
    tabla = {"demanda": "VENTAS.MOVIMIENTOS", "cancelacion": "DWH.CLIENTES_MES"}[caso]
    medido = perfil.perfilar(p, tabla, cruces=True, hoy=HASTA)
    pruebas = [x["prueba"] for x in medido["pruebas"]]
    assert sum(x.startswith("cruce") for x in pruebas) == {"demanda": 1, "cancelacion": 2}[caso]


def test_un_corte_que_la_fuente_no_tiene_se_puede_reintentar(abrir):
    p = abrir("demanda")
    with pytest.raises(DatosNoListos) as error:
        extraccion.extraer(p, "historia", p.periodo("2026-06-08"), anotar=callado)
    assert error.value.codigo_salida == 4 and "--corte 2026-06-01" in error.value.que_hacer


def test_no_escribe_encima_de_otra_carpeta(tmp_path):
    (tmp_path / "mio.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ErrorConfiguracion, match="no está vacía"):
        demo.crear("demanda", tmp_path, HASTA)
    with pytest.raises(ErrorConfiguracion, match="no es un proyecto con datos inventados"):
        demo.crear("demanda", tmp_path, HASTA, solo_datos=True)
    with pytest.raises(ErrorConfiguracion, match="No existe el demo"):
        demo.crear("otro", tmp_path / "nuevo", HASTA)
    with pytest.raises(ErrorConfiguracion, match="empiezan en"):
        demo.crear("demanda", tmp_path / "nuevo", date(2020, 1, 1))
    assert sorted(x.name for x in tmp_path.iterdir()) == ["mio.txt"]


# --- los programas de ejemplo que enseña la skill -------------------------------------------


def _ejemplos() -> list[str]:
    skill = recursos.carpeta("plugins/kit-ml-sas/skills/ml-extraer-datos")
    textos = [
        (skill / x).read_text(encoding="utf-8")
        for x in ("SKILL.md", "references/programas.md", "references/sql-seguro.md")
    ]
    return re.findall(r"^ *```sas\n(.*?)^ *```", "\n".join(textos), re.S | re.M)


def test_los_ejemplos_de_la_skill_pasan_la_revision(abrir):
    p = abrir("demanda")
    shutil.rmtree(p.raiz / "catalogo")  # las tablas de los ejemplos no tienen ficha en el demo
    valores = extraccion.macros(p, "historia", p.periodo(CORTE["demanda"]))
    ejemplos = _ejemplos()
    assert len(ejemplos) == 7
    for codigo in ejemplos:
        assert extraccion.revisar_codigo(p, codigo, "ejemplo", valores) == []


def test_el_ejemplo_semanal_de_la_skill_cuadra(abrir):
    """El segundo programa usa un paso DATA, que el simulador no entiende: su tabla se sube."""
    p = abrir("demanda")
    corte = p.periodo("2026-06-01")
    carpeta = p.ruta("sas", "historia")
    shutil.rmtree(carpeta)
    carpeta.mkdir()
    ventas, semanas, base = _ejemplos()[:3]
    inicio = semanas.index("data WORK.FUTURAS")
    semanas = semanas[:inicio] + semanas[semanas.index("run;", inicio) + 4 :]
    semanas = semanas.replace("WORK.FUTURAS", "VENTAS.FUTURAS")
    for nombre, codigo in (("01_v", ventas), ("02_s", semanas), ("03_b", base)):
        (carpeta / f"{nombre}.sas").write_text(codigo, encoding="utf-8")
    dias = pd.date_range("2025-11-01", "2026-06-30")
    facturas = pd.DataFrame(
        [(d, x, b, 2, e) for d in dias for x in ("P1", "P2") for b in ("B1", "B2") for e in "AX"],
        columns=["FECHA_FACTURA", "PRODUCTO", "BODEGA", "CANTIDAD", "ESTADO"],
    )
    fuentes = {
        "VENTAS.FACTURAS_DET": facturas,
        "VENTAS.FUTURAS": pd.DataFrame(
            {"SEMANA": pd.date_range("2026-06-08", periods=4, freq="7D")}
        ),
        "VENTAS.PLAN_PROMOCIONES": pd.DataFrame(
            {"PRODUCTO": ["P1", "P1"], "SEMANA": pd.to_datetime(["2026-06-15"] * 2)}
        ),
        "DWH.PRODUCTOS": pd.DataFrame({"PRODUCTO": ["P1", "P2"], "CATEGORIA": ["A", "B"]}),
    }
    with SesionSimulada.desde_entorno(p) as sesion:
        for nombre, df in fuentes.items():
            sesion.subir(df, *nombre.split("."))
        sesion.enviar("proc sql; drop table TRABAJO.SEMANAS; quit;")
        extraccion.extraer(p, "historia", corte, sesion=sesion, anotar=callado)
    df = pd.read_parquet(p.carpeta_datos("historia", corte) / "base.parquet")
    vigentes = facturas[(facturas["ESTADO"] == "A") & (facturas["FECHA_FACTURA"] < "2026-06-08")]
    assert df["UNIDADES"].sum() == vigentes["CANTIDAD"].sum()
    assert df.loc[df["SEMANA"] > "2026-06-01", "UNIDADES"].isna().all()
    assert df["PROMOCION"].sum() == 2  # la promoción repetida no duplicó filas: una por bodega
