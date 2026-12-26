"""Consejos sobre el código: que señalen el error real y no molesten con código correcto."""

from __future__ import annotations

import pytest

from mlsas.sas import consejos

UNIDAS = "from V.A a left join V.B b on a.K = b.K"


def sql(select: str) -> str:
    return f"proc sql;\n  create table &LIB..X as\n  {select};\nquit;\n"


def reglas(codigo: str) -> list[str]:
    return [h.mensaje.split(":")[0] for h in consejos.revisar(codigo)]


@pytest.mark.parametrize(
    ("regla", "codigo"),
    [
        ("fecha_sistema", sql("select A from V.T where F <= today()")),
        ("fecha_sistema", "%let HOY = &sysdate9;"),
        ("macro_del_kit", "%let CORTE = 202601;\n" + sql("select A from V.T")),
        ("macro_entre_comillas", sql("select A from V.T where P = '&CORTE'")),
        ("macro_entre_comillas", sql('select A from V.T where F <= "&HASTA"d')),
        ("limite_de_prueba", "data X; set V.T(obs=100); run;"),
        ("limite_de_prueba", "proc sql inobs=1000; create table X as select A from V.T; quit;"),
        ("clave_escrita", "libname V oracle user=x password=NoEsReal1;"),
        ("clave_escrita", "libname V oracle user=x pw='{SAS002}0123456789ABCDEF';"),
        ("coma_antes_from", sql("select A, B,\n  from V.T")),
        ("like_comillas_dobles", sql('select A from V.T where N like "%AGUA%"')),
        ("agrupa_sin_resumir", sql("select A from V.T group by A")),
        ("comentario_abierto", "/* nota *\n" + sql("select A from V.T")),
        ("mensaje_con_datos", "data _null_; set V.T; putlog 'ERROR: repetido ' ID=; run;"),
        ("fecha_a_mano", sql("select A from V.T where F >= '01JAN2026'd")),
        ("fecha_a_mano", sql("select A from V.T where PERIODO = 202601")),
        ("ruta_fija", "libname V 'C:\\datos';"),
        ("ruta_fija", "libname V '\\\\equipo\\datos';"),
        ("llave_por_prefijo", sql("select A from V.A a, V.B b where a.K =: b.K")),
        ("llave_por_prefijo", sql("select A from V.A a join V.B b on substr(a.K, 1, 4) = b.K")),
        ("having_max", sql("select K, F from V.T group by K having F = max(F)")),
        ("todo_de_dos_tablas", sql(f"select a.*, b.* {UNIDAS}")),
        ("distinct_todo", sql("select distinct * from V.T")),
        ("misma_tabla", "data VENTAS;\n  set VENTAS;\nrun;"),
        ("izquierda_anulada", sql(f"select a.K {UNIDAS} where b.Z > 1")),
        ("cuenta_su_llave", sql("select K, count(distinct K) as N from V.T group by K")),
        ("tope_con_hora", sql("select A from V.T where F >= &DESDE_DT and F <= &HASTA_DT")),
        ("edad_con_intck", "data X; set V.T; EDAD = intck('year', NACIO, FECHA); run;"),
        ("maximo_por_error", "data X; set V.T; if A <> B then C = 1; run;"),
        ("let_sin_sysfunc", "%let ANTES = intnx('month', X, -1);"),
        ("orden_inseguro", sql("select monotonic() as N from V.T")),
    ],
)
def test_cada_regla_encuentra_su_error(regla, codigo):
    assert reglas(codigo) == [regla]


@pytest.mark.parametrize(
    "codigo",
    [
        sql("select A, sum(B) as B from V.T where F between &DESDE and &HASTA group by A"),
        sql("select A from V.T where F >= &DESDE_DT and F < &HASTA_DT"),
        sql("select A from V.T where P = \"&CORTE\" and N like '%AGUA%'"),
        sql("select A from V.T where P = &HASTA_AAAAMM and MONTO > 150000 and C = 199"),
        sql("select A from connection to X (select A from T where P = %bquote('&CORTE'))"),
        sql(
            "select intnx('week.2', &CORTE_FIN, 1, 'b') as F, \"x\" as X, &HASTA as H, \"y\" as Y"
            " from V.T"
        ),
        sql(f"select a.K {UNIDAS} where b.K is missing"),  # sin pareja, a propósito
        sql(f"select a.K, b.* {UNIDAS} where a.Z > 1"),
        sql("select K, count(distinct Z) as N from V.T group by K"),
        sql("select K, max(F) as F from V.T group by K having count(*) > 1"),
        sql("select substr(K, 1, 4) as GRUPO from V.T where A <> B"),
        "%let INICIO = '01JAN2024'd;\n%let ANTES = %sysfunc(intnx(month, 24000, -1));",
        "data X; set V.T(firstobs=2); MESES = intck('month', A, B); run;",
        "data X; set V.T; EDAD = intck('year', NACIO, FECHA, 'c'); run;",
        "libname V oracle user=x password=&CLAVE;",
        "%let CORTE = 202601; * prueba a mano, sin la librería del kit;",
        "* no usa today() ni obs=10;\n/* where P = 202601, from */\n" + sql("select A from V.T"),
        "/* el año d'antes */\n" + sql("select A from V.T"),
    ],
)
def test_no_molesta_con_codigo_correcto(codigo):
    assert reglas(codigo) == []


