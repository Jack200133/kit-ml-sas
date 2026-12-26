"""Fichas, búsqueda, índice, validación y códigos: lo que se lee antes de escribir una consulta."""

from __future__ import annotations

import re
from datetime import date

import pytest

from mlsas import recursos
from mlsas.catalogo import (
    automatico,
    busqueda,
    carpetas,
    codigos,
    ficha,
    indice,
    lectura,
    validar,
    yaml_texto,
)
from mlsas.catalogo.almacen import Catalogo
from mlsas.errores import ErrorConfiguracion

AHORA = "2026-12-26T09:00:00"
HOY = date(2026, 12, 26)

REVISADA = """---
type: Tabla SAS
privado: true
tabla: VENTAS.FACTURAS_DET
title: "Detalle de facturas"
description: "Una fila por producto facturado."
status: stable
dominio: ventas
sinonimos: [facturación]
grano: "un producto dentro de una factura"
clave: [NUM_FACTURA, LINEA]
corte: {columna: FECHA_FACTURA, tipo: fecha_sas, granularidad: dia}
filtros_siempre: ["ESTADO ne 'X'"]
cruces:
  - {con: VENTAS.PRODUCTOS, por: "PRODUCTO", cardinalidad: "n:1"}
sensibilidad: {nivel: interno, prohibidas: [NOMBRE_CLIENTE], cuidado: [], permitidas: []}
verified: [{by: "human:ana", at: "2026-12-26"}]
---

# Columnas importantes

- `ESTADO` — A activa, X anulada.

# Trampas

- `MONTO` trae impuesto.
"""


def columna(nombre, tipo="num", largo="8", formato="", etiqueta=""):
    datos = {"columna": nombre, "tipo": tipo, "largo": largo}
    return {**datos, "formato": formato, "etiqueta": etiqueta}


FACTURAS = [
    columna("NUM_FACTURA", "char", "12"),
    columna("LINEA"),
    columna("FECHA_FACTURA", formato="DATE9."),
    columna("PRODUCTO", "char", "8", etiqueta="Código del producto"),
    columna("ESTADO", "char", "1", "$ESTFAC1."),
    columna("MONTO"),
    columna("NOMBRE_CLIENTE", "char", "80"),
]


@pytest.fixture
def carpeta(tmp_path, monkeypatch):
    ruta = tmp_path / "catalogo"
    (ruta / "tablas").mkdir(parents=True)
    monkeypatch.setenv("MLSAS_CATALOGO", str(ruta))
    monkeypatch.chdir(tmp_path)
    (ruta / "tablas" / "ventas.facturas_det.md").write_text(REVISADA, encoding="utf-8")
    productos = [columna("PRODUCTO", "char", "8"), columna("TEL_PROVEEDOR", "char", "12")]
    tablas = [
        {"tabla": "VENTAS.FACTURAS_DET", "motor": "V9", "filas": 1200, "columnas": FACTURAS},
        {"tabla": "VENTAS.PRODUCTOS", "motor": "V9", "filas": 30, "columnas": productos},
    ]
    automatico.aplicar(ruta, "VENTAS", tablas, AHORA, con_ficha={"VENTAS.FACTURAS_DET"})
    return ruta


def reescribir(carpeta, antes, despues, archivo="ventas.facturas_det.md"):
    ruta = carpeta / "tablas" / archivo
    texto = ruta.read_text(encoding="utf-8")
    assert antes in texto
    ruta.write_text(texto.replace(antes, despues), encoding="utf-8")


def mensajes(tabla="", gravedad=""):
    hallazgos = validar.validar(None, tabla, HOY)["hallazgos"]
    return " | ".join(h.mensaje for h in hallazgos if gravedad in ("", h.gravedad))


# --- ficha ----------------------------------------------------------------------------------


def test_los_valores_se_leen_como_texto():
    assert yaml_texto.leer("a: NO\nb: 01\nc: 1:1\nd: ~") == {
        "a": "NO",
        "b": "01",
        "c": "1:1",
        "d": None,
    }


@pytest.mark.parametrize(
    ("malo", "dice"),
    [
        ("corte:\n\ttipo: x", "tabulador"),
        ("tabla: A.B\ntabla: A.C", "repetido"),
        ("filtro: 'A' = ESTADO", "no se entiende"),
    ],
)
def test_un_yaml_malo_dice_la_linea_del_archivo(malo, dice, tmp_path):
    with pytest.raises(ErrorConfiguracion, match=rf"línea \d+: .*{dice}") as error:
        ficha.interpretar(f"---\n{malo}\n---\n", tmp_path / "x.md")
    linea = int(re.search(r"línea (\d+)", str(error.value))[1])
    assert linea == 2 + malo.count("\n")


