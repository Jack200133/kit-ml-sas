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
        "NOTE: Table WORK.UN_NOMBRE_LARGO created, with 88 rows\n      and 12 columns.\n\n2   QUIT;\n"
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
    assert bitacora.leer('14         %PUT ERROR: esto es codigo;\n').errores == []


def test_las_notas_que_cambian_el_resultado_bloquean():
    b = bitacora.leer(
        "WARNING: A GROUP BY clause has been discarded because neither the SELECT clause nor the\n"
        "         optional HAVING clause of the associated table-expression referenced a summary\n"
        "         function.\n"
        "NOTE: The query requires remerging summary statistics back with the original data.\n"
        "NOTE: The execution of this query involves performing one or more Cartesian product joins\n"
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
    texto = "NOTE: The execution of this query involves performing one or more Cartesian product joins.\n"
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
