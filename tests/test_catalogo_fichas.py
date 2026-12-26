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
    importar,
    indice,
    lectura,
    sensibles,
    validar,
    yaml_texto,
)
from mlsas.catalogo.almacen import Catalogo
from mlsas.catalogo.texto import escribir_csv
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


def anotar(carpeta, *notas):
    """Lo que deja «importar» con un diccionario que sólo trae notas: (columna, nota)."""
    fijos = {"tabla": "VENTAS.FACTURAS_DET", "fuente": "dic.xlsx"}
    filas = [{**fijos, "columna": c, "notas": n} for c, n in notas]
    escribir_csv(carpeta / "importado" / "dic.csv", importar.CAMPOS, filas)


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
    assert leida.pendientes() == []  # la ayuda que trae escrita no cuenta como una duda


def test_un_escaneo_nunca_cambia_una_ficha(carpeta):
    antes = {x.name: x.read_bytes() for x in (carpeta / "tablas").iterdir()}
    tablas = [{"tabla": "VENTAS.FACTURAS_DET", "motor": "V9", "columnas": FACTURAS[:3]}]
    r = automatico.aplicar(carpeta, "VENTAS", tablas, AHORA)
    assert r["ausentes"] == ["VENTAS.PRODUCTOS"] and "VENTAS.FACTURAS_DET" in r["cambios"]
    assert {x.name: x.read_bytes() for x in (carpeta / "tablas").iterdir()} == antes


@pytest.mark.parametrize(
    ("texto", "cuenta"),
    [
        ("SUPUESTO: un documento", True),
        ("un documento (SUPUESTO: lo dice el diccionario)", True),
        ("PENDIENTE", True),
        ("PENDIENTE, preguntar a ventas", True),
        ("último día del mes (provisional)", True),
        ("Por confirmar con ventas", True),
        ("un cliente por mes; por confirmar", True),
        ("un cliente, pendiente de validación", True),
        # Lo que sigue describe los datos: ahí también hay pedidos pendientes.
        ("Pedidos pendientes", False),
        ("un pedido por confirmar", False),
        ("ESTADO ne 'PENDIENTE'", False),
        ("P (pendiente), C (cobrada)", False),
        ("Cierre provisional del día 3 y definitivo del 10", False),
        ("Presupuesto por zona", False),
    ],
)
def test_que_cuenta_como_sin_confirmar(tmp_path, texto, cuenta):
    leida = ficha.interpretar(f'---\ntabla: A.B\ngrano: "{texto}"\n---\n', tmp_path / "x.md")
    assert leida.pendientes() == ["grano"] * cuenta
    leida = ficha.interpretar(f"---\ntabla: A.B\nclave: [C]  # {texto}\n---\n", tmp_path / "x.md")
    assert leida.pendientes() == ["clave"] * cuenta


@pytest.mark.parametrize(
    ("nota", "cuenta"),
    [
        ("A activa, X anulada. PENDIENTE: ¿y la P?", True),
        ("Con impuesto (SUPUESTO).", True),
        ("PAGADA: ya se cobró. PENDIENTE: aún no.", False),
        ("Puede ser PENDIENTE, PAGADA o ANULADA.", False),
        ("No sumes las que siguen en estado PENDIENTE.", False),
        ("`PENDIENTE`: aún no se cobra", False),
    ],
)
def test_en_el_texto_pendiente_puede_ser_un_codigo(tmp_path, nota, cuenta):
    texto = f"---\ntabla: A.B\n---\n# Columnas importantes\n- `C` — {nota}\n# Trampas\n- {nota}\n"
    leida = ficha.interpretar(texto, tmp_path / "x.md")
    assert leida.pendientes() == ["columna C", "Trampas"] * cuenta


def test_un_comentario_habla_del_campo_que_tiene_al_lado_o_abajo(tmp_path):
    texto = """---
# SUPUESTO: todo sale de un correo

tabla: VENTAS.X
# PENDIENTE: ¿cuál es la llave?
clave: [ID]
corte:
  columna: FECHA
  # PENDIENTE: ¿es texto?
  tipo: fecha_sas  # por confirmar
cruces: []
  # PENDIENTE: falta el de pagos

sinonimos: [pendiente]  # como los llama la gente
---
"""
    leida = ficha.interpretar(texto, tmp_path / "x.md")
    assert leida.pendientes() == ["encabezado", "clave", "corte.tipo", "cruces"]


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


