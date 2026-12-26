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
    "PROC DELETE DATA=A B LIB=WORK; RUN;",
    "PROC FEDSQL; DROP TABLE IF EXISTS a FORCE; CREATE TABLE IF NOT EXISTS work.a AS "
    "SELECT * FROM negocio.ventas; QUIT;",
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
    codigo = "DATA A; RUN; /* sin cerrar DROP TABLE X.Y;"
    assert guardia.sentencias(codigo) == [(1, "DATA A"), (1, "RUN")]


# Formas de escribir afuera sin que se note a primera vista.
ESCONDIDOS = {
    "nombre literal N": "data 'a'n NEGOCIO.B 'c'n; run;",
    "comilla en datalines": (
        "data &LIB..A; input n $; datalines;\nO'Brien\n;\nrun; proc sql; drop table "
        "NEGOCIO.V; quit;"
    ),
    "comilla escapada macro": "%let q=%str(%'); proc sql; drop table NEGOCIO.V; quit;",
    "comilla sin cerrar": "data a; x='hola; run; proc sql; drop table NEGOCIO.V; quit;",
    "let condicional": (
        "%macro m; %if 1 %then %let D=NEGOCIO; data &D..x; run; %mend; %let D=WORK; %m;"
    ),
    "let en do": "%let D=NEGOCIO; %if 0 %then %do; %let D=WORK; %end; data &D..x; run;",
    "macro antes": "%macro m; %mend;\n%m()\ndata NEGOCIO.x; set a; run;",
    "macro antes + comentario": (
        "%macro m; %mend;\n%m()\n* it's viejo;\nproc sql; drop table NEGOCIO.x; quit; %let a='b';"
    ),
    "macro servidor": "%borra_tabla(NEGOCIO.X);",
    "destino macro 1 parte": "%macro t; NEGOCIO.X %mend; data %t; set a; run;",
    "destino var 1 parte": "data _null_; call symputx('d','NEGOCIO.X'); run; data &d; set a; run;",
    "symput LIB": "data _null_; call symputx('LIB','NEGOCIO'); run; data &LIB..x; set a; run;",
    "into LIB": (
        "proc sql noprint; select 'NEGOCIO' into :LIB from a; create table &LIB..x as "
        "select 1 as a from b; quit;"
    ),
    "hash output": "data _null_; declare hash h(); rc=h.output(dataset:'NEGOCIO.X'); run;",
    "options user": "options user=NEGOCIO; data x; set a; run;",
    "libname user": "libname user '/ventas'; data x; set a; run;",
    "libname funcion": "data _null_; rc=libname('WORK','/ventas'); run;",
    "sysfunc libname": "%let rc=%sysfunc(libname(WORK,/ventas));",
    "let fdelete": "%let rc=%sysfunc(fdelete(ref));",
    "x en then": "%if 1 %then x 'rm -rf /';",
    "x con macro": "%let c=x; &c 'rm -rf /';",
    "file en then": "data _null_; if _n_=1 then file '/tmp/x.txt'; put 'a'; run;",
    "ruta fisica data": "data '/ventas/x.sas7bdat'; set a; run;",
    "ruta fisica out": "proc sort data=a out='/ventas/x'; by b; run;",
    "cntlout": "proc format cntlout=NEGOCIO.F; run;",
    "sort where out": "proc sort data=NEGOCIO.V(where=(out=1)); by x; run;",
    "data slash": "data a(where=(b/c>1)) NEGOCIO.X; set c; run;",
    "copy move": "proc copy in=NEGOCIO out=WORK move; run;",
    "datasets copy move": "proc datasets lib=work; copy in=NEGOCIO out=WORK move; quit;",
    "datasets append": "proc datasets lib=work; append base=NEGOCIO.X data=a; quit;",
    "passthrough exec": (
        "proc sql; connect to odbc(dsn=a); create table a as select * from connection "
        "to odbc (exec dbo.borra); quit;"
    ),
    "passthrough delete": (
        "proc sql; connect to odbc(dsn=a); create table a as select * from connection "
        "to odbc (delete from dbo.x); quit;"
    ),
    "truncate exec": "proc sql; execute (truncate table x) by odbc; quit;",
    "include medio": "data a; set b; run; %m %include 'x.sas';",
    "lock": "lock NEGOCIO.X;",
    "iml": "proc iml; create NEGOCIO.x from y; append from y; quit;",
    "update con opciones": "proc sql; update NEGOCIO.X(where=(a=1)) set b=1; quit;",
    "update comilla": "proc sql; update NEGOCIO.'Mi tabla'n set b=1; quit;",
    "insert opciones": "proc sql; insert into NEGOCIO.X(a) values(1); quit;",
    "coment asterisco": "* nota /* ; */ ;proc sql; drop table NEGOCIO.X; quit;",
    "dosubl let": "%let r=%sysfunc(dosubl(%nrstr(proc sql; drop table NEGOCIO.X; quit;)));",
    "modify": "data NEGOCIO.X; modify NEGOCIO.X; a=1; run;",
    "delete proc varios": "proc delete data=WORK.A NEGOCIO.B; run;",
    "catalog": "proc catalog c=NEGOCIO.formats kill; run;",
    "ods document": "ods document name=NEGOCIO.doc(write);",
    "proc printto": "proc printto log='x'; run;",
    "out con espacio": "proc means data=a; output out = NEGOCIO . M sum=; run;",
    "codigo en variable": "%let cod=proc delete data=NEGOCIO.X; &cod; run;",
    "store": "proc reg data=a; model y=x; store out=NEGOCIO.m; run;",
    "store2": "proc logistic data=a; model y=x; store NEGOCIO.m; run;",
    "score code": "proc logistic data=a; model y=x; code file='/tmp/a.sas'; run;",
    "comentario anidado": "/* a /* b */ proc sql; drop table NEGOCIO.X; /* */ quit;",
    "dm": "dm 'log; file x' ;",
    "ds2": "proc ds2; data NEGOCIO.X(overwrite=yes); method run(); set a; end; enddata; run; quit;",
    "tras do": "data _null_; do; x=1; end; run; %do_algo data NEGOCIO.X; run;",
    "crlf": "proc sql;\r\ndrop\r\ntable\r\nNEGOCIO.X;\r\nquit;",
    "nbsp": "proc sql; drop table NEGOCIO.X; quit;",
    "cr suelto comentario": (
        "proc sql; create table a as select 1 from b; *x\n;drop table NEGOCIO.X;"
    ),
    "delete lib": "proc delete lib=NEGOCIO data=movimientos; run;",
    "delete library al final": "proc delete data=a(gennum=all) b library = NEGOCIO; run;",
    "copy outlib": "proc copy in=TRABAJO outlib=NEGOCIO; run;",
    "copy outdd": "proc datasets lib=TRABAJO; copy outdd=NEGOCIO; quit;",
    "copy inlib move": "proc datasets lib=TRABAJO; copy inlib=NEGOCIO out=TRABAJO move; quit;",
    "copy con if": "proc datasets lib=TRABAJO; copy %if 1 %then out=NEGOCIO; ; quit;",
    "catalog copy move": "proc catalog c=TRABAJO.a; copy in=NEGOCIO.f out=TRABAJO.f move; quit;",
    "dos librerias": "proc datasets dd=TRABAJO lib=NEGOCIO kill; quit;",
    "contents out": "proc datasets lib=TRABAJO; contents data=_all_ out=NEGOCIO.lista; quit;",
    "create if not exists": "proc fedsql; create table if not exists NEGOCIO.a (x int); quit;",
    "create or replace": "proc fedsql; create or replace view NEGOCIO.a as select 1; quit;",
    "create temporary": "proc sql; create global temporary table NEGOCIO.a (x int); quit;",
    "drop if exists": "proc fedsql; drop table if exists NEGOCIO.a; quit;",
    "drop entre comillas": 'proc fedsql; drop table "NEGOCIO"."a"; quit;',
    "tabla entre comillas": 'proc fedsql; create table NEGOCIO."a" (x int); quit;',
    "create en una ruta": "proc sql; create table '/ventas/x' as select 1 as a from b; quit;",
    "alter view": "proc sql; alter view NEGOCIO.a drop x; quit;",
    "etiqueta de macro": "%macro m; %goto fin; %fin: data NEGOCIO.x; set a; run; %mend; %m",
    "etiqueta y macro ajena": "%macro m; %goto fin; %fin: %borra(NEGOCIO.x); %mend; %m",
    "etiqueta de datos": "data _null_; goto fin; fin: file '/tmp/x.txt'; put 'a'; run;",
    "unquote": "%unquote(%str(dr)op) table NEGOCIO.X;",
}

