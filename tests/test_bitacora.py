import pytest

from mlsas.sas import bitacora


def test_cuenta_filas_en_ingles_y_en_espanol():
    b = bitacora.leer(
        "1    PROC SQL;\n"
        "NOTE: Table WORK.VENTAS created, with 1200 rows and 5 columns.\n"
        "NOTE: The data set WORK.BASE has 10 observations and 3 variables.\n"
        "NOTA: La tabla WORK.CLIENTES se ha creado con 7 filas y 2 columnas.\n"
    )
    assert b.filas_de("VENTAS") == (1200, 5)
    assert b.filas_de("work.base") == (10, 3)
    assert b.filas_de("CLIENTES") == (7, 2)
    assert b.filas_de("OTRA") is None
    assert b.sirve


def test_une_las_notas_partidas_en_varias_lineas():
    b = bitacora.leer(
        "NOTE: Table WORK.UN_NOMBRE_LARGO created, with 88 rows\n      and 12 columns.\n\n"
        "2   QUIT;\n"
    )
    assert b.filas_de("UN_NOMBRE_LARGO") == (88, 12)


def test_leer_filas_de_una_tabla_no_cuenta_como_crearla():
    b = bitacora.leer("NOTE: There were 50 observations read from the data set LIB.VENTAS.\n")
    assert b.tablas == {}


def test_detecta_errores_con_y_sin_codigo():
    b = bitacora.leer(
        "ERROR: File LIB.NO_EXISTE.DATA does not exist.\n"
        "ERROR 22-322: Syntax error, expecting one of the following: ;, (, ',',\n"
        "              ANSIMISS, AS.\n"
    )
    assert len(b.errores) == 2
    assert b.errores[1].startswith("[22-322] Syntax error")
    assert "ANSIMISS" in b.errores[1]
    assert not b.sirve


def test_un_put_en_el_codigo_no_es_un_error():
    assert bitacora.leer("14         %PUT ERROR: esto es codigo;\n").errores == []


def test_las_notas_que_cambian_el_resultado_bloquean():
    b = bitacora.leer(
        "WARNING: A GROUP BY clause has been discarded because neither the SELECT clause nor the\n"
        "         optional HAVING clause of the associated table-expression referenced a summary\n"
        "         function.\n"
        "NOTE: The query requires remerging summary statistics back with the original data.\n"
        "NOTE: The execution of this query involves performing one or more "
        "Cartesian product joins\n"
        "      that can not be optimized.\n"
        "NOTE: Variable salod is uninitialized.\n"
    )
    assert [r.regla for r in b.bloqueos] == [
        "group_by_descartado",
        "remezcla",
        "cartesiano",
        "variable_sin_inicializar",
    ]
    assert not b.sirve
    assert all(r.porque for r in b.bloqueos)


def test_los_avisos_no_bloquean_y_los_desconocidos_se_informan():
    b = bitacora.leer(
        "WARNING: La variable periodo ya existe en el archivo WORK.BASE.\n"
        "WARNING: Algo que ninguna regla conoce.\n"
    )
    assert b.sirve
    assert [r.regla for r in b.avisos] == ["columna_repetida", "otro_aviso"]


def test_se_puede_permitir_un_aviso_por_regla_o_por_texto():
    texto = (
        "NOTE: The execution of this query involves performing one or more "
        "Cartesian product joins.\n"
    )
    assert not bitacora.leer(texto).sirve
    assert bitacora.leer(texto, permitidos=["cartesiano"]).sirve
    assert bitacora.leer(texto, permitidos=["more cartesian product"]).sirve


def test_limpiar_quita_claves_y_filas_de_datos():
    limpio = bitacora.limpiar(
        "NOTE: Invalid numeric data, monto='abc' , at line 3 column 5.\n"
        "RULE:      ----+----1----+----2\n"
        "id=123 nombre=Ana monto=. _ERROR_=1 _N_=7\n"
        "LIBNAME x ORACLE USER=yo PASSWORD='secreta' PATH=p;\n"
        "options emailpw={SAS002}AB12CD34;\n"
    )
    assert "Ana" not in limpio
    assert "secreta" not in limpio
    assert "AB12CD34" not in limpio
    assert "Invalid numeric data" in limpio