def test_un_hallazgo_por_regla_con_sus_lineas():
    codigo = sql(
        "select A,\n    case when F >= '01JAN2026'd then 1 end as X,\n    202512 as P\nfrom V.T"
    )
    [h] = consejos.revisar(codigo)
    assert h.gravedad == "aviso" and h.donde == "líneas 4, 5"
    assert "sas.parametros" in h.que_hacer
    muchas = "\n".join(["x = '01JAN2026'd;"] * 8)
    assert consejos.revisar(muchas)[0].donde == "líneas 1, 2, 3, 4, 5 y 3 más"


def test_se_acepta_a_proposito_con_un_motivo():
    malo = sql("select A from V.T where F <= today()")
    assert reglas("/* mlsas-permitir: fecha_sistema es un inventario del día */\n" + malo) == []
    assert reglas("/* MLSAS-PERMITIR: FECHA_SISTEMA\n   es un inventario */\n" + malo) == []
    # Aceptar una regla no acepta las demás.
    otra = "/* mlsas-permitir: having_max los empates valen */\n" + malo
    assert reglas(otra) == ["fecha_sistema"]


def test_un_permiso_mal_escrito_se_avisa():
    malo = sql("select A from V.T where F <= today()")
    [permiso, regla] = consejos.revisar("/* mlsas-permitir: fecha_sistema */\n" + malo)
    assert "falta el motivo" in permiso.mensaje and regla.gravedad == "error"
    [permiso, _] = consejos.revisar("/* mlsas-permitir: fecha_sistma porque sí */\n" + malo)
    assert permiso.que_hacer == "¿Quisiste escribir 'fecha_sistema'?"


@pytest.mark.parametrize(
    "codigo",
    [
        "%let A = 1; %global G; x = &A + &g + &CORTE;",
        "proc sql; select a, b into :UNA, :OTRA trimmed from V.T; quit; x = &UNA&OTRA;",
        "data _null_; call symputx('MAX', x); call symput(\"MIN\", y); run; z = &MAX - &MIN;",
        "%macro m(t, corte=&HASTA); %do j = 1 %to 3; a = &j; b = &&v&i; c = &t; %end; %mend;",
        "%if %symexist(AMBIENTE) %then %let X = &AMBIENTE;",
        'a = \'P&LANT\'; b = "R&D"; d = "&SYSDATE9"d; n = &SQLOBS; p = "&_CLIENTPROJECTPATH";',
        "/* usa &OTRA_COSA */ x = 1;",
        "proc sql; select a into :MES1-:MES12 from V.T; quit; x = &MES1 + &MES12;",
        "data _null_; call symputx(cats('V', _n_), x); run; y = &V1 + &V20;",
        "data _null_; call symput('W' || left(put(_n_, 3.)), x); run; y = &W2;",
        "%do i = 1 %to 3; %let Y&i = &i; %end; x = &Y1 + &Y3;",
        "%macro f(sep=%str(,), otra=2); x = &otra; y = &sep; %mend;",
    ],
)
def test_reconoce_las_macros_que_define_el_programa(codigo):
    assert consejos.sin_definir(codigo, consejos.MACROS_DEL_KIT) == []


def test_una_macro_que_nadie_define_se_avisa():
    """SAS sólo lo dice al correr, y sin nombrar el parámetro que faltó escribir."""
    codigo = sql("select A from V.T\nwhere F >= &DEZDE and P > &CAMBIO and Q > &cambio.")
    [falta, parecida] = sorted(
        consejos.sin_definir(codigo, consejos.MACROS_DEL_KIT), key=lambda h: h.mensaje
    )
    assert falta.gravedad == "aviso" and falta.mensaje.startswith("&CAMBIO no está definida")
    assert "sas.parametros (CAMBIO: valor)" in falta.que_hacer and falta.donde == "línea 4"
    assert parecida.que_hacer == "¿Quisiste escribir &DESDE?"


def test_todas_las_reglas_explican_por_que_y_como():
    nombres = [r.nombre for r in consejos.REGLAS]
    assert len(set(nombres)) == len(nombres)
    for regla in consejos.REGLAS:
        assert regla.gravedad in ("error", "aviso")
        assert len(regla.porque) > 20 and len(regla.que_hacer) > 5, regla.nombre