NORMALES = {
    "nombres EG": (
        "PROC SQL; CREATE TABLE &LIB..'Mi tabla'n AS SELECT t.'Año venta'n, t.b "
        "LABEL='O' FROM NEGOCIO.'Tabla 1'n t; QUIT;"
    ),
    "bucle": "%macro m; %do i=1 %to 3; data T_&i; set NEGOCIO.V_&i; run; %end; %mend; %m;",
    "macro param": (
        "%macro crea(mes); proc sql; create table &LIB..V_&mes as select * from "
        "NEGOCIO.V_&mes; quit; %mend; %crea(1); %crea(2)"
    ),
    "suma x": "data a; set b; x+1; x=2; x{1}=3; run;",
    "outlet": (
        "proc sql; create table &LIB..a as select a.x from NEGOCIO.v a, NEGOCIO.o b "
        "where a.outlet = b.outlet and a.out=b.out; quit;"
    ),
    "data total_out": "data &LIB..a; set NEGOCIO.v; out=c.d; where fecha_out='01JAN2020'd; run;",
    "datalines": "data &LIB..mapa; input a $ b $; datalines;\nN Norte\nS Sur\n;\nrun;",
    "datalines con apostrofe": (
        "data &LIB..mapa; input a $ b $; datalines;\nN O'Higgins\n;\nrun; proc sql; "
        "create table &LIB..x as select 1 as a from a; quit;"
    ),
    "autocall estandar": "%let a=%trim(%left(&CORTE)); %let b=%lowcase(X); %put &a;",
    "let sysfunc": (
        "%let M=%sysfunc(intnx(month,&HASTA,-1),yymmn6.); proc sql; create table "
        "&LIB..a as select * from NEGOCIO.V_&M; quit;"
    ),
    "delete en data": "data &LIB..a; set NEGOCIO.v; if x<0 then delete; else y=1; run;",
    "update data": "data &LIB..a; update NEGOCIO.m NEGOCIO.t; by id; run;",
    "with passthrough": (
        "proc sql; connect to odbc(dsn=a); create table &LIB..a as select * from "
        "connection to odbc (with q as (select 1 a) select * from q); quit;"
    ),
    "macro call then data": "%macro m; %mend;\n%m()\ndata &LIB..x; set NEGOCIO.x; run;",
    "into nuevo": (
        "proc sql noprint; select max(f) into :ult trimmed from NEGOCIO.V; create "
        "table &LIB..x as select * from NEGOCIO.V where f=&ult; quit;"
    ),
    "coment ingles": (
        "* don't worry;\nproc sql; create table &LIB..x as select 1 as a from b; quit;"
    ),
    "libname": "libname NEGOCIO oracle path=x schema=y;",
    "lock_col": "data a; set b; lock=1; run;",
    "ciclo con by": (
        "data &LIB..a; set NEGOCIO.v; array v{*} m1-m12;\ndo i = 1 to dim(v) by 3; v{i}=0; end;\n"
        "select (x); when (1) do j = 1 to ceil(x) by paso; y+1; end; otherwise; end; run;"
    ),
    "goto": (
        "%macro paso;\n%if &HORIZONTE = 0 %then %goto fin;\n"
        "data &LIB..a; set NEGOCIO.v; run;\n%fin:\n* don't worry;\n%mend paso;\n%paso\n"
        "data &LIB..b; set NEGOCIO.v; if x then goto sale; y=1; sale: * it's todo; run;"
    ),
    "contents de datasets": (
        "proc datasets lib=TRABAJO nolist; contents data=_all_ out=lista noprint;\n"
        "change base=base_vieja; modify lista; rename out=salida; label out='Salida'; quit;"
    ),
    "columna outlet": (
        "proc freq data=NEGOCIO.v; where outlet='S'; label outlet='Punto de venta';\n"
        "tables outlet / out=&LIB..f(where=(outlet='S')); run;"
    ),
}

