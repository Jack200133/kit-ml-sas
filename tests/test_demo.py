"""El demo tiene que funcionar de punta a punta la primera vez, y dar siempre lo mismo."""

from __future__ import annotations

import re
import shutil
from datetime import date

import numpy as np
import pandas as pd
import pytest
import yaml

from mlsas import (
    campeon,
    config,
    correr,
    datos,
    demo,
    entrenamiento,
    extraccion,
    promocion,
    pronostico,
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
    valores["CAMBIO_DESCUENTO"] = "'01MAR2026'd"  # la guía dice que va en sas.parametros
    ejemplos = _ejemplos()
    assert len(ejemplos) == 12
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
    inicio = semanas.index("data WORK.CALENDARIO")
    semanas = semanas[:inicio] + semanas[semanas.index("run;", inicio) + 4 :]
    semanas = semanas.replace("WORK.CALENDARIO", "VENTAS.CALENDARIO")
    for nombre, codigo in (("01_v", ventas), ("02_s", semanas), ("03_b", base)):
        (carpeta / f"{nombre}.sas").write_text(codigo, encoding="utf-8")
    dias = pd.date_range("2025-11-01", "2026-06-30")
    facturas = pd.DataFrame(
        [(d, x, b, 2, e) for d in dias for x in ("P1", "P2") for b in ("B1", "B2") for e in "AX"],
        columns=["FECHA_FACTURA", "PRODUCTO", "BODEGA", "CANTIDAD", "ESTADO"],
    )
    # En esa semana P1 estuvo en promoción y B2 no lo vendió: tiene que quedar dicho.
    agotado = facturas["FECHA_FACTURA"].between("2026-05-04", "2026-05-10")
    agotado &= (facturas["PRODUCTO"] == "P1") & (facturas["BODEGA"] == "B2")
    facturas = facturas[~agotado]
    promocion = pd.to_datetime(["2026-05-04", "2026-06-15", "2026-06-15"])
    fuentes = {
        "VENTAS.FACTURAS_DET": facturas,
        "VENTAS.CALENDARIO": pd.DataFrame(
            {"SEMANA": pd.date_range("2025-10-27", "2026-06-29", freq="7D")}
        ),
        "VENTAS.PLAN_PROMOCIONES": pd.DataFrame({"PRODUCTO": "P1", "SEMANA": promocion}),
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
    assert df["PROMOCION"].sum() == 4  # la promoción repetida no duplicó filas: una por bodega
    [sin_venta] = df[df["UNIDADES"].isna() & (df["SEMANA"] <= "2026-06-01")].itertuples()
    assert (sin_venta.PRODUCTO, sin_venta.BODEGA, sin_venta.PROMOCION) == ("P1", "B2", 1)


def test_el_ejemplo_diario_de_la_skill_cuadra(abrir):
    """Con sus programas y su YAML: el corte es un feriado y siguen un domingo y otro feriado."""
    p = abrir("demanda")
    contenido = yaml.safe_load((p.raiz / config.ARCHIVO).read_text(encoding="utf-8"))
    contenido["datos"] = _yaml_de_la_guia("frecuencia: diaria")["datos"]
    contenido["sas"]["historia"] = 100
    contenido["validacion"] |= {"horizonte": 7, "cortes": 2, "prueba": 1}
    contenido["linea_base"] = {"metodo": "estacional", "periodo": 7}
    contenido["modelo"]["candidatos"] = ["lineal"]
    (p.raiz / config.ARCHIVO).write_text(yaml.safe_dump(contenido), encoding="utf-8")
    p = config.cargar(p.raiz)
    (p.raiz / "src/variables.py").write_text(variables.SIN_VARIABLES, encoding="utf-8")

    carpeta = p.ruta("sas", "historia")
    shutil.rmtree(carpeta)
    carpeta.mkdir()
    ventas = _ejemplos()[0].replace(
        "intnx('week.2', f.FECHA_FACTURA, 0, 'b') as", "f.FECHA_FACTURA as"
    )
    ventas = ventas.replace("VENTAS_SEMANA", "VENTAS_DIA").replace("SEMANA", "FECHA")
    por_dia = [x for x in _ejemplos() if "DWH.CALENDARIO" in x]
    for numero, codigo in enumerate((ventas, *por_dia), start=1):
        (carpeta / f"{numero:02d}_paso.sas").write_text(codigo, encoding="utf-8")

    dias = pd.date_range("2025-09-01", "2026-01-31")
    feriados = pd.to_datetime(["2025-11-03", "2025-12-08", "2025-12-25", "2026-01-01"])
    abre = dias[(dias.day_of_week != 6) & ~dias.isin(feriados) & (dias < "2025-12-26")]
    facturas = pd.DataFrame(
        [
            (dia, f"P{x}", f"B{b}", cantidad + dia.day_of_week, estado)
            for dia in abre
            for x in range(3)
            for b in range(4)
            for cantidad, estado in ((8, "A"), (3, "X"))
        ],
        columns=["FECHA_FACTURA", "PRODUCTO", "BODEGA", "CANTIDAD", "ESTADO"],
    )
    promociones = pd.DataFrame(
        {
            "PRODUCTO": ["P1", "P1", "P2"],
            "DESDE": pd.to_datetime(["2025-12-20", "2025-12-23", "2025-12-29"]),
            "HASTA": pd.to_datetime(["2025-12-24", "2025-12-27", "2026-01-15"]),
            "DESCUENTO": [0.10, 0.25, 0.15],
        }
    )
    calendario = pd.DataFrame(
        {"FECHA": dias, "ES_FERIADO": np.where(dias.isin(feriados), "S", "N")}
    )
    corte = p.periodo("2025-12-25")
    with SesionSimulada.desde_entorno(p) as sesion:
        for nombre, df in {
            "VENTAS.FACTURAS_DET": facturas,
            "VENTAS.PROMOCIONES": promociones,
            "DWH.CALENDARIO": calendario,
        }.items():
            sesion.subir(df, *nombre.split("."))
        extraccion.extraer(p, "historia", corte, sesion=sesion, anotar=callado)
    df = pd.read_parquet(p.carpeta_datos("historia", corte) / "base.parquet")
    vigentes = facturas[
        (facturas["ESTADO"] == "A") & (facturas["FECHA_FACTURA"] >= df["FECHA"].min())
    ]
    assert df["UNIDADES"].sum() == vigentes["CANTIDAD"].sum()
    assert df["FECHA"].max() == pd.Timestamp("2026-01-01") and len(df) == 12 * 107
    p1 = df[(df["PRODUCTO"] == "P1") & (df["BODEGA"] == "B0")].set_index("FECHA")["DESCUENTO"]
    assert p1["2025-12-19":"2025-12-28"].tolist() == [0, *[0.1] * 3, *[0.25] * 5, 0]

    sigue = entrenamiento.entrenar(p, corte).datos["por_venir"]
    totales = {x["periodo"]: x["modelo"] for x in sigue["periodos"]}
    assert [x for x, total in totales.items() if total == 0] == ["2025-12-28", "2026-01-01"]
    assert len(totales) == 7 and sum(x > 50 for x in totales.values()) == 5


def test_la_lista_de_la_guia_no_repite_ni_pierde_a_nadie(abrir):
    """El programa que una persona corre en Enterprise Guide para ponerle nombre a la lista."""
    guia = recursos.carpeta("plugins/kit-ml-sas/skills/ml-desplegar") / "references"
    guia = (guia / "usar-predicciones.md").read_text(encoding="utf-8")
    [programa] = re.findall(r"^ *```sas\n(.*?)^ *```", guia, re.S | re.M)
    clientes = range(80)
    predicciones = pd.DataFrame(
        [
            (c, mes, (c % 40) / 100 if mes == "2026-05-01" else 0.99)
            for c in clientes
            for mes in ("2026-04-01", "2026-05-01")
        ],
        columns=["ID_CLIENTE", "CORTE", "PREDICCION"],
    ).assign(CORTE=lambda x: pd.to_datetime(x["CORTE"]))
    maestro = pd.DataFrame(
        [(c, f"Cliente {c}", f"555-{c:04d}") for c in clientes if c != 79 for _ in range(3)],
        columns=["ID_CLIENTE", "NOMBRE", "TELEFONO"],
    )
    with SesionSimulada.desde_entorno(abrir("cancelacion")) as sesion:
        sesion.subir(predicciones, "TRABAJO", "PREDICCIONES")
        sesion.subir(maestro, "DWH", "CLIENTES")
        assert "ERROR" not in sesion.enviar(programa)
        lista = sesion.leer("WORK", "LISTA")
    assert list(lista.columns) == ["ID_CLIENTE", "NOMBRE", "TELEFONO", "PREDICCION", "CORTE"]
    assert len(lista) == 50 and lista["ID_CLIENTE"].is_unique
    assert set(lista["CORTE"]) == {pd.Timestamp("2026-05-01")}
    # Hay empates de dos en dos: entran los 25 puntajes más altos, y quien no está en el maestro.
    assert lista["PREDICCION"].tolist() == [x / 100 for x in range(39, 14, -1) for _ in range(2)]
    assert lista["ID_CLIENTE"].tolist()[:4] == [39, 79, 38, 78]
    assert lista.set_index("ID_CLIENTE")["NOMBRE"].isna().sum() == 1


def _yaml_de_la_guia(palabra: str) -> dict:
    guia = recursos.carpeta("plugins/kit-ml-sas/skills/ml-extraer-datos")
    guia = (guia / "references/programas.md").read_text(encoding="utf-8")
    [ejemplo] = [x for x in re.findall(r"```yaml\n(.*?)```", guia, re.S) if palabra in x]
    return yaml.safe_load(ejemplo)


def test_el_ejemplo_de_clientes_que_se_van_cuadra(abrir):
    """Con el programa y el YAML de la guía: quien se fue no se pronostica, pero sí se mide."""
    p = abrir("cancelacion")
    corte = p.periodo(CORTE["cancelacion"])
    carpeta = p.ruta("sas", "historia")
    shutil.rmtree(carpeta)
    carpeta.mkdir()
    [programa] = [x for x in _ejemplos() if "as COMPRA\n" in x]
    (carpeta / "01_base.sas").write_text(programa, encoding="utf-8")
    meses = [pd.Timestamp(corte.mas(-n).inicio) for n in range(11, -1, -1)]
    # El 0 compró por última vez hace cinco meses y el 1, hace dos; los demás compran siempre.
    hasta = {0: meses[:7], 1: meses[:10]}
    facturas = pd.DataFrame(
        [
            (c, mes + pd.Timedelta(days=dia), 10.0, estado)
            for c in range(100)
            for mes in hasta.get(c, meses)
            for dia, estado in ((0, "A"), (27, "A"), (27, "X"))
        ],
        columns=["ID_CLIENTE", "FECHA", "MONTO", "ESTADO"],
    )
    with SesionSimulada.desde_entorno(p) as sesion:
        sesion.subir(facturas, "VENTAS", "FACTURAS")
        extraccion.extraer(p, "historia", corte, sesion=sesion, anotar=callado)
    df = pd.read_parquet(p.carpeta_datos("historia", corte) / "base.parquet")
    assert len(df) == 98 * 12 + 7 + 10 and (df["COMPRA"] == 20).all()

    ajustes = pronostico.Ajustes(frecuencia="mensual", **_yaml_de_la_guia("vigencia")["datos"])
    df.columns = df.columns.str.lower()
    panel = pronostico.Panel(df, ajustes, corte)
    assert not panel.siguen[0, -2] and panel.siguen[1:, -2].all()  # la última es la del futuro
    # Medido hace cuatro meses, cuando todavía contaba, el mes que ya no compró vale cero.
    assert panel.siguen[0, 7] and panel.y[0, 7] == 0
