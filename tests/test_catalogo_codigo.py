"""Revisar programas SAS contra el catálogo, buscar fugas y los comandos de ``mlsas catalogo``."""

from __future__ import annotations

import json
import subprocess

import pytest
from test_catalogo_fichas import FACTURAS, REVISADA, anotar, carpeta, reescribir  # noqa: F401

from mlsas import cli, extraccion
from mlsas.catalogo import automatico, fugas, importar, revisar_codigo

T = "VENTAS.FACTURAS_DET"
CORTE = "FECHA_FACTURA between '01NOV2026'd and '30NOV2026'd"


@pytest.fixture(autouse=True)
def _catalogo(carpeta):  # noqa: F811
    return carpeta


def revisar(codigo: str, gravedad: str = "") -> list[str]:
    hallazgos = revisar_codigo(None, codigo)
    return [f"{h.donde}: {h.mensaje}" for h in hallazgos if gravedad in ("", h.gravedad)]


# --- revisar_codigo -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "codigo",
    [
        f"proc sql; create table work.x as select PRODUCTO, sum(MONTO) as M from {T} "
        f"where {CORTE} group by PRODUCTO; select * from work.x; quit;",
        f"proc sql; select count(*) from {T} f where f.{CORTE}; quit;",
        f"data work.x; set {T}(keep=PRODUCTO FECHA_FACTURA); where {CORTE}; run;",
        f"data work.x; set {T}(where=({CORTE})); drop NOMBRE_CLIENTE; run;",
        f"proc sql; select FECHA_FACTURA, count(*) as n from {T} group by FECHA_FACTURA; quit;",
        f"/* {T}.NOMBRE_CLIENTE */ proc contents data={T}; run;",
        f"proc sql; select MONTO from {T} where {CORTE} and MONTO < 5 and MONTO is not missing; "
        "quit;",
        "proc print data=sashelp.class; run;",
    ],
)
def test_un_programa_correcto_no_tiene_hallazgos(codigo):
    assert revisar(codigo) == []


@pytest.mark.parametrize(
    "codigo",
    [
        f"proc sql;\nselect max(f.NOMBRE_CLIENTE) as N from {T} f where f.{CORTE}; quit;",
        f"proc sql;\nselect x.PRODUCTO from (select PRODUCTO from {T} where NOMBRE_CLIENTE = 'A' "
        f"and {CORTE}) x; quit;",
        f"data work.x;\nset {T}(keep=NOMBRE_CLIENTE); where {CORTE}; run;",
        f"proc freq data={T}(where=({CORTE}));\ntables NOMBRE_CLIENTE; run;",
    ],
)
def test_nombrar_una_columna_prohibida_es_error(codigo):
    assert revisar(codigo) == [f"línea 2: NOMBRE_CLIENTE de {T} está prohibida"]


@pytest.mark.parametrize(
    "codigo",
    [
        f"proc sql; select * from {T} where {CORTE}; quit;",
        f"proc sql; select f.* from {T} f where {CORTE}; quit;",
        f"data work.x; set {T}; where {CORTE}; run;",
        f"proc sort data={T}(where=({CORTE})) out=work.x; by PRODUCTO; run;",
    ],
)
def test_traer_todo_con_columnas_prohibidas_es_error(codigo):
    [mensaje] = revisar(codigo, "error")
    assert "trae todas las columnas" in mensaje and "NOMBRE_CLIENTE" in mensaje


def test_lo_que_parece_personal_y_nadie_clasifico_tambien_es_error(_catalogo):
    (_catalogo / "tablas" / "ventas.productos.md").unlink()
    [mensaje] = revisar("proc sql; select TEL_PROVEEDOR from VENTAS.PRODUCTOS; quit;", "error")
    assert "nadie la clasificó" in mensaje


def test_avisa_si_falta_el_corte_o_la_ficha():
    [mensaje] = revisar(f"proc sql;\n select PRODUCTO\n from {T}; quit;")
    assert mensaje.startswith("línea 3: no filtra") and "FECHA_FACTURA" in mensaje
    [hallazgo] = revisar_codigo(None, "proc sql; select A from VENTAS.FACTURA_DET; quit;")
    assert "no está en el catálogo" in hallazgo.mensaje and T in hallazgo.que_hacer
    assert "borrador" in revisar("proc sql; select PRODUCTO from VENTAS.PRODUCTOS; quit;")[0]