EN_TRABAJO = {"LIB": "TRABAJO", "CORTE": "202601", "HASTA": "'31JAN2026'd"}


@pytest.mark.parametrize("caso", ESCONDIDOS)
def test_encuentra_lo_que_escribe_afuera_aunque_este_escondido(caso):
    assert motivos(ESCONDIDOS[caso], ["TRABAJO"], EN_TRABAJO)


@pytest.mark.parametrize("caso", NORMALES)
def test_no_frena_programas_normales(caso):
    assert motivos(NORMALES[caso], ["TRABAJO"], EN_TRABAJO) == []


def test_dice_que_tabla_borra_proc_delete_con_la_libreria_aparte():
    codigo = "proc delete lib=ventas data=a otra.b; run;"
    assert guardia.destinos(codigo) == [
        ("borra una tabla", "VENTAS.A"),
        ("borra una tabla", "OTRA.B"),
    ]


def test_una_comilla_abierta_dice_donde():
    (bloqueo,) = guardia.revisar("data a;\nx = 'hola;\nrun;", ["WORK"], {})
    assert bloqueo.linea == 2 and "comilla" in bloqueo.motivo


def test_el_motivo_no_repite_la_clave():
    (bloqueo,) = guardia.revisar("libname WORK oracle user=a password='Secreta123';", ["WORK"], {})
    assert "Secreta123" not in str(bloqueo)