def test_las_notas_del_diccionario_caben_y_no_se_repiten(carpeta):
    muchas = [("MONTO", f"regla {n} " + "x" * 90) for n in range(200)]
    iguales = [("ESTADO", "igual en las dos"), ("NOMBRE_CLIENTE", "igual en las dos")]
    anotar(carpeta, *iguales, ("LINEA", "la del próximo mes"), ("", "repite filas"), *muchas)
    texto = lectura.como_texto(lectura.ver(None, "FACTURAS_DET"))
    vistas = [linea.split(":")[0].strip() for linea in texto.splitlines() if "[dic.xlsx]" in linea]
    # Primero lo de toda la tabla y lo del futuro. Una columna prohibida también lleva su nota.
    assert vistas[:4] == ["Toda la tabla", "LINEA", "ESTADO, NOMBRE_CLIENTE", "MONTO"]
    faltan = 203 - len(vistas)
    assert f"\n  ... {faltan} más: mlsas catalogo columnas VENTAS.FACTURAS_DET" in texto
    assert len(texto) <= lectura.LIMITE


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


@pytest.mark.parametrize("escrita", ["ninguna", "[ninguna]", '"no tiene, se repite"', "NO"])
def test_una_tabla_puede_no_tener_clave(carpeta, escrita):
    reescribir(carpeta, "clave: [NUM_FACTURA, LINEA]", f"clave: {escrita}")
    assert mensajes("VENTAS.FACTURAS_DET") == ""  # completa, y no la toma por una columna
    d = lectura.ver(None, "FACTURAS_DET")
    assert d["clave"] == [] and d["sin_clave"]
    assert "Clave: no tiene, sus filas se repiten. Antes de unirla" in lectura.como_texto(d)


def test_si_solo_falta_la_clave_dice_que_puede_no_tener(carpeta):
    reescribir(carpeta, "clave: [NUM_FACTURA, LINEA]", "clave: []")
    [hallazgo] = validar.validar(None, "FACTURAS_DET", HOY)["hallazgos"]
    assert "le falta: clave" in hallazgo.mensaje and "clave: ninguna" in hallazgo.que_hacer


def test_cruzar_con_una_tabla_sin_clave_pide_agruparla_antes(carpeta):
    reescribir(carpeta, "clave: [] ", "clave: ninguna ", "ventas.productos.md")
    assert "esa tabla no tiene clave y duplica filas" in mensajes("FACTURAS_DET", "error")
    assert "OJO: esa tabla no tiene clave" in lectura.como_texto(lectura.ver(None, "FACTURAS_DET"))
    reescribir(carpeta, '"n:1"}', '"n:1", antes: "el último de cada producto"}')
    assert mensajes("FACTURAS_DET") == ""
    assert "OJO" not in lectura.como_texto(lectura.ver(None, "FACTURAS_DET"))


def test_lo_que_falta_confirmar_no_esta_completo(carpeta):
    reescribir(carpeta, "granularidad: dia", 'representa: "PENDIENTE: ¿emisión o entrega?"')
    reescribir(carpeta, "LINEA]", "LINEA]  # SUPUESTO por el nombre")
    reescribir(carpeta, "X anulada.", "X anulada (por confirmar).")
    reescribir(carpeta, "- `MONTO` trae", "- PROVISIONAL: `MONTO` trae")
    dudas = "corte.representa, clave, columna ESTADO, Trampas"
    revisada = mensajes("FACTURAS_DET", "error")
    assert revisada == f"dice que está revisada y tiene sin confirmar: {dudas}"
    reescribir(carpeta, "status: stable", "status: draft")
    assert mensajes("FACTURAS_DET") == f"borrador; sin confirmar: {dudas}"
    preguntas = " ".join(lectura.ver(None, "FACTURAS_DET")["preguntas"])
    assert "¿Qué representa una fila?" in preguntas and "¿Qué columna engaña" in preguntas


