"""La extracción: qué acepta, dónde se detiene y qué deja en disco."""

from __future__ import annotations

import hashlib
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from mlsas import config, datos, extraccion
from mlsas.errores import (
    DatosNoListos,
    ErrorConfiguracion,
    ErrorDatos,
    ErrorGuardia,
    ErrorSAS,
)
from mlsas.sas.simulador import SesionSimulada

VENTAS = """/* mlsas
descripcion: Unidades por semana y producto
crea: VENTAS_SEMANA
llave: SEMANA, PRODUCTO
filas_minimas: 10
fecha: SEMANA
*/
proc sql;
  create table &LIB..VENTAS_SEMANA as
  select intnx('week.2', t.FECHA, 0, 'b') as SEMANA format=date9.,
         t.PRODUCTO,
         sum(t.UNIDADES) as UNIDADES
  from VENTAS.DIARIO as t
  where t.FECHA between &DESDE and &HASTA
  group by calculated SEMANA, t.PRODUCTO;
quit;
"""
BASE = """/* mlsas
descripcion: Agrega el precio
crea: BASE
llave: SEMANA, PRODUCTO
fecha: SEMANA
*/
proc sql;
  create table &LIB..BASE as
  select v.*, p.PRECIO
  from &LIB..VENTAS_SEMANA as v
  left join VENTAS.PRODUCTOS as p
    on v.PRODUCTO = p.PRODUCTO;
quit;
"""


def _proyecto(raiz, **sas):
    return config.desde_dict(
        {
            "caso": {"nombre": "prueba", "tipo": "pronostico", "decision": "cuánto comprar"},
            "datos": {
                "entidad": ["producto"],
                "fecha": "semana",
                "frecuencia": "semanal",
                "objetivo": "unidades",
            },
            "sas": {
                "libreria_trabajo": "TRABAJO",
                "historia": 8,
                "conjuntos": {"historia": {"carpeta": "sas/historia"}},
                **sas,
            },
            "produccion": {"tabla_sas": "TRABAJO.PREDICCIONES"},
        },
        raiz,
    )


def programa(p, nombre: str, codigo: str, codificacion: str = "utf-8") -> None:
    carpeta = p.raiz / "sas" / "historia"
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / nombre).write_text(codigo, encoding=codificacion)