def test_la_ficha_en_blanco_se_puede_leer_y_pregunta_todo(carpeta):
    leida = Catalogo.abrir(None).ficha_de("VENTAS.PRODUCTOS")
    assert leida.estado == "draft" and leida.campo("grano") == ""
    assert len(leida.preguntas()) == 8
    assert leida.lista("sensibilidad.prohibidas") == ["TEL_PROVEEDOR"]


def test_un_escaneo_nunca_cambia_una_ficha(carpeta):
    antes = {x.name: x.read_bytes() for x in (carpeta / "tablas").iterdir()}
    tablas = [{"tabla": "VENTAS.FACTURAS_DET", "motor": "V9", "columnas": FACTURAS[:3]}]
    r = automatico.aplicar(carpeta, "VENTAS", tablas, AHORA)
    assert r["ausentes"] == ["VENTAS.PRODUCTOS"] and "VENTAS.FACTURAS_DET" in r["cambios"]
    assert {x.name: x.read_bytes() for x in (carpeta / "tablas").iterdir()} == antes


# --- ver y columnas -------------------------------------------------------------------------


def test_ver_dice_de_donde_sale_cada_dato(carpeta):
    texto = lectura.como_texto(lectura.ver(None, "facturas_det"))
    for parte in (
        "Una fila es: un producto dentro de una factura",
        "Clave: NUM_FACTURA + LINEA",
        "FECHA_FACTURA between &DESDE and &HASTA",
        "Filtro que va siempre: ESTADO ne 'X'",
        "Prohibidas, ni en el código: NOMBRE_CLIENTE",
        "[escaneo del 2026-12-26]",
        "A activa, X anulada. [ficha]",
    ):
        assert parte in texto
    assert "FALTA SABER" not in texto


def test_ver_un_borrador_termina_con_las_preguntas(carpeta):
    texto = lectura.como_texto(lectura.ver(None, "VENTAS.PRODUCTOS"))
    assert "BORRADOR" in texto and "¿Qué representa una fila?" in texto


def test_ver_cabe_en_una_lectura(carpeta):
    mucho = "\n".join(f"- `ESTADO` algo que explicar {n} " + "x" * 80 for n in range(200))
    reescribir(carpeta, "- `MONTO` trae impuesto.", mucho)
    texto = lectura.como_texto(lectura.ver(None, "FACTURAS_DET"))
    assert len(texto) <= lectura.LIMITE and "recortado: sigue en" in texto


def test_columnas_filtra_sin_acentos(carpeta):
    r = lectura.columnas(None, "facturas_det", "codigo")
    assert [c.nombre for c in r["columnas"]] == ["PRODUCTO"]
    assert "Código del producto [etiqueta de SAS]" in lectura.columnas_como_texto(r)


def test_una_tabla_mal_escrita_sugiere_la_correcta(carpeta):
    with pytest.raises(ErrorConfiguracion, match="VENTAS.FACTURAS_DET"):
        lectura.ver(None, "VENTAS.FACTURA_DET")


def test_si_dos_carpetas_documentan_la_tabla_gana_la_primera(carpeta, crear_proyecto):
    p = crear_proyecto("pronostico")
    propia = p.ruta("catalogo", "tablas")
    propia.mkdir(parents=True)
    otra = REVISADA.replace("Detalle de facturas", "La del proyecto")
    (propia / "ventas.facturas_det.md").write_text(otra, encoding="utf-8")
    assert lectura.ver(p, "FACTURAS_DET")["titulo"] == "Detalle de facturas"
    p.catalogo.carpetas = ["catalogo"]
    assert lectura.ver(p, "FACTURAS_DET")["titulo"] == "La del proyecto"
    assert carpetas.de_escritura(p) == p.ruta("catalogo")


# --- buscar, índice y códigos ---------------------------------------------------------------


def test_buscar_encuentra_por_sinonimo_y_por_columna(carpeta):
    r = busqueda.buscar(None, "facturacion")
    assert [t["tabla"] for t in r["tablas"]] == ["VENTAS.FACTURAS_DET"]
    r = busqueda.buscar(None, "impuesto marciano")
    assert r["sin_encontrar"] == ["marciano"]
    assert "No adivines" in busqueda.como_texto(busqueda.buscar(None, "marciano"))


def test_el_indice_agrupa_por_tema_y_lleva_la_guia(carpeta):
    (carpeta / "guia.md").write_text("<!-- ayuda -->\n- Ventas → facturas\n", encoding="utf-8")
    ruta, cambio = indice.escribir_archivo(None)
    texto = ruta.read_text(encoding="utf-8")
    assert cambio and "Ventas → facturas" in texto and "ayuda" not in texto
    assert "[VENTAS.FACTURAS_DET](tablas/ventas.facturas_det.md)" in texto
    assert not indice.escribir_archivo(None)[1]
    with pytest.raises(ErrorConfiguracion, match="Temas: Ventas"):
        indice.ver(None, "clientes")