def test_avisa_si_un_menor_que_incluye_faltantes():
    [mensaje] = revisar(f"proc sql; select PRODUCTO from {T} where {CORTE} and MONTO < 0; quit;")
    assert "MONTO < ... incluye las filas donde MONTO falta" in mensaje
    texto = f"proc sql; select PRODUCTO from {T} where {CORTE} and ESTADO < 'B'; quit;"
    assert revisar(texto) == []


def test_sigue_las_macros_y_las_tablas_de_un_hash():
    codigo = f"""%let origen = VENTAS;
data work.x;
  set work.y;
  declare hash h(dataset: "{T}(keep=NOMBRE_CLIENTE)");
run;
proc sql;
  select NOMBRE_CLIENTE from &origen..FACTURAS_DET where {CORTE} and 0 < MONTO;
quit;"""
    assert revisar(codigo, "error") == [f"líneas 4, 7: NOMBRE_CLIENTE de {T} está prohibida"]
    assert not any("falta:" in mensaje for mensaje in revisar(codigo))


@pytest.mark.parametrize(
    ("consulta", "avisa"),
    [
        (f"from {T} f left join VENTAS.PRODUCTOS p on f.PRODUCTO = p.PRODUCTO", True),
        (f"from {T} f, VENTAS.PRODUCTOS p where f.PRODUCTO = p.PRODUCTO", True),
        (f"from VENTAS.PRODUCTOS p left join {T} f on f.PRODUCTO = p.PRODUCTO", False),
        (
            f"from {T} f left join (select PRODUCTO, count(*) as N from VENTAS.PRODUCTOS "
            "group by PRODUCTO) p on f.PRODUCTO = p.PRODUCTO",
            False,
        ),
        (f"from {T} where PRODUCTO in (select PRODUCTO from VENTAS.PRODUCTOS)", False),
        ("from VENTAS.PRODUCTOS", False),
    ],
)
def test_avisa_si_une_tal_cual_una_tabla_sin_clave(_catalogo, consulta, avisa):
    codigo = f"proc sql; select sum(MONTO) {consulta}; quit;"
    sin_clave = "VENTAS.PRODUCTOS no tiene clave: unida así, repite las filas"
    assert not any(sin_clave in mensaje for mensaje in revisar(codigo))  # nadie lo ha dicho
    reescribir(_catalogo, "clave: [] ", "clave: ninguna ", "ventas.productos.md")
    assert any(sin_clave in mensaje for mensaje in revisar(codigo, "aviso")) == avisa


def test_avisa_si_usa_una_columna_que_se_calcula_con_el_futuro(_catalogo):
    codigo = f"proc sql; select MONTO, ESTADO, LINEA from {T} where {CORTE}; quit;"
    assert revisar(codigo) == []
    notas = {"MONTO": "Incluye lo devuelto el mes siguiente", "ESTADO": "El del próximo corte"}
    anotar(_catalogo, *notas.items(), ("LINEA", "Empieza en 1"))
    # De ESTADO no avisa: la ficha ya la explica, y lo que dice una persona manda.
    aviso = "puede traer información del futuro, según su diccionario"
    assert revisar(codigo) == [f"línea 1: MONTO de {T} {aviso}"]
    reescribir(_catalogo, "X anulada.", "X anulada. PENDIENTE: ¿cuándo se conoce?")
    assert f"línea 1: ESTADO de {T} {aviso}" in revisar(codigo)


def test_dice_que_no_revisa_el_sql_directo():
    codigo = """proc sql; connect to oracle (path=x);
select A from connection to oracle (select NOMBRE_CLIENTE as A from t); quit;"""
    [mensaje] = revisar(codigo)
    assert mensaje.startswith("línea 2: este SQL va directo a otra base")


