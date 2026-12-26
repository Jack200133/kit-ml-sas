import pytest

from mlsas.errores import ErrorGuardia
from mlsas.sas import guardia

VALORES = {"LIB": "WORK", "CORTE": "202601"}


def motivos(codigo, escribibles=("WORK",), valores=VALORES):
    return [b.motivo for b in guardia.revisar(codigo, escribibles, valores)]


PERMITIDOS = [
    "PROC SQL; CREATE TABLE &LIB..BASE AS SELECT * FROM NEGOCIO.VENTAS; QUIT;",
    "PROC SQL; CREATE TABLE BASE AS SELECT * FROM NEGOCIO.VENTAS; DROP TABLE BASE; QUIT;",
    "DATA WORK.A(KEEP=x) B; SET NEGOCIO.VENTAS(WHERE=(x>1)); OUTPUT A; RUN;",
    "DATA _NULL_; SET NEGOCIO.VENTAS; PUT 'drop table negocio.ventas'; RUN;",
    "PROC SORT DATA=NEGOCIO.VENTAS OUT=WORK.V; BY id; RUN;",
    "PROC MEANS DATA=NEGOCIO.VENTAS NOPRINT; CLASS id; OUTPUT OUT=WORK.M SUM=; RUN;",
    "PROC DATASETS LIB=WORK NOLIST; DELETE A B; QUIT;",
    "LIBNAME NEGOCIO ORACLE PATH=x SCHEMA=y ACCESS=READONLY;",
    "%LET X = 5; PROC SQL; CREATE TABLE WORK.A AS SELECT * FROM NEGOCIO.T WHERE n = &X; QUIT;",
    "/* DROP TABLE NEGOCIO.VENTAS; */ * DELETE FROM NEGOCIO.VENTAS;",
    "PROC TRANSPOSE DATA=NEGOCIO.V OUT=WORK.T PREFIX=m_; BY id; RUN;",
    "PROC SQL; SELECT COUNT(*) INTO :n FROM NEGOCIO.VENTAS WHERE nota = 'x; drop table a.b'; QUIT;",
    "PROC SQL; CONNECT TO ORACLE (PATH=p); CREATE TABLE WORK.A AS SELECT * FROM "
    "CONNECTION TO ORACLE (SELECT * FROM esquema.t); DISCONNECT FROM ORACLE; QUIT;",
    "PROC FREQ DATA=NEGOCIO.VENTAS; TABLES a*b / OUT=WORK.F; RUN;",
]

BLOQUEADOS = [
    "PROC SQL; CREATE TABLE NEGOCIO.BASE AS SELECT 1 AS x FROM NEGOCIO.VENTAS; QUIT;",
    "PROC SQL; DROP TABLE WORK.A, NEGOCIO.VENTAS; QUIT;",
    "proc sql; delete from negocio.ventas where 1=1; quit;",
    "PROC SQL; DELETE * FROM NEGOCIO.VENTAS; QUIT;",
    "PROC SQL; INSERT INTO NEGOCIO.VENTAS SELECT * FROM WORK.A; QUIT;",
    "PROC SQL; UPDATE NEGOCIO.VENTAS SET x = 0; QUIT;",
    "PROC SQL; ALTER TABLE NEGOCIO.VENTAS DROP x; QUIT;",
    "DATA NEGOCIO.VENTAS; SET NEGOCIO.VENTAS; RUN;",
    "DATA WORK.A NEGOCIO.B(DROP=x); SET WORK.C; RUN;",
    "PROC SORT DATA=NEGOCIO.VENTAS; BY id; RUN;",
    "PROC APPEND BASE=NEGOCIO.VENTAS DATA=WORK.A; RUN;",
    "PROC DATASETS LIB=NEGOCIO KILL; QUIT;",
    "PROC DATASETS LIBRARY=NEGOCIO NOLIST; DELETE VENTAS; QUIT;",
    "PROC DELETE DATA=NEGOCIO.VENTAS; RUN;",
    "PROC COPY IN=WORK OUT=NEGOCIO; RUN;",
    "PROC DATASETS LIB=WORK; COPY OUT=NEGOCIO; QUIT;",
    "PROC MEANS DATA=WORK.A; OUTPUT OUT=NEGOCIO.M SUM=; RUN;",
    "ODS OUTPUT Moments=NEGOCIO.M;",
    "%LET D = NEGOCIO; PROC SQL; CREATE TABLE &D..X AS SELECT 1 AS a FROM WORK.A; QUIT;",
    "PROC SQL; CREATE TABLE &DESCONOCIDA..X AS SELECT 1 AS a FROM WORK.A; QUIT;",
    "LIBNAME WORK '/tmp/otra';",
    "X 'rm -rf /';",
    "DATA _NULL_; CALL SYSTEM('dir'); RUN;",
    "DATA _NULL_; CALL EXECUTE('proc sql; drop table negocio.x; quit;'); RUN;",
    "FILENAME salida PIPE 'curl http://x';",
    "%INCLUDE '/programas/otro.sas';",
    "PROC EXPORT DATA=NEGOCIO.VENTAS OUTFILE='/tmp/x.csv' DBMS=CSV; RUN;",
    "DATA _NULL_; FILE '/tmp/x.txt'; PUT 'a'; RUN;",
    "ODS HTML FILE='/tmp/x.html';",
    "PROC SQL; CONNECT TO ORACLE (PATH=p); EXECUTE (DROP TABLE t) BY ORACLE; QUIT;",
]


@pytest.mark.parametrize("codigo", PERMITIDOS)
def test_deja_pasar_lo_que_solo_lee_o_escribe_en_work(codigo):
    assert motivos(codigo) == []


@pytest.mark.parametrize("codigo", BLOQUEADOS)
def test_bloquea_lo_que_escribe_afuera(codigo):
    assert motivos(codigo), codigo


def test_una_libreria_autorizada_si_se_puede_escribir():
    codigo = "PROC SQL; CREATE TABLE PERSONAL.BASE AS SELECT * FROM NEGOCIO.VENTAS; QUIT;"
    assert motivos(codigo)
    assert motivos(codigo, escribibles=("WORK", "PERSONAL")) == []


def test_dice_la_linea_y_que_hacer():
    codigo = "/* encabezado\n   de dos lineas */\nPROC SQL;\n  DROP TABLE NEGOCIO.VENTAS;\nQUIT;\n"
    (bloqueo,) = guardia.revisar(codigo, {"WORK"}, {})
    assert bloqueo.linea == 4
    with pytest.raises(ErrorGuardia) as error:
        guardia.exigir(codigo, {"WORK"}, {}, nombre="01_ventas.sas")
    assert "01_ventas.sas" in str(error.value)
    assert "línea 4" in str(error.value)


def test_un_comentario_sin_cerrar_no_esconde_codigo_ejecutable():
    # SAS también lo trataría como comentario hasta el final: no hay nada que ejecutar.
    assert guardia.sentencias("DATA A; RUN; /* sin cerrar DROP TABLE X.Y;") == [(1, "DATA A"), (1, "RUN")]