def test_la_guia_sin_llenar_no_ensucia_el_indice(carpeta):
    carpetas.crear(carpeta)
    assert indice.guia(Catalogo.abrir(None)) == ""


def test_codigos_por_lista_y_por_columna(carpeta):
    assert "A activa, X anulada" in codigos.como_texto(codigos.ver(Catalogo.abrir(None), "estado"))
    filas = [{"desde": "A", "hasta": "", "significado": "activa"}]
    codigos.guardar(carpeta, "$ESTFAC", filas)
    catalogo = Catalogo.abrir(None)
    for nombre in ("$ESTFAC1.", "estfac"):
        assert "A = activa" in codigos.como_texto(codigos.ver(catalogo, nombre))
    with pytest.raises(ErrorConfiguracion, match="--codigos"):
        codigos.ver(catalogo, "NO_HAY")


# --- validar --------------------------------------------------------------------------------


def test_una_ficha_completa_pasa_sin_avisos(carpeta):
    assert mensajes("VENTAS.FACTURAS_DET") == ""


@pytest.mark.parametrize(
    ("antes", "despues", "dice"),
    [
        ("tipo: fecha_sas", "tipo: yyyymm_num", "en SAS FECHA_FACTURA es fecha"),
        ("clave: [NUM_FACTURA", "clave: [NUM_FACTURAS", "NUM_FACTURAS no existe"),
        ('cardinalidad: "n:1"', 'cardinalidad: "1:n"', "duplica filas"),
        ("status: stable", "status: revisada", "status dice 'revisada'"),
        ('grano: "un producto dentro de una factura"', 'grano: ""', "le falta: grano"),
    ],
)
def test_validar_encuentra_lo_que_haria_consultar_mal(carpeta, antes, despues, dice):
    reescribir(carpeta, antes, despues)
    assert dice in mensajes("VENTAS.FACTURAS_DET", "error")


def test_en_un_cruce_el_mes_no_es_una_columna():
    dos = [("ID", "ID"), ("F", "G")]
    assert ficha.columnas_del_cruce("id, F = G y mes") == (dos, True)
    con_mes = [("ID", "ID"), ("MES", "MES")], False
    assert ficha.columnas_del_cruce("ID y mes", {"MES"}) == con_mes
    # En mayúsculas es el nombre de una columna: si no existe, hay que decirlo.
    assert ficha.columnas_del_cruce("ID, MES") == con_mes
    with pytest.raises(ErrorConfiguracion, match="falta la columna"):
        ficha.columnas_del_cruce("mes")


def test_un_borrador_incompleto_solo_avisa(carpeta):
    assert mensajes("VENTAS.PRODUCTOS", "error") == ""
    assert "borrador; falta" in mensajes("VENTAS.PRODUCTOS", "aviso")


def test_validar_avisa_si_nadie_clasifico_o_si_vencio(carpeta):
    reescribir(carpeta, "prohibidas: [NOMBRE_CLIENTE]", "prohibidas: []")
    reescribir(carpeta, "verified:", 'stale_after: "2026-01-01"\nverified:')
    texto = mensajes("VENTAS.FACTURAS_DET", "aviso")
    assert "nadie ha clasificado: NOMBRE_CLIENTE" in texto and "venció el 2026-01-01" in texto


def test_una_ficha_ilegible_no_se_confunde_con_una_que_falta(carpeta):
    reescribir(carpeta, "status: stable", "title: Uno: dos")
    assert "SU FICHA TIENE UN ERROR" in lectura.como_texto(lectura.ver(None, "FACTURAS_DET"))


def test_una_ficha_ilegible_no_impide_leer_las_demas(carpeta):
    (carpeta / "tablas" / "ventas.rota.md").write_text("sin encabezado", encoding="utf-8")
    assert "no se puede leer" in mensajes(gravedad="error")
    assert lectura.ver(None, "FACTURAS_DET")["estado"] == "stable"


def test_el_ejemplo_de_la_skill_es_una_ficha_valida(carpeta):
    skill = recursos.carpeta("plugins/kit-ml-sas/skills/ml-catalogar-tablas")
    texto = (skill / "references" / "ficha.md").read_text(encoding="utf-8")
    ejemplo = re.search(r"````markdown\n(.*?)\n````", texto, re.S)[1]
    leida = ficha.interpretar(ejemplo, carpeta / "x.md")
    assert leida.preguntas() == [] and set(leida.notas) == {"CANTIDAD", "ESTADO", "BODEGA"}
    for archivo in carpeta.rglob("*.*"):
        archivo.unlink()
    (carpeta / "tablas" / "ventas.facturas_det.md").write_text(ejemplo, encoding="utf-8")
    assert mensajes("VENTAS.FACTURAS_DET", "error") == ""
    for tipo in ficha.TIPOS_DE_CORTE:
        assert f"`{tipo}`" in texto