def test_reconoce_la_tabla_de_un_mes(_catalogo):
    columnas = [FACTURAS[0], FACTURAS[-1]]
    tabla = {"tabla": "DWH.CLIENTES_{AAAAMM}", "motor": "V9", "columnas": columnas}
    automatico.aplicar(_catalogo, "DWH", [tabla], "2026-12-26T09:00:00")
    for nombre in ("DWH.CLIENTES_202611", "DWH.CLIENTES_&MES", "DWH.CLIENTES_2026:"):
        [error] = revisar(f"data work.x; set {nombre}(keep=NOMBRE_CLIENTE); run;", "error")
        assert "DWH.CLIENTES_{AAAAMM}" in error


def test_sin_catalogo_no_opina(_catalogo, monkeypatch):
    monkeypatch.delenv("MLSAS_CATALOGO")
    assert revisar("proc sql; select * from VENTAS.X; quit;") == []


def test_la_extraccion_usa_el_catalogo_y_respeta_las_tablas_de_trabajo(crear_proyecto):
    p = crear_proyecto("pronostico")
    codigo = f"proc sql;\ncreate table &LIB..A as select NOMBRE_CLIENTE from {T} where {CORTE};\n"
    codigo += "create table &LIB..B as select * from &LIB..A; quit;"
    hallazgos = extraccion.revisar_codigo(p, codigo, "01_a.sas", {"LIB": "TRABAJO"})
    [error] = [h for h in hallazgos if h.gravedad == "error"]
    assert error.donde == "01_a.sas, línea 2" and "prohibida" in error.mensaje


# --- fugas ----------------------------------------------------------------------------------


def test_fugas_encuentra_archivos_y_nombres_sin_repetirlos(tmp_path):
    publica = tmp_path / "publica"
    publica.mkdir()
    archivos = {
        "limpio.py": "fecha = 1\nproducto = cliente\n",
        "programa.sas": "x;\nselect a from ventas.facturas_det;\n",
        "notas.txt": "la columna Fecha_Factura\n",
        "ficha.md": REVISADA,
        "lista.csv": "desde,hasta,significado\nA,,activa\n",
        "caso.egp": "PK",
        "foto.png": "a\0b",
    }
    for nombre, texto in archivos.items():
        (publica / nombre).write_text(texto, encoding="utf-8")
    r = fugas.buscar(None, publica)
    hallados = {x["archivo"]: x["lineas"] for x in r["hallados"]}
    assert hallados == {
        "caso.egp": [],
        "ficha.md": [],
        "lista.csv": [],
        "notas.txt": [1],
        "programa.sas": [2],
    }
    assert r["sin_leer"] == ["foto.png"]
    assert "FACTURA" not in fugas.como_texto(r).upper()


@pytest.mark.parametrize("campos", [importar.CAMPOS, importar.CAMPOS[:-1]])
def test_fugas_reconoce_un_diccionario_importado_ahora_o_antes(tmp_path, campos):
    (tmp_path / "publica").mkdir()
    (tmp_path / "publica" / "x.csv").write_text(",".join(campos) + "\n", encoding="utf-8")
    assert [x["archivo"] for x in fugas.buscar(None, tmp_path / "publica")["hallados"]] == ["x.csv"]


