"""El SAS simulado: que calcule como SAS y que deje la misma bitácora."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mlsas import config
from mlsas.errores import ErrorSAS
from mlsas.sas import bitacora
from mlsas.sas.simulador import SesionSimulada


@pytest.fixture
def sesion():
    s = SesionSimulada(":memory:", ["TRABAJO", "VENTAS"])
    s.subir(
        pd.DataFrame(
            {
                "FECHA": pd.to_datetime(["2026-01-01", "2026-01-05", "2026-01-31", "2026-02-02"]),
                "PRODUCTO": ["A", "A", "B", None],
                "UNIDADES": [1.0, 2.0, np.nan, 4.0],
                "NOTA": ["uno dos", "50% extra", "tel 555-1234", " x "],
                "MOMENTO": pd.to_datetime(
                    ["2026-01-01 10:00:00", "2026-01-05 00:00:01", "2026-01-31 23:59:59", None]
                ),
            }
        ),
        "VENTAS",
        "DIARIO",
        etiqueta="Ventas del día",
    )
    s.subir(
        pd.DataFrame({"PRODUCTO": ["A", "B", "C"], "PRECIO": [1.5, 2.0, 3.0]}),
        "VENTAS",
        "PRODUCTOS",
    )
    yield s
    s.cerrar()


def consulta(sesion, select: str) -> tuple[pd.DataFrame, bitacora.Bitacora]:
    leida = bitacora.leer(sesion.enviar(f"proc sql; create table R as {select}; quit;"))
    assert not leida.errores, leida.errores
    return sesion.leer("WORK", "R"), leida


def valor(sesion, expresion: str):
    """Una expresión sobre la primera fila de la tabla (producto A, 1 unidad)."""
    df, _ = consulta(sesion, f"select {expresion} as X from VENTAS.DIARIO where UNIDADES = 1")
    resultado = df["X"].iloc[0]
    if isinstance(resultado, pd.Timestamp):
        return f"{resultado:%Y-%m-%d %H:%M:%S}".removesuffix(" 00:00:00")
    return None if pd.isna(resultado) else resultado


@pytest.mark.parametrize(
    ("expresion", "esperado"),
    [
        # Ejemplos de la documentación de SAS para INTNX e INTCK.
        ("intnx('year', '05feb1994'd, 3) format=date9.", "1997-01-01"),
        ("intnx('month', '01jan1995'd, 5, 'middle') format=date9.", "1995-06-15"),
        ("intnx('month', '15mar2000'd, 5, 'same') format=date9.", "2000-08-15"),
        ("intnx('month', '31jan2026'd, 1, 's') format=date9.", "2026-02-28"),
        ("intnx('month', FECHA, 0, 'e') format=date9.", "2026-01-31"),
        ("intnx('week', FECHA, 0) format=date9.", "2025-12-28"),
        ("intnx('week.2', FECHA, -1) format=yymmdd10.", "2025-12-22"),
        ("intnx('dtday', MOMENTO, 1) format=datetime20.", "2026-01-02"),
        ("intck('qtr', '10jan1995'd, '01jul1995'd)", 2),
        ("intck('year', '31dec1994'd, '01jan1995'd)", 1),
        ("intck('year', '31dec1994'd, '01jan1995'd, 'c')", 0),
        ("intck('week.2', '04jan2026'd, '05jan2026'd)", 1),
        ("intck('month', '05mar2026'd, '05jan2026'd)", -2),
        # Fechas
        ("datepart(MOMENTO) format=date9.", "2026-01-01"),
        ("mdy(2, 28, 2026) format=ddmmyy10.", "2026-02-28"),
        ("mdy(2, 30, 2026)", None),
        ("year(FECHA) * 100 + month(FECHA)", 202601),
        ("day(FECHA) + qtr(FECHA) + weekday(FECHA)", 7),
        ("week(FECHA, 'v')", 1),
        ("'01JAN2026:10:20:30'dt format=datetime20.", "2026-01-01 10:20:30"),
        ("'02JAN60'd", 1),
        # PUT e INPUT
        ("put(FECHA, yymmn6.)", "202601"),
        ("put(FECHA, yymmdd10.)", "2026-01-01"),
        ("put(FECHA, date9.)", "01JAN2026"),
        ("put(UNIDADES, z5.)", "00001"),
        ("put(1234.5, comma10.2)", "  1,234.50"),
        ("input(put(FECHA, yymmn6.), 6.)", 202601),
        ("input('31/01/2026', ddmmyy10.) format=date9.", "2026-01-31"),
        ("input('1,234.5', comma10.)", 1234.5),
        ("input('nada', 8.)", None),
        # Textos
        ("coalescec(' ', NOTA)", "uno dos"),
        ("upcase(NOTA)", "UNO DOS"),
        ("compress(NOTA)", "unodos"),
        ("compress('tel 555-1234', , 'kd')", "5551234"),
        ("substr(NOTA, 1, 3)", "uno"),
        ("cats(PRODUCTO, '-', UNIDADES)", "A-1"),
        ("catx('|', PRODUCTO, ' ', NOTA)", "A|uno dos"),
        ("strip(NOTA) || '!'", "uno dos!"),
        ("scan('a,b,c', -1, ',')", "c"),
        # Números
        ("sum(UNIDADES, ., 4)", 5),
        ("mean(UNIDADES, 4)", 2.5),
        ("coalesce(., UNIDADES)", 1),
        ("7 / 2", 3.5),
        ("UNIDADES / 0", None),
        ("-2 ** 2 + 1", -3),
        ("round(2.345, 0.01)", 2.35),
        ("case when UNIDADES > 5 then 'si' else 'no' end", "no"),
        ("ifn(UNIDADES gt 0, 10, 20)", 10),
    ],
)
def test_funciones(sesion, expresion, esperado):
    assert valor(sesion, expresion) == esperado


@pytest.mark.parametrize(
    ("condicion", "dias"),
    [
        ("PRODUCTO eq 'A'", [1, 5]),
        ("PRODUCTO ne 'A'", [31]),
        ("PRODUCTO in ('A' 'B')", [1, 5, 31]),
        ("PRODUCTO not in ('A')", [31]),
        ("PRODUCTO is missing", [2]),
        ("PRODUCTO = ' '", [2]),
        ("not missing(UNIDADES)", [1, 5, 2]),
        ("UNIDADES > .", [1, 5, 2]),
        ("UNIDADES ge 2", [5, 2]),
        ("1 < UNIDADES <= 2", [5]),
        ("NOTA like '%dos'", [1]),
        ("NOTA contains '555'", [31]),
        ("'05JAN2026'd <= FECHA and FECHA < '01FEB2026'd", [5, 31]),
        ("FECHA between '01JAN2026'd and '05JAN2026'd", [1, 5]),
        ("MOMENTO >= '31JAN2026:00:00:00'dt", [31]),
        ("exists (select 1 from ventas.productos p where p.PRODUCTO = d.PRODUCTO)", [1, 5, 31]),
        ("PRODUCTO in (select PRODUCTO from ventas.productos where PRECIO > 1.5)", [31]),
        ("UNIDADES = (select max(UNIDADES) from ventas.diario)", [2]),
    ],
)
def test_filtros(sesion, condicion, dias):
    df, _ = consulta(sesion, f"select FECHA from ventas.Diario as d where {condicion}")
    assert df["FECHA"].dt.day.tolist() == dias


def test_agrupa_como_sas_y_la_bitacora_se_lee_igual(sesion):
    texto = sesion.enviar(
        """%let lib = TRABAJO;
        proc sql;
          create table &LIB..semanas as
          select intnx('week.2', t.fecha, 0, 'b') as semana format=date9. label='Semana',
                 count(*) as N, sum(t.unidades) as unidades, max(fecha) as ultima
          from ventas.diario t
          group by calculated semana
          order by 1 desc;
        quit;"""
    )
    leida = bitacora.leer(texto)
    assert leida.sirve and not leida.avisos
    assert leida.filas_de("SEMANAS", "TRABAJO") == (4, 4)
    df = sesion.leer("trabajo", "semanas")
    assert list(df.columns) == ["semana", "N", "unidades", "ultima"]
    assert df["semana"].dt.strftime("%m-%d").tolist() == ["02-02", "01-26", "01-05", "12-29"]
    # Sin formato, SAS entrega la fecha como número de días. Es un tropiezo común.
    assert df["ultima"].iloc[0] == 24139
    columnas = {c["nombre"]: c for c in sesion.columnas("TRABAJO", "SEMANAS")}
    assert columnas["semana"]["formato"] == "DATE9." and columnas["semana"]["etiqueta"] == "Semana"


def test_remezcla_devuelve_una_fila_por_original_y_lo_avisa(sesion):
    df, leida = consulta(
        sesion, "select PRODUCTO, FECHA, sum(UNIDADES) as T from VENTAS.DIARIO group by PRODUCTO"
    )
    assert [r.regla for r in leida.bloqueos] == ["remezcla"]
    assert len(df) == 4 and df.loc[df["PRODUCTO"] == "A", "T"].tolist() == [3, 3]


def test_group_by_sin_resumen_no_agrupa(sesion):
    df, leida = consulta(sesion, "select PRODUCTO from VENTAS.DIARIO group by PRODUCTO")
    assert [r.regla for r in leida.bloqueos] == ["group_by_descartado"]
    assert len(df) == 4


@pytest.mark.parametrize(
    ("desde", "cartesiano"),
    [
        ("VENTAS.DIARIO a, VENTAS.PRODUCTOS b", True),
        ("VENTAS.DIARIO a, VENTAS.PRODUCTOS b where a.PRODUCTO = b.PRODUCTO", False),
        ("VENTAS.DIARIO a inner join VENTAS.PRODUCTOS b on a.PRODUCTO = b.PRODUCTO", False),
        ("VENTAS.DIARIO a left join VENTAS.PRODUCTOS b on a.UNIDADES > b.PRECIO", True),
    ],
)
def test_producto_cartesiano(sesion, desde, cartesiano):
    _, leida = consulta(sesion, f"select a.FECHA, b.PRECIO from {desde}")
    assert ("cartesiano" in [r.regla for r in leida.bloqueos]) is cartesiano


def test_columnas_repetidas_se_queda_con_la_primera(sesion):
    df, leida = consulta(
        sesion,
        "select a.*, b.* from VENTAS.DIARIO a left join VENTAS.PRODUCTOS b "
        "on a.PRODUCTO = b.PRODUCTO",
    )
    assert [r.regla for r in leida.avisos] == ["columna_repetida"]
    assert list(df.columns)[-1] == "PRECIO" and df.shape == (4, 6)


@pytest.mark.parametrize(
    ("codigo", "mensaje"),
    [
        ("proc sql; create table R as select NOHAY from VENTAS.DIARIO; quit;", "NOHAY"),
        ("proc sql; create table R as select 1 as X from VENTAS.NADA; quit;", "VENTAS.NADA.DATA"),
        ("proc sql; create table OTRA.R as select 1 as X from VENTAS.DIARIO; quit;", "OTRA"),
        (
            "proc sql; create table R as select * from VENTAS.DIARIO where PRODUCTO = 1; quit;",
            "different data types",
        ),
        ("proc sql; create table R as select a, from VENTAS.DIARIO; quit;", "sintaxis"),
        (
            "proc sql; create table R as select lag(UNIDADES) as X from VENTAS.DIARIO; quit;",
            "LAG",
        ),
        ("data x; set y; run;", "sólo entiende PROC SQL"),
        ("proc sort data=VENTAS.DIARIO; by FECHA; run;", "PROC SORT"),
        ("%macro m; proc sql; quit; %mend;", "%MACRO"),
        ("select 1 from x;", "out of proper order"),
    ],
)
def test_lo_que_falla_se_dice_en_la_bitacora(sesion, codigo, mensaje):
    leida = bitacora.leer(sesion.enviar(codigo))
    assert mensaje in " ".join(leida.errores)
    assert not leida.tablas


def test_lo_que_no_entiende_puede_estar_bien_en_sas(sesion):
    leida = bitacora.leer(sesion.enviar("data x; set VENTAS.DIARIO; run;"))
    assert "puede ser correcto" in leida.errores[0]


def test_un_error_detiene_el_resto_del_proc_y_no_toca_la_tabla(sesion):
    sesion.enviar("proc sql; create table TRABAJO.X as select * from VENTAS.PRODUCTOS; quit;")
    leida = bitacora.leer(
        sesion.enviar(
            "proc sql; create table TRABAJO.X as select NADA from VENTAS.PRODUCTOS;"
            " create table TRABAJO.Y as select * from VENTAS.PRODUCTOS; quit;"
        )
    )
    assert leida.errores and not leida.tablas
    assert [t["nombre"] for t in sesion.tablas("TRABAJO")] == ["X"]
    assert len(sesion.leer("TRABAJO", "X")) == 3


def test_macros(sesion):
    leida = bitacora.leer(
        sesion.enviar(
            "%let desde = '05JAN2026'd;\n%let t = DIARIO;\n"
            "proc sql; create table R as select FECHA, \"&t\" as D, '&t' as S "
            "from VENTAS.&t. where FECHA >= &DESDE; quit;"
        )
    )
    assert leida.sirve
    df = sesion.leer("WORK", "R")
    assert len(df) == 3 and df["D"].iloc[0] == "DIARIO" and df["S"].iloc[0] == "&t"
    leida = bitacora.leer(sesion.enviar("proc sql; create table R as select &falta; quit;"))
    assert "macro_sin_resolver" in [r.regla for r in leida.bloqueos]


def test_select_into_llena_una_macro_y_no_muestra_filas(sesion):
    texto = sesion.enviar(
        "proc sql; select PRODUCTO into :lista separated by '-' from VENTAS.PRODUCTOS; quit;\n"
        "%put lista=&lista;"
    )
    assert "lista=A-B-C" in texto


def test_borrar_insertar_y_quitar_tablas(sesion):
    texto = sesion.enviar(
        "proc sql; create table TRABAJO.P as select * from VENTAS.PRODUCTOS;\n"
        "delete from TRABAJO.P where PRECIO > 2;\n"
        "insert into TRABAJO.P (PRODUCTO, PRECIO) values ('Z', .);\n"
        "insert into TRABAJO.P (PRODUCTO, PRECIO) select PRODUCTO, PRECIO from VENTAS.PRODUCTOS;\n"
        "drop table TRABAJO.NADA; quit;"
    )
    assert "1 row was deleted from TRABAJO.P" in texto
    assert "3 rows were inserted into TRABAJO.P" in texto
    assert "File TRABAJO.NADA.DATA does not exist" in texto
    assert not bitacora.leer(texto).errores
    assert sesion.leer("TRABAJO", "P")["PRODUCTO"].tolist() == ["A", "B", "Z", "A", "B", "C"]


def test_vistas_y_uniones(sesion):
    sesion.enviar(
        "proc sql; create view TRABAJO.V as select PRODUCTO, PRECIO * 2 as DOBLE "
        "from VENTAS.PRODUCTOS; quit;"
    )
    df, _ = consulta(
        sesion,
        "select PRODUCTO, DOBLE from TRABAJO.V union all "
        "select PRODUCTO, UNIDADES from VENTAS.DIARIO order by DOBLE desc",
    )
    assert len(df) == 7 and df["DOBLE"].iloc[0] == 6
    assert sesion.tablas("TRABAJO")[0]["tipo"] == "VIEW"


def test_los_tipos_llegan_como_desde_sas(sesion):
    df = sesion.leer("VENTAS", "DIARIO")
    assert pd.api.types.is_datetime64_any_dtype(df["FECHA"])
    assert df["MOMENTO"].iloc[2] == pd.Timestamp("2026-01-31 23:59:59")
    assert pd.isna(df["MOMENTO"].iloc[3]) and pd.isna(df["PRODUCTO"].iloc[3])
    assert df["UNIDADES"].dtype == float
    vacia = sesion.leer("VENTAS", "DIARIO", ["fecha", "Producto"], donde="UNIDADES > 100")
    assert vacia.empty and list(vacia.columns) == ["FECHA", "PRODUCTO"]
    assert pd.api.types.is_datetime64_any_dtype(vacia["FECHA"])


def test_leer_algo_que_no_existe_dice_donde_mirar(sesion):
    with pytest.raises(ErrorSAS, match="No existe VENTAS.NADA") as error:
        sesion.leer("VENTAS", "NADA")
    assert "VENTAS (2 tablas)" in error.value.que_hacer
    with pytest.raises(ErrorSAS, match="no tiene las columnas X"):
        sesion.leer("VENTAS", "DIARIO", ["X"])
    with pytest.raises(ErrorSAS, match="no existe"):
        sesion.tablas("OTRA")


def test_catalogo_de_tablas(sesion):
    assert sesion.librerias() == ["TRABAJO", "VENTAS", "WORK"]
    diario = sesion.tablas("ventas")[0]
    assert (diario["nombre"], diario["filas"], diario["etiqueta"]) == (
        "DIARIO",
        4,
        "Ventas del día",
    )
    assert sesion.existe("VENTAS", "productos") and not sesion.existe("VENTAS", "NADA")
    df, _ = consulta(
        sesion, "select name, type from dictionary.columns where memname = 'PRODUCTOS'"
    )
    assert df["type"].tolist() == ["char", "num"]


def test_work_se_borra_al_cerrar_y_lo_demas_queda(tmp_path):
    ruta = tmp_path / "carpeta con año" / "simulado.sqlite"
    with SesionSimulada(ruta, ["TRABAJO"]) as s:
        s.subir(pd.DataFrame({"X": [1]}), "TRABAJO", "T")
        s.subir(pd.DataFrame({"X": [1]}), "WORK", "T")
    s.cerrar()  # cerrar dos veces no falla
    with SesionSimulada(ruta) as s:
        assert s.existe("TRABAJO", "T") and not s.existe("WORK", "T")
        assert s.columnas("TRABAJO", "T")[0]["tipo"] == "num"
    with pytest.raises(ErrorSAS, match="ya se cerró"):
        s.librerias()


def test_dos_sesiones_ven_los_cambios_de_la_otra(tmp_path):
    ruta = tmp_path / "s.sqlite"
    with SesionSimulada(ruta, ["TRABAJO"]) as una, SesionSimulada(ruta, ["TRABAJO"]) as otra:
        una.enviar(
            "proc sql; create table TRABAJO.A as select 1 as X from dictionary.tables; quit;"
        )
        assert otra.existe("TRABAJO", "A")


def test_base_vacia_explica_como_crear_datos(tmp_path, monkeypatch):
    monkeypatch.delenv("SAS_SIMULADO", raising=False)
    p = config.desde_dict({"sas": {"libreria_trabajo": "TRABAJO"}}, tmp_path)
    with SesionSimulada.desde_entorno(p) as s:
        assert (tmp_path / ".mlsas" / "simulado.sqlite").is_file()
        assert s.librerias() == ["TRABAJO", "WORK"]
        with pytest.raises(ErrorSAS) as error:
            s.leer("VENTAS", "DIARIO")
        assert "mlsas demo" in error.value.que_hacer
    monkeypatch.setenv("SAS_SIMULADO", str(tmp_path / "otra.sqlite"))
    with SesionSimulada.desde_entorno(None):
        assert (tmp_path / "otra.sqlite").is_file()
    monkeypatch.delenv("SAS_SIMULADO")
    with pytest.raises(ErrorSAS, match="necesita un proyecto"):
        SesionSimulada.desde_entorno(None)


def test_sin_la_base_de_practica_lo_que_falta_es_la_base(tmp_path):
    ruta = tmp_path / "s.sqlite"
    programa = "proc sql; create table R as select A from VENTAS.DIARIO; quit;"
    with SesionSimulada(ruta, ["TRABAJO"]) as s:
        s.subir(pd.DataFrame({"X": [1]}), "WORK", "T")
        registro = s.enviar(programa)
        # La extracción busca en este renglón, no en los que siguen, qué línea del programa mostrar.
        assert "VENTAS" in next(x for x in registro.splitlines() if x.startswith("ERROR"))
        [error] = bitacora.leer(registro).errores
        with pytest.raises(ErrorSAS) as sin_libreria:
            s.tablas("VENTAS")
        for texto in (error, sin_libreria.value.que_hacer):
            assert "alta la base de práctica" in texto and "SAS_SIMULADO, en .env" in texto
            assert "mlsas demo demanda practica" in texto
        assert str(ruta) in sin_libreria.value.que_hacer
        s.subir(pd.DataFrame({"X": [1]}), "DWH", "T")
        assert "Libref VENTAS is not assigned." in s.enviar(programa)