@pytest.fixture
def p(tmp_path, monkeypatch):
    for variable in ("SAS_SIMULADO", "SAS_LIB_TRABAJO", "MLSAS_TRABAJO", "MLSAS_PROYECTO"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("SAS_METODO", "simulado")
    p = _proyecto(tmp_path / "Mi proyecto año")
    programa(p, "01_ventas.sas", VENTAS)
    programa(p, "02_base.sas", BASE)
    azar = np.random.default_rng(0)
    filas = [
        (dia, producto, float(azar.poisson(20)))
        for dia in pd.date_range("2025-11-03", "2026-01-25")
        for producto in "ABC"
    ]
    precios = pd.DataFrame({"PRODUCTO": list("ABC"), "PRECIO": [1.0, 2.0, 3.0]})
    with SesionSimulada.desde_entorno(p) as s:
        s.subir(pd.DataFrame(filas, columns=["FECHA", "PRODUCTO", "UNIDADES"]), "VENTAS", "DIARIO")
        s.subir(precios, "VENTAS", "PRODUCTOS")
    return p


@pytest.fixture
def corte(p):
    return p.periodo("2026-01-19")


def extraer(p, corte, **opciones):
    return extraccion.extraer(p, "historia", corte, anotar=lambda _: None, **opciones)


# --- el recorrido ---------------------------------------------------------------------------


def test_deja_la_base_el_manifiesto_y_las_bitacoras(p, corte):
    dicho = []
    m = extraccion.extraer(p, "historia", corte, anotar=dicho.append)
    carpeta = p.raiz / "datos" / "crudo" / "historia" / "2026-01-19"
    assert sorted(x.name for x in carpeta.iterdir()) == ["base.parquet", "manifiesto.json"]
    assert json.loads((carpeta / "manifiesto.json").read_text(encoding="utf-8")) == m
    crudo = (carpeta / "base.parquet").read_bytes()
    assert m["sha256_base"] == hashlib.sha256(crudo).hexdigest()
    assert (m["conjunto"], m["corte"], m["metodo"]) == ("historia", "2026-01-19", "simulado")
    assert m["filas"] == 24 and m["avisos"] == [] and m["historia"] == 8
    assert [x["nombre"] for x in m["columnas"]] == ["SEMANA", "PRODUCTO", "UNIDADES", "PRECIO"]
    assert m["pasos"][0]["tablas"] == {"VENTAS_SEMANA": {"filas": 24, "columnas": 3}}
    assert "Base guardada en datos/crudo/historia/2026-01-19: 24 filas, 4 columnas." in dicho

    bitacora = p.estado / "bitacoras" / "historia" / "2026-01-19" / "01_ventas.log"
    texto = bitacora.read_text(encoding="utf-8")
    assert "%let CORTE = 20260119;" in texto
    assert "Table TRABAJO.VENTAS_SEMANA created, with 24 rows and 3 columns." in texto

    base = datos.cargar(p, "historia")
    assert base.corte == corte and pd.api.types.is_datetime64_any_dtype(base.df["semana"])
    assert base.df["semana"].min() == pd.Timestamp("2025-12-01")  # ocho semanas de historia


def test_repetir_da_lo_mismo_y_no_deja_restos(p, corte):
    primera, segunda = extraer(p, corte), extraer(p, corte)
    assert primera["sha256_base"] == segunda["sha256_base"]
    assert not list(p.raiz.rglob("*.tmp"))
    with SesionSimulada.desde_entorno(p) as s:
        assert [t["nombre"] for t in s.tablas("WORK")] == []


def test_usa_la_sesion_que_recibe_y_no_la_cierra(p, corte):
    with SesionSimulada.desde_entorno(p) as s:
        extraer(p, corte, sesion=s)
        assert s.existe("TRABAJO", "BASE")


def test_lo_que_no_va_a_git_puede_vivir_en_otra_carpeta(p, corte, tmp_path, monkeypatch):
    base = p.estado / "simulado.sqlite"
    monkeypatch.setenv("SAS_SIMULADO", str(base))
    monkeypatch.setenv("MLSAS_TRABAJO", str(tmp_path / "volumen"))
    extraer(p, corte)
    assert (tmp_path / "volumen/datos/crudo/historia/2026-01-19/base.parquet").is_file()
    assert not (p.raiz / "datos").exists()
    programa(p, "01_ventas.sas", VENTAS.replace("t.UNIDADES", "t.NADA"))
    with pytest.raises(ErrorSAS, match="volumen/.mlsas/bitacoras"):
        extraer(p, corte)


# --- lo que detiene la extracción -------------------------------------------------------------


@pytest.mark.parametrize(
    ("viejo", "nuevo", "error", "mensaje"),
    [
        ("sum(t.UNIDADES)", "sum(t.UNIDADEZ)", ErrorSAS, "línea 12:\n    sum(t.UNIDADEZ)"),
        ("t.PRODUCTO,\n", "t.PRODUCTO\n", ErrorSAS, "línea 12:\n    sum(t.UNIDADES)"),
        ("VENTAS.DIARIO", "VENTAS.DIARIOS", ErrorSAS, "mlsas sas tablas"),
        ("VENTAS.DIARIO", "OTRA.DIARIO", ErrorSAS, "mlsas sas librerias"),
        ("SEMANA, t.PRODUCTO;", "SEMANA;", ErrorSAS, "avisos_permitidos: remezcla"),
        ("&LIB..VENTAS_SEMANA", "&LIB..OTRA", ErrorSAS, "no creó TRABAJO.VENTAS_SEMANA"),
        ("&LIB..VENTAS_SEMANA", "VENTAS_SEMANA", ErrorSAS, "La creó en WORK.VENTAS_SEMANA"),
        ("filas_minimas: 10", "filas_minimas: 1,000", ErrorDatos, "24 filas y el mínimo es 1,000"),
        ("llave: SEMANA, PRODUCTO", "llave: SEMANA", ErrorDatos, "repite 8 valores"),
        ("llave: SEMANA, PRODUCTO", "llave: ZONA", ErrorConfiguracion, "nombra ZONA"),
        ("&LIB..VENTAS_SEMANA", "VENTAS.SEMANA", ErrorGuardia, "No se envió nada a SAS"),
        ("between &DESDE and &HASTA", "<= today()", ErrorGuardia, "fecha_sistema"),
        ("proc sql;", "data a; set b; run; proc sql;", ErrorSAS, "simulador"),
        (" format=date9.", "", ErrorDatos, "llegó como número"),
    ],
)
def test_un_paso_que_falla_dice_donde_y_que_hacer(p, corte, viejo, nuevo, error, mensaje):
    assert viejo in VENTAS
    programa(p, "01_ventas.sas", VENTAS.replace(viejo, nuevo))
    with pytest.raises(error) as fallo:
        extraer(p, corte)
    assert mensaje in str(fallo.value)
    assert not (p.raiz / "datos").exists()


def test_la_fuente_que_no_llega_al_corte_sale_con_codigo_4(p, corte):
    with pytest.raises(DatosNoListos) as error:
        extraer(p, corte.mas(1))
    assert error.value.codigo_salida == 4 and "--corte 2026-01-19" in error.value.que_hacer
    # También si la fecha llega (hay semanas planeadas) pero el objetivo no.
    medio = "sum(case when t.FECHA < '12JAN2026'd then t.UNIDADES end) as UNIDADES"
    programa(p, "01_ventas.sas", VENTAS.replace("sum(t.UNIDADES) as UNIDADES", medio))
    with pytest.raises(DatosNoListos, match="El último dato de UNIDADES"):
        extraer(p, corte)


@pytest.mark.parametrize("dia", ["t.FECHA", "dhms(t.FECHA, 0, 0, 0)"])
def test_por_dia_un_domingo_cerrado_no_detiene_la_corrida_del_lunes(p, dia):
    """Un negocio que cierra los domingos no tendría pronóstico los lunes."""
    p.datos.fecha, p.datos.frecuencia, p.sas.historia = "dia", "diaria", 60
    con_hora = "datetime20." if "dhms" in dia else "date9."
    diario = VENTAS.replace("SEMANA, PRODUCTO", "DIA, PRODUCTO").replace(
        "fecha: SEMANA", "fecha: DIA"
    )
    diario = diario.replace(
        "intnx('week.2', t.FECHA, 0, 'b') as SEMANA format=date9.",
        f"{dia} as DIA format={con_hora}",
    )
    diario = diario.replace("calculated SEMANA", "calculated DIA")
    programa(p, "01_ventas.sas", diario)
    programa(
        p,
        "02_base.sas",
        BASE.replace("SEMANA, PRODUCTO", "DIA, PRODUCTO").replace("fecha: SEMANA", "fecha: DIA"),
    )
    dias = pd.date_range("2025-11-03", "2026-01-24")  # hasta un sábado
    feriado = pd.Timestamp("2026-01-14")
    filas = [
        (x, producto, 5.0)
        for x in dias[(dias.day_of_week != 6) & (dias != feriado)]
        for producto in "ABC"
    ]
    with SesionSimulada.desde_entorno(p) as s:
        s.subir(pd.DataFrame(filas, columns=["FECHA", "PRODUCTO", "UNIDADES"]), "VENTAS", "DIARIO")
    dicho = []
    m = extraccion.extraer(p, "historia", p.periodo("2026-01-25"), anotar=dicho.append)
    assert m["avisos"] == []  # tampoco dice que falta historia: el primer día pedido fue sin ventas
    assert "nunca trae: se toma como cerrado" in " ".join(dicho)
    # El lunes sin ventas es una carga que no llegó, y un feriado suelto no se distingue de eso.
    for corte, ultimo in (("2026-01-26", "2026-01-24"), ("2026-01-14", "2026-01-13")):
        with pytest.raises(DatosNoListos, match=f"llega hasta {ultimo}"):
            extraer(p, p.periodo(corte))
    # Los otros tipos predicen los casos del día, y ese día no hay ninguno.
    p.caso.tipo = "regresion"
    with pytest.raises(DatosNoListos, match="no hay casos que predecir") as e:
        extraer(p, p.periodo("2026-01-25"))
    assert "No hay nada que corregir" in e.value.que_hacer


PANADERIA = """/* mlsas
descripcion: Unidades por día y producto
crea: VENTAS_DIA
llave: DIA, PRODUCTO
fecha: DIA
*/
proc sql;
  create table &LIB..VENTAS_DIA as
  select t.FECHA as DIA format=date9., t.PRODUCTO, sum(t.UNIDADES) as UNIDADES
  from VENTAS.DIARIO as t
  where t.FECHA between &DESDE and &HASTA
  group by t.FECHA, t.PRODUCTO;
quit;
"""
CON_FERIADOS = """/* mlsas
descripcion: Una fila por día y producto, también de los que vienen
crea: BASE
llave: DIA, PRODUCTO
fecha: DIA
avisos_permitidos: cartesiano
*/
proc sql;
  create table &LIB..BASE as
  select c.FECHA as DIA format=date9., p.PRODUCTO, v.UNIDADES, c.FERIADO
  from VENTAS.CALENDARIO as c
  inner join VENTAS.PRODUCTOS as p on p.PRECIO > 0
  left join &LIB..VENTAS_DIA as v on v.DIA = c.FECHA and v.PRODUCTO = p.PRODUCTO
  where c.FECHA between &DESDE and &CORTE_FIN + 7;
quit;
"""


@pytest.fixture
def panaderia(p):
    """Vende todos los días menos los domingos y los feriados, y su calendario los anuncia."""
    p.datos.fecha, p.datos.frecuencia, p.sas.historia = "dia", "diaria", 60
    p.datos.conocidas_futuro = ["feriado"]
    programa(p, "01_ventas.sas", PANADERIA)
    programa(p, "02_base.sas", CON_FERIADOS)
    dias = pd.date_range("2025-11-03", "2026-02-10")
    feriados = pd.to_datetime(["2025-12-08", "2025-12-25", "2026-01-01", "2026-01-15"])
    calendario = pd.DataFrame({"FECHA": dias, "FERIADO": dias.isin(feriados).astype(float)})
    with SesionSimulada.desde_entorno(p) as s:
        productos = s.leer("VENTAS", "PRODUCTOS")["PRODUCTO"]
        abre = dias[(dias.day_of_week != 6) & ~dias.isin(feriados) & (dias < "2026-01-21")]
        filas = [(x, producto, 5.0 + x.day_of_week) for x in abre for producto in productos]
        s.subir(pd.DataFrame(filas, columns=["FECHA", "PRODUCTO", "UNIDADES"]), "VENTAS", "DIARIO")
        s.subir(calendario, "VENTAS", "CALENDARIO")
    return p


@pytest.mark.parametrize("en_cero", [False, True])
def test_por_dia_el_siguiente_a_un_feriado_tambien_corre(panaderia, en_cero):
    """La base dice que ese día fue feriado, y los feriados de antes tampoco trajeron ventas."""
    p = panaderia
    if en_cero:
        programa(p, "02_base.sas", CON_FERIADOS.replace(
            "v.UNIDADES,", "coalesce(v.UNIDADES, 0) as UNIDADES,"))  # fmt: skip
    dicho = []
    m = extraccion.extraer(p, "historia", p.periodo("2026-01-15"), anotar=dicho.append)
    assert "se toma como cerrado" in " ".join(dicho)
    # Retomar desde el segundo paso no olvida que al primero le faltaba ese día.
    dicho.clear()
    extraccion.extraer(p, "historia", p.periodo("2026-01-15"), anotar=dicho.append, desde=2)
    assert "se toma como cerrado" in " ".join(dicho) and len(m["pasos"]) == 2
    base = datos.cargar(p, "historia", p.periodo("2026-01-15")).df
    avisos = datos.validar(p.datos, base, "pronostico", p.periodo("2026-01-15"), en_marcha=True)
    assert [x for x in avisos if x.gravedad == "error" or "suma" in x.mensaje] == []

    # Un jueves cualquiera sin ventas es una carga que no llegó, y se dice hasta dónde hay.
    for desde in (None, 2):
        with pytest.raises(DatosNoListos, match="VENTAS_DIA llega hasta 2026-01-20") as e:
            extraer(p, p.periodo("2026-01-22"), desde=desde)
        assert "--corte 2026-01-20" in e.value.que_hacer and "feriado" in e.value.que_hacer
    # Y si por eso falla otro paso, lo primero que se dice es que faltan los datos.
    programa(p, "02_base.sas", CON_FERIADOS.replace("FERIADO", "NO_EXISTE"))
    with pytest.raises(DatosNoListos, match="llega hasta 2026-01-20"):
        extraer(p, p.periodo("2026-01-22"))


def test_sin_quien_anuncie_el_feriado_se_detiene_enseguida(panaderia):
    p = panaderia
    p.datos.conocidas_futuro = []
    programa(p, "02_base.sas", CON_FERIADOS.replace("BASE as", "BASE as error"))
    with pytest.raises(DatosNoListos, match="llega hasta 2026-01-14") as e:
        extraer(p, p.periodo("2026-01-15"))
    assert "datos.conocidas_futuro" in e.value.que_hacer


def test_un_paso_que_falla_no_deja_pasar_la_tabla_de_la_corrida_anterior(p, corte):
    extraer(p, corte)
    programa(p, "01_ventas.sas", VENTAS.replace("&LIB..VENTAS_SEMANA as", "&LIB..OTRA as"))
    with pytest.raises(ErrorSAS, match="no creó"):
        extraer(p, corte)
    with SesionSimulada.desde_entorno(p) as s:
        assert not s.existe("TRABAJO", "VENTAS_SEMANA")


def test_una_nota_se_puede_aceptar_por_escrito(p, corte):
    codigo = VENTAS.replace("fecha: SEMANA\n", "fecha: SEMANA\navisos_permitidos: remezcla\n")
    codigo = codigo.replace("llave: SEMANA, PRODUCTO\n", "").replace(
        "SEMANA, t.PRODUCTO;", "SEMANA;"
    )
    programa(p, "01_ventas.sas", codigo)
    sin_llave = BASE.replace("llave: SEMANA, PRODUCTO\n", "")
    programa(p, "02_base.sas", sin_llave.replace("select v.*", "select distinct v.*"))
    assert extraer(p, corte)["filas"] == 8 * 3
    # Aceptar la nota no deja pasar una base con casos repetidos, aunque nadie declare la llave.
    programa(p, "02_base.sas", sin_llave)
    with pytest.raises(ErrorDatos, match="repiten producto [+] semana"):
        extraer(p, corte)


def test_una_base_de_otro_corte_no_pasa_en_ningun_tipo_de_modelo(p, corte):
    p.caso.tipo = "regresion"
    for nombre, codigo in (("01_ventas.sas", VENTAS), ("02_base.sas", BASE)):
        programa(p, nombre, codigo.replace("fecha: SEMANA\n", ""))
    viejo = BASE.replace("fecha: SEMANA\n", "")
    viejo = viejo.replace("p.PRODUCTO;", "p.PRODUCTO\n  where v.SEMANA < &CORTE_INI;")
    assert extraer(p, corte)["filas"] == 24
    programa(p, "02_base.sas", viejo)
    with pytest.raises(DatosNoListos, match="llega hasta 2026-01-12"):
        extraer(p, corte)


def test_si_se_corta_al_guardar_no_queda_un_manifiesto_de_otra_base(p, corte, monkeypatch):
    extraer(p, corte)
    monkeypatch.setattr(extraccion.salida, "volcar_json", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        extraer(p, corte)
    assert not (p.carpeta_datos("historia", corte) / "manifiesto.json").exists()


def test_no_se_toca_sas_si_un_paso_posterior_escribe_donde_no_debe(p, corte):
    programa(p, "02_base.sas", BASE.replace("&LIB..BASE", "VENTAS.BASE"))
    with pytest.raises(ErrorGuardia, match=r"02_base\.sas, línea 8"):
        extraer(p, corte)
    assert not (p.estado / "bitacoras").exists()


def test_llave_vacia_y_avisos_quedan_en_el_manifiesto(p, corte):
    vacia = VENTAS.replace(
        "t.PRODUCTO,", "case when t.PRODUCTO ne 'C' then t.PRODUCTO end as PRODUCTO,"
    )
    vacia = vacia.replace("SEMANA, t.PRODUCTO;", "SEMANA, calculated PRODUCTO;")
    programa(p, "01_ventas.sas", vacia)
    programa(p, "02_base.sas", BASE.replace("v.*, p.PRECIO", "v.*, p.*"))
    pasos = extraer(p, corte)["pasos"]
    assert pasos[0]["avisos"] == ["llave_vacia: 8 filas de VENTAS_SEMANA sin PRODUCTO"]
    assert pasos[1]["avisos"][0].startswith("columna_repetida: ")


# --- retomar, revisar y comparar --------------------------------------------------------------


def test_desde_reutiliza_solo_lo_que_es_del_mismo_corte_y_programa(p, corte):
    programa(p, "02_base.sas", BASE.replace("p.PRECIO", "p.PRECIOS"))
    with pytest.raises(ErrorSAS, match="--desde 02"):
        extraer(p, corte)
    programa(p, "02_base.sas", BASE)
    m = extraer(p, corte, desde=2)
    assert m["pasos"][0]["reutilizado"] and m["filas"] == 24
    with pytest.raises(ErrorDatos, match="es de otro corte"):
        extraer(p, corte.mas(-1), desde=2)
    with pytest.raises(ErrorConfiguracion, match="No hay un paso 07"):
        extraer(p, corte, desde=7)
    with SesionSimulada.desde_entorno(p) as s:
        s.enviar("proc sql; delete from TRABAJO.VENTAS_SEMANA where PRODUCTO = 'A'; quit;")
    with pytest.raises(ErrorDatos, match="cambió después"):
        extraer(p, corte, desde=2)
    programa(p, "01_ventas.sas", VENTAS.replace("sum(t.UNIDADES)", "2 * sum(t.UNIDADES)"))
    with pytest.raises(ErrorDatos, match="otra versión del programa"):
        extraer(p, corte, desde=2)


def test_desde_con_work_explica_que_se_borra(p, corte):
    p = _proyecto(p.raiz, libreria_trabajo="WORK")
    assert extraer(p, corte)["filas"] == 24
    with pytest.raises(ErrorDatos, match="WORK se borra al cerrar la sesión"):
        extraer(p, corte, desde=2)


def test_solo_revisar_no_se_conecta(p, corte, monkeypatch):
    monkeypatch.setattr(extraccion, "abrir", lambda p: pytest.fail("se conectó a SAS"))
    programa(p, "02_base.sas", BASE.replace("left join", "inner join").replace("v.*", "v.*, p.*"))
    r = extraer(p, corte, solo_revisar=True)
    assert r["macros"]["CORTE"] == "20260119"
    assert [x["crea"] for x in r["pasos"]] == [["VENTAS_SEMANA"], ["BASE"]]
    assert r["pasos"][0]["hallazgos"] == []
    [hallazgo] = r["pasos"][1]["hallazgos"]
    assert hallazgo.gravedad == "aviso" and "02_base.sas, línea 9" in hallazgo.donde


def test_solo_revisar_nota_un_parametro_que_falto_escribir(p, corte):
    """En la rama iba el programa y se quedó fuera el parámetro nuevo de proyecto.yaml."""
    propia = VENTAS.replace("proc sql", "%let MINIMO = 1;\nproc sql", 1)
    programa(p, "01_ventas.sas", propia)
    programa(p, "02_base.sas", BASE.replace("quit;", "quit; %put &MINIMO &CAMBIO;"))
    pasos = extraer(p, corte, solo_revisar=True)["pasos"]
    assert pasos[0]["hallazgos"] == []
    [hallazgo] = pasos[1]["hallazgos"]  # &MINIMO la define el primer paso
    assert "&CAMBIO no está definida" in hallazgo.mensaje
    p.sas.parametros["cambio"] = date(2026, 3, 1)
    assert extraer(p, corte, solo_revisar=True)["pasos"][1]["hallazgos"] == []


def test_compara_con_el_corte_anterior(p, corte):
    extraer(p, corte.mas(-1))
    codigo = VENTAS.replace("sum(t.UNIDADES)", "10 * sum(t.UNIDADES)")
    programa(
        p, "01_ventas.sas", codigo.replace("&DESDE and", "&CORTE_INI and").replace("10\n", "1\n")
    )
    programa(p, "02_base.sas", BASE.replace("p.PRECIO", "p.PRECIO as COSTO"))
    historia, *avisos = extraer(p, corte)["avisos"]
    assert historia.startswith("la base empieza en 2026-01-19 y se pidió desde 2025-12-01")
    assert [a.removeprefix("Comparado con 2026-01-12, ")[:28] for a in avisos] == [
        "las filas cambiaron -88%: de",
        "columnas nuevas: costo",
        "columnas que ya no vienen: p",
        "la media de unidades cambió ",
    ]


# --- los programas y sus encabezados ----------------------------------------------------------


@pytest.mark.parametrize(
    ("viejo", "nuevo", "mensaje"),
    [
        ("/* mlsas", "/* nota", "no tiene encabezado"),
        ("crea: VENTAS_SEMANA\n", "", "no dice qué tabla crea"),
        ("crea:", "tabla:", "campo desconocido, 'tabla'"),
        ("llave:", "llaves:", "¿Quisiste escribir 'llave'?"),
        ("crea: VENTAS_SEMANA", "crea: TRABAJO.VENTAS", "la librería la pone el kit"),
        ("crea: VENTAS_SEMANA", "crea: BASE", "repiten crea BASE"),
        ("filas_minimas: 10", "filas_minimas: muchas", "un número entero"),
        ("fecha: SEMANA", "fecha: SEMANA, DIA", "una sola columna"),
    ],
)
def test_encabezados_con_problemas(p, corte, viejo, nuevo, mensaje):
    programa(p, "01_ventas.sas", VENTAS.replace(viejo, nuevo, 1))
    with pytest.raises(ErrorConfiguracion) as error:
        extraer(p, corte)
    assert mensaje in str(error.value)


def test_carpeta_sin_programas_o_con_nombres_raros(p, corte):
    programa(p, "ventas.sas", VENTAS)
    with pytest.raises(ErrorConfiguracion, match="no empieza con un número"):
        extraer(p, corte)
    for archivo in (p.raiz / "sas" / "historia").iterdir():
        archivo.unlink()
    with pytest.raises(ErrorConfiguracion, match="No hay programas SAS"):
        extraer(p, corte)
    programa(p, "01_ventas.sas", VENTAS)
    with pytest.raises(ErrorConfiguracion, match="Ningún paso de 'historia' crea BASE"):
        extraer(p, corte)


def test_encabezado_con_explicaciones_y_codigo_guardado_en_windows(p, corte):
    codigo = VENTAS.replace("llave: SEMANA, PRODUCTO", "llave: SEMANA, PRODUCTO   (no se repite)")
    codigo = codigo.replace("Unidades por semana", "Unidades del año (netas)").replace("\n", "\r\n")
    programa(p, "01_ventas.sas", codigo, "cp1252")
    [paso, _] = extraccion.leer_pasos(p, "historia")
    assert paso.descripcion == "Unidades del año (netas) y producto"
    assert paso.llave == ["SEMANA", "PRODUCTO"] and paso.filas_minimas == 10
    assert extraer(p, corte)["filas"] == 24


# --- variables macro --------------------------------------------------------------------------


def test_macros_de_un_corte_mensual(tmp_path):
    p = _proyecto(tmp_path, historia=24, parametros={"zona": "NORTE"})
    p.datos.frecuencia = "mensual"
    p.sas.conjuntos["historia"].parametros = {"desde_alta": date(2020, 1, 31), "nuevos": True}
    assert extraccion.macros(p, "historia", p.periodo("2026-01")) == {
        "LIB": "TRABAJO",
        "CORTE": "202601",
        "CORTE_INI": "'01JAN2026'd",
        "CORTE_FIN": "'31JAN2026'd",
        "DESDE": "'01FEB2024'd",
        "HASTA": "'31JAN2026'd",
        "DESDE_DT": "'01FEB2024:00:00:00'dt",
        "HASTA_DT": "'01FEB2026:00:00:00'dt",
        "DESDE_AAAAMM": "202402",
        "HASTA_AAAAMM": "202601",
        "HORIZONTE": "1",
        "ZONA": "NORTE",
        "DESDE_ALTA": "'31JAN2020'd",
        "NUEVOS": "1",
    }


def test_macros_de_un_corte_semanal(tmp_path):
    p = _proyecto(tmp_path, historia=4)
    m = extraccion.macros(p, "historia", p.periodo("2026-01-28"))
    assert m["CORTE"] == "20260126" and m["CORTE_FIN"] == "'01FEB2026'd"
    assert m["DESDE"] == "'05JAN2026'd" and m["HASTA_DT"] == "'02FEB2026:00:00:00'dt"
    assert "%let CORTE = 20260126;\n" in extraccion.como_let(m)


def test_el_horizonte_llega_solo_y_no_se_contradice(tmp_path):
    """Con otro número, las promociones de los últimos períodos se perderían sin aviso."""
    p = _proyecto(tmp_path, parametros={"HORIZONTE": 3})
    p.validacion.horizonte = 3
    assert extraccion.macros(p, "historia", p.periodo("2026-01-26"))["HORIZONTE"] == "3"
    p.validacion.horizonte = 7
    with pytest.raises(ErrorConfiguracion, match="HORIZONTE: 3 y validacion.horizonte es 7"):
        extraccion.macros(p, "historia", p.periodo("2026-01-26"))
    p.sas.parametros = {}
    assert extraccion.macros(p, "historia", p.periodo("2026-01-26"))["HORIZONTE"] == "7"
    p.caso.tipo, p.sas.parametros = "clasificacion", {"HORIZONTE": 3}  # ahí significa otra cosa
    assert extraccion.macros(p, "historia", p.periodo("2026-01-26"))["HORIZONTE"] == "3"


@pytest.mark.parametrize(
    "parametros",
    [
        {"HASTA": 1},
        {"BODEGAS": ["B1", "B2"]},
        {"X": "1; drop"},
        {"X": "'abierta"},
        {"mal nombre": 1},
    ],
)
def test_parametros_que_no_se_pueden_usar(tmp_path, parametros):
    p = _proyecto(tmp_path, parametros=parametros)
    with pytest.raises((ErrorConfiguracion, ErrorSAS)):
        extraccion.macros(p, "historia", p.periodo("2026-01-26"))


# --- publicar ---------------------------------------------------------------------------------


@pytest.fixture
def predicciones():
    return pd.DataFrame(
        {
            "corte": pd.Timestamp("2026-01-19"),
            "producto": ["A", "B"],
            "semana": pd.to_datetime(["2026-01-26", "2026-01-26"]),
            "prediccion": [10.5, 20.0],
            "modelo": "v1",
        }
    )


def test_publicar_se_puede_repetir(p, corte, predicciones):
    with SesionSimulada.desde_entorno(p) as s:
        primera = extraccion.publicar(p, predicciones, corte, s)
        assert primera == {
            "tabla": "TRABAJO.PREDICCIONES",
            "corte": "2026-01-19",
            "filas": 2,
            "creada": True,
        }
        otro = predicciones.assign(prediccion=1.0)
        extraccion.publicar(p, otro, corte.mas(1), s)
        repetida = extraccion.publicar(p, predicciones.assign(prediccion=[7.0, None]), corte, s)
        assert repetida["filas"] == 2 and not repetida["creada"]
        final = s.leer("TRABAJO", "PREDICCIONES").sort_values(["CORTE", "PRODUCTO"])
        assert final["CORTE"].dt.strftime("%m-%d").tolist() == ["01-19", "01-19", "01-26", "01-26"]
        assert final["PREDICCION"].fillna(-1).tolist() == [7, -1, 1, 1]
        assert not s.tablas("WORK")


def test_publicar_no_toca_la_tabla_si_no_calza(p, corte, predicciones):
    with SesionSimulada.desde_entorno(p) as s:
        extraccion.publicar(p, predicciones, corte, s)
        for cambio, mensaje in (
            (predicciones.drop(columns="modelo"), "sobra MODELO"),
            (predicciones.assign(alto=1.0), "falta ALTO"),
            (predicciones.assign(modelo=2.0), "MODELO es de otro tipo"),
            (predicciones.assign(producto="LARGO"), "PRODUCTO no cabe"),
        ):
            with pytest.raises(ErrorDatos, match=mensaje):
                extraccion.publicar(p, cambio, corte, s)
        assert len(s.leer("TRABAJO", "PREDICCIONES")) == 2


def test_publicar_solo_donde_se_permite(p, corte, predicciones):
    with SesionSimulada.desde_entorno(p) as s:
        for tabla, error in (("VENTAS.P", ErrorGuardia), ("PREDICCIONES", ErrorConfiguracion)):
            p.produccion.tabla_sas = tabla
            with pytest.raises(error):
                extraccion.publicar(p, predicciones, corte, s)
        p.produccion.tabla_sas = "TRABAJO.P"
        with pytest.raises(ErrorDatos, match="No hay predicciones"):
            extraccion.publicar(p, predicciones.iloc[:0], corte, s)