@pytest.mark.parametrize(
    "linea",
    [
        "12   %let clave=PRIVADO1;",
        "12   %let contrasena_ora=PRIVADO; %let pwd_ora='PRIVADO';",
        "12   call symputx('clave', 'PRIVADO1');",
        "12   %conecta(ventas, clave=PRIVADO1);",
        "12   proc pwencode in='PRIVADO'; run;",
        "12   data a(alter=PRIVADO); set b(read=PRIVADO encryptkey=PRIVADO); run;",
        '12   libname a odbc noprompt="uid=yo;pwd=PRIVADO PRIVADO;server=x";',
        "SYMBOLGEN:  Macro variable CLAVE resolves to PRIVADO1",
        "MLOGIC(CONECTA):  Parameter PWD has value PRIVADO",
    ],
)
def test_sin_claves_tapa_las_formas_comunes(linea):
    limpia = bitacora.limpiar(linea)
    assert "PRIVADO" not in limpia and "<oculto>" in limpia


@pytest.mark.parametrize(
    "linea",
    [
        "12   %let clave=id_cliente; %let claves = id_cliente, mes; %let n=12;",
        "12   where a.clave=b.clave and clave='A1' and read=1;",
        "12   %cruza(ventas, clave=id_cliente);",
        "12   %if (clave=1) %then %put clave=1;",
        '12   libname a odbc noprompt="uid=yo;server=x" schema=dbo;',
        "SYMBOLGEN:  Macro variable CLAVE resolves to id_cliente",
    ],
)
def test_sin_claves_deja_el_codigo_normal(linea):
    assert bitacora.limpiar(linea) == linea


@pytest.mark.parametrize(
    "mensaje",
    [
        "NOTE: Invalid numeric data, NOMBRE='Ana Ruiz' , at line 3 column 5.",
        "NOTE: Invalid argument to function INPUT('Ana Ruiz',8.) at line 4 column 9.",
        "ERROR: CLI cursor fetch error: Conversion failed when converting the varchar value "
        "'Ana Ruiz' to data type int.",
        "WARNING: The value 'Ana Ruiz'\n         is not valid.",
    ],
)
def test_un_mensaje_no_repite_el_dato_de_una_persona(mensaje):
    b = bitacora.leer(mensaje)
    dicho = " ".join([*b.errores, *(r.linea for r in b.riesgos)])
    assert dicho and "Ruiz" not in dicho
    assert "Ruiz" not in bitacora.para_guardar(mensaje, "")


def test_los_nombres_que_ayudan_a_corregir_se_conservan():
    b = bitacora.leer(
        "ERROR: File VENTAS.FACTURAS.DATA does not exist.\nERROR: No está 'Mi tabla'n."
    )
    assert b.errores == ["File VENTAS.FACTURAS.DATA does not exist.", "No está 'Mi tabla'n."]


def test_la_bitacora_guardada_no_trae_lo_que_escribio_un_put():
    codigo = "data a;\n  set b;\n  put nombre;\nrun;"
    texto = (
        "12         data a;\n13           set b;\n14           put nombre;\n15         run;\n\n"
        "Ana Ruiz\n4021 Luis Mora\n   Eva Sol\n\n"
        "NOTE: The data set WORK.A has 3 observations and 1 variables.\n"
        "NOTE: DATA statement used (Total process time):\n"
        "      real time           0.01 seconds\n      cpu time            0.01 seconds\n"
    )
    limpia = bitacora.para_guardar(texto, codigo)
    assert not any(x in limpia for x in ("Ruiz", "Mora", "Sol"))
    for queda in ("put nombre;", "WORK.A has 3 observations", "real time", "cpu time"):
        assert queda in limpia