def test_fugas_mira_lo_que_git_publicaria(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text("privado/\n", encoding="utf-8")
    (repo / "privado").mkdir()
    (repo / "privado" / "x.md").write_text(REVISADA, encoding="utf-8")
    r = fugas.buscar(None, repo)
    assert r["segun_git"] and r["hallados"] == []
    assert "historia de git" in fugas.como_texto(r)


def test_fugas_lee_dentro_de_un_excel(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    libro = openpyxl.Workbook()
    libro.active.append(["Tabla", "Campo"])
    libro.active.append(["FACTURAS_DET", "MONTO"])
    (tmp_path / "publica").mkdir()
    libro.save(tmp_path / "publica" / "dic.xlsx")
    assert fugas.buscar(None, tmp_path / "publica")["hallados"][0]["lineas"]


# --- comandos -------------------------------------------------------------------------------


@pytest.fixture
def mlsas(capsys):
    def correr(*argumentos: str) -> tuple[int, str]:
        codigo = cli.principal(["catalogo", *argumentos])
        return codigo, capsys.readouterr().out

    return correr


@pytest.mark.parametrize(
    ("argumentos", "codigo"),
    [
        (["indice"], 0),
        (["buscar", "facturación"], 0),
        (["ver", "FACTURAS_DET"], 0),
        (["columnas", "FACTURAS_DET", "monto"], 0),
        (["codigos", "ESTADO"], 0),
        (["validar"], 0),
        (["fugas", "catalogo"], 2),
        (["iniciar"], 0),
        (["ver", "NO_EXISTE"], 2),
    ],
)
def test_cada_comando_en_texto_y_en_json(mlsas, argumentos, codigo):
    salio, texto = mlsas(*argumentos)
    assert salio == codigo and (texto or codigo)
    salio, texto = mlsas(*argumentos, "--json")
    assert salio == codigo and isinstance(json.loads(texto), dict)


def test_importar_pide_confirmar_y_despues_guarda(mlsas, tmp_path):
    texto = "Campo;Descripción\nMONTO;Total con impuesto\n"
    (tmp_path / "facturas_det.csv").write_text(texto, encoding="utf-8")
    argumentos = ("importar", "facturas_det.csv", "--mapeo", f"tabla={T}")
    codigo, texto = mlsas(*argumentos)
    assert codigo == 3 and "TODAVÍA NO SE GUARDÓ NADA" in texto
    assert mlsas("importar", "facturas_det.csv", "--confirmar")[0] == 0
    assert "Total con impuesto [facturas_det.csv]" in mlsas("columnas", T, "impuesto")[1]


def test_importar_guarda_como_notas_los_titulos_que_se_le_digan(mlsas, tmp_path):
    texto = "Campo;Descripción;Uso;Origen\nMONTO;Total con impuesto;Caja;Tesorería\n"
    (tmp_path / "facturas_det.csv").write_text(texto, encoding="utf-8")
    argumentos = ("importar", "facturas_det.csv", "--mapeo", f"tabla={T}")
    assert "Sin usar: Uso, Origen\nMíralas" in mlsas(*argumentos)[1]
    dos = ("--mapeo", "notas=Uso", "--mapeo", "notas=Origen")
    assert "Uso y Origen" in mlsas(*argumentos, *dos, "--confirmar")[1]
    assert "nota: Uso: Caja; Origen: Tesorería [facturas_det.csv]" in mlsas("columnas", T)[1]


def test_iniciar_no_pisa_lo_escrito(mlsas, _catalogo):
    guia = _catalogo / "guia.md"
    guia.write_text("mía", encoding="utf-8")
    codigo, texto = mlsas("iniciar", "--carpeta", str(_catalogo))
    assert codigo == 0 and "MLSAS_CATALOGO" in texto
    assert guia.read_text(encoding="utf-8") == "mía" and (_catalogo / "LEEME.md").is_file()


def test_escanear_y_perfilar_en_la_sesion_simulada(mlsas, crear_proyecto, monkeypatch, tmp_path):
    import pandas as pd

    from mlsas.sas.simulador import SesionSimulada

    monkeypatch.delenv("MLSAS_CATALOGO")
    monkeypatch.setenv("SAS_METODO", "simulado")
    monkeypatch.setenv("SAS_SIMULADO", str(tmp_path / "practica.sqlite"))
    p = crear_proyecto("pronostico")
    df = pd.DataFrame({"PRODUCTO": [f"P{n}" for n in range(30)], "PRECIO": [1.0] * 30})
    with SesionSimulada.desde_entorno(p) as sesion:
        sesion.subir(df, "TRABAJO", "PRODUCTOS")
    en = ("--proyecto", str(p.raiz))
    codigo, texto = mlsas("escanear", "TRABAJO", *en)
    assert codigo == 0 and "Fichas en blanco (1): TRABAJO.PRODUCTOS" in texto
    codigo, texto = mlsas("perfil", "PRODUCTOS", "--clave", "PRODUCTO", *en)
    assert codigo == 0 and "no se repite" in texto and "30 filas" in texto