def test_escribir_solo_pendiente_es_no_haber_contestado(carpeta):
    reescribir(carpeta, "clave: [NUM_FACTURA, LINEA]", "clave: [PENDIENTE]")
    assert mensajes("FACTURAS_DET") == "dice que está revisada y le falta: clave"


@pytest.mark.parametrize(
    ("tabla", "etiqueta", "columnas", "de_persona"),
    [
        ("VENTAS.FACTURAS", "", "TIPO_DOC NUM_DOC COD_CLIENTE MONTO COD_VENDEDOR", False),
        ("VENTAS.VTA01", "Documentos de venta", "SERIE NUMDOC CODCLIENTE MONTO", False),
        ("VENTAS.VTA01", "", "TIPO_DOC NUM_DOC FECHA_FACTURA COD_CLIENTE CANTIDAD", False),
        ("VENTAS.FACTURAS_DET", "", "NUM_DOC LINEA COD_PRODUCTO CANTIDAD", False),
        # Cualquier duda cuenta como el documento de una persona.
        ("VENTAS.VTA01", "", "TIPO_DOC NUM_DOC FECHA_FACTURA COD_CLIENTE", True),
        ("VENTAS.FACTURAS", "", "TIPO_DOC NUM_DOC MONTO", True),
        ("VENTAS.FACTURAS", "", "TIPO_DOC NUM_DOC COD_CLIENTE NOMBRE_CLIENTE", True),
        ("VENTAS.FACTURAS", "", "TIPO_DOC NUM_DOC COD_CLIENTE NUM_FACTURA", True),
        ("VENTAS.FACTURAS_MES", "", "TIPO_DOC NUM_DOC COD_CLIENTE MONTO", True),
        ("DWH.CLIENTES", "Clientes con factura", "COD_CLIENTE TIPO_DOC NUM_DOC", True),
        ("DWH.CARTERA", "", "COD_CLIENTE TIPO_DOC NUM_DOC SALDO", True),
    ],
)
def test_num_doc_puede_ser_el_numero_de_la_factura(tabla, etiqueta, columnas, de_persona):
    meta = {"tabla": tabla, "description": etiqueta}
    vistas = [columna(nombre) for nombre in columnas.split()]
    [numero] = {"NUM_DOC", "NUMDOC"} & {c["columna"] for c in vistas}
    assert (numero in sensibles.marcas(meta, vistas)) == de_persona
    assert numero in sensibles.marcas(meta, vistas, [numero])  # si lo dice el diccionario, siempre


@pytest.mark.parametrize("tipo", ["char", ""])
def test_una_linea_de_producto_no_numera_los_renglones(tipo):
    vistas = [columna("NUM_DOC"), columna("LINEA", tipo), columna("MONTO")]
    assert "NUM_DOC" in sensibles.marcas({"tabla": "VENTAS.FACTURAS_DET"}, vistas)


def test_la_etiqueta_dice_de_quien_es_num_doc():
    for etiqueta in ("Número de factura", "Número de documento (factura o nota de crédito)"):
        assert sensibles.clasificar("NUM_DOC", etiqueta) == ""
    for etiqueta in ("", "Número de documento", "Documento del cliente", "Factura o NIT"):
        assert sensibles.clasificar("NUM_DOC", etiqueta) == sensibles.PROHIBIDA
    assert sensibles.clasificar("NIT", "NIT de la factura") == sensibles.PROHIBIDA


def test_el_escaneo_no_prohibe_el_numero_de_una_factura_y_pide_confirmarlo(carpeta):
    nombres = ("TIPO_DOC", "NUM_DOC", "COD_CLIENTE", "MONTO")
    tabla = {"tabla": "VENTAS.FACTURAS", "columnas": [columna(nombre) for nombre in nombres]}
    automatico.aplicar(carpeta, "VENTAS", [tabla], AHORA)
    leida = Catalogo.abrir(None).ficha_de("VENTAS.FACTURAS")
    assert leida.lista("sensibilidad.prohibidas") == []
    pista = dict(leida.comentarios)["sensibilidad.permitidas"]
    assert pista.startswith("NUM_DOC parece el número de la factura")
    reescribir(carpeta, "permitidas: []", "permitidas: [NUM_DOC]", "ventas.facturas.md")
    assert "parece dato personal" not in mensajes("VENTAS.FACTURAS")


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
