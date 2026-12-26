"""Escaneo y perfil contra un SAS falso.

``SasFalso`` contesta sólo lo que el catálogo pregunta: las tablas ``dictionary.*`` salen de
listas escritas aquí y los agregados se calculan en SQLite. Comprueba la lógica y el texto de los
programas; no comprueba que SAS los acepte.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from mlsas.catalogo import almacen, codigos, corte, escaneo, lectura, perfil, validar
from mlsas.errores import ErrorConfiguracion, ErrorDatos, ErrorSAS
from mlsas.sas.sesion import Sesion

ORIGEN = date(1960, 1, 1)
AHORA = "2026-12-26T09:00:00"


def dias(texto: str) -> int:
    return (date.fromisoformat(texto) - ORIGEN).days


class SasFalso(Sesion):
    metodo = "iom"

    def __init__(self, metodo: str = "iom") -> None:
        self.metodo = metodo
        self.definidas: dict[str, dict] = {}
        self.enviados: list[str] = []
        self.work: dict[str, pd.DataFrame] = {}
        self.formatos: dict[str, list[tuple]] = {}
        self.falla: dict[str, str] = {}  # texto del programa -> línea ERROR que devuelve
        self.motor = "V9"
        self.base = sqlite3.connect(":memory:")

    def agregar(self, tabla: str, columnas: list[tuple], filas: list[tuple] | None = None, **mas):
        """``columnas``: (nombre, tipo, largo, formato, etiqueta)."""
        self.definidas[tabla] = {"columnas": columnas, "filas": len(filas or ()), **mas}
        if filas is not None:
            nombres = [c[0] for c in columnas]
            df = pd.DataFrame(filas, columns=nombres)
            df.to_sql(tabla.replace(".", "__"), self.base, index=False, if_exists="replace")
        return self

    # --- lo que pide la clase Sesion ------------------------------------------------------

    def enviar(self, codigo: str) -> str:
        self.enviados.append(codigo)
        for texto, error in self.falla.items():
            if texto in codigo:
                return error
        if "drop table" in codigo:
            return ""
        if "proc means" in codigo:
            self._percentiles(codigo)
        elif "proc format" in codigo:
            pedidos = re.search(r"select (.*?);", codigo)[1].split()
            filas = [(n, *f) for n in pedidos for f in self.formatos[n]]
            campos = ["FMTNAME", "TYPE", "START", "END", "LABEL", "HLO"]
            self.work["_MLSAS_FMT"] = pd.DataFrame(filas, columns=campos)
        elif creada := re.search(r"create table work\.(\w+) as\s+(.*?);\s*quit;", codigo, re.S):
            destino, select = creada[1].upper(), creada[2]
            fuente = re.search(r"from dictionary\.(\w+)", select)
            self.work[destino] = (
                self._diccionario(fuente[1], select) if fuente else self._sql(select)
            )
            if not fuente:
                self.work[destino].to_sql(
                    f"work__{destino}", self.base, index=False, if_exists="replace"
                )
        else:
            raise AssertionError(f"programa inesperado:\n{codigo}")
        return "NOTE: listo"

    def _sql(self, select: str) -> pd.DataFrame:
        def fecha(m: re.Match[str]) -> str:
            dia = datetime.strptime(m[1], "%d%b%Y").date()
            n = (dia - ORIGEN).days
            return str(n * 86400 if m[0].endswith("dt") else n)

        select = re.sub(r"'(\d\d[A-Z]{3}\d{4})(?::00:00:00)?'dt?", fecha, select)
        select = re.sub(r"\b(DWH|work)\.(\w+)", r"\1__\2", select, flags=re.I)
        return pd.read_sql_query(select, self.base)

    def _percentiles(self, codigo: str) -> None:
        tabla, donde = re.search(r"data=(\S+?)\(where=\((.*?)\)\) noprint", codigo).groups()
        columnas = re.search(r"var (.*?);", codigo)[1].split()
        df = self._sql(f"select {', '.join(columnas)} from {tabla} where {donde}")
        fila = {
            f"p{n}_{i}": df[c].quantile(n / 100)
            for n in (10, 50, 90)
            for i, c in enumerate(columnas)
        }
        self.work["_MLSAS_PCT"] = pd.DataFrame([fila])

    def _diccionario(self, cual: str, select: str) -> pd.DataFrame:
        if cual == "libnames":
            return pd.DataFrame({"engine": [self.motor]})
        if cual == "options":
            return pd.DataFrame({"setting": ["(WORK LIBRARY)"]})
        if cual == "catalogs":
            return pd.DataFrame(
                [
                    ("DWH", "FORMATS", n.lstrip("$"), "FORMATC" if n[0] == "$" else "FORMAT")
                    for n in self.formatos
                ],
                columns=["libname", "memname", "objname", "objtype"],
            )
        libreria = re.search(r"libname = '(\w+)'", select)[1]
        prefijo = (re.search(r"memname like '(\w*)%'", select) or ["", ""])[1]
        filas = []
        for tabla, d in self.definidas.items():
            lib, nombre = tabla.split(".")
            if lib != libreria or not nombre.startswith(prefijo):
                continue
            if cual == "tables":
                n = d.get("nobs", d["filas"])
                filas.append(
                    {
                        "memname": nombre,
                        "memtype": "DATA",
                        "memlabel": d.get("etiqueta"),
                        "modate": d.get("modate", pd.Timestamp("2026-12-05 06:40:00")),
                        "nobs": n,
                        "nlobs": n,
                    }
                )
            elif cual == "columns":
                orden = d.get("orden", ())
                filas += [
                    {
                        "memname": nombre,
                        "name": c,
                        "type": t,
                        "length": float(largo),
                        "varnum": float(i),
                        "label": e or None,
                        "format": f,
                        "sortedby": orden.index(c) + 1 if c in orden else 0,
                    }
                    for i, (c, t, largo, f, e) in enumerate(d["columnas"], 1)
                ][::-1]
            elif cual == "indexes":
                filas += [
                    {
                        "libname": lib,
                        "memname": nombre,
                        "indxname": "IX",
                        "indxpos": i * 8,
                        "name": c,
                        "unique": "yes",
                    }
                    for i, c in enumerate(d.get("indice", ()))
                ]
        return pd.DataFrame(filas)

    def leer(self, libreria, tabla, columnas=None, donde=""):
        if libreria.upper() == "WORK":
            if tabla.upper() not in self.work:
                raise ErrorSAS(f"No existe WORK.{tabla}")
            return self.work[tabla.upper()]
        assert self.metodo == "simulado", "en SAS no se bajan filas"
        return self._sql(f"select {', '.join(columnas)} from {libreria}.{tabla} where {donde}")

    def subir(self, df, libreria, tabla):
        raise AssertionError("el catálogo no sube tablas")

    def librerias(self):
        return ["WORK", *{t.split(".")[0] for t in self.definidas}]

    def tablas(self, libreria):
        return [
            {
                "nombre": t.split(".")[1],
                "tipo": "DATA",
                "filas": d.get("nobs", d["filas"]),
                "etiqueta": d.get("etiqueta", ""),
                "modificada": "",
            }
            for t, d in self.definidas.items()
            if t.startswith(f"{libreria}.")
        ]

    def columnas(self, libreria, tabla):
        campos = ("nombre", "tipo", "largo", "formato", "etiqueta")
        return [
            dict(zip(campos, c, strict=True))
            for c in self.definidas[f"{libreria}.{tabla}"]["columnas"]
        ]

    def cerrar(self):
        pass


CLIENTES = [
    ("ID_CLIENTE", "char", 12, "$12.", "IDENTIFICADOR DEL CLIENTE"),
    ("FECHA_CORTE", "num", 8, "DATE9.", "FECHA DE CIERRE"),
    ("SEGMENTO", "char", 1, "$SEGMEN.", "SEGMENTO COMERCIAL"),
    ("SALDO", "num", 8, "COMMA20.2", "SALDO TOTAL AL CIERRE"),
    ("COD_PRODUCTO", "char", 4, "", "PRODUCTO PRINCIPAL"),
    ("NOMBRE_COMPLETO", "char", 80, "", "NOMBRE DEL CLIENTE"),
    ("EDAD", "num", 3, "", ""),
]


def filas_clientes() -> list[tuple]:
    """Tres cortes; noviembre está a medias, octubre trae una clave repetida y dos vacías."""
    filas = []
    for corte_, n in (("2026-09-30", 1000), ("2026-10-31", 1010), ("2026-11-30", 430)):
        for i in range(n):
            segmento = "ABC"[i % 3] if i >= 7 else "Q"
            saldo = None if i % 50 == 0 else float((i * 37) % 9000 + 1)
            producto = f"P{i % 4}" if i % 10 else None
            filas.append((f"{i:012d}", dias(corte_), segmento, saldo, producto, "Ana", 20 + i % 50))
    octubre = dias("2026-10-31")
    filas += [("000000000005", octubre, "A", 1.0, "P1", "Ana", 30)] * 2
    filas += [(None, octubre, "A", 1.0, "P1", "Ana", 30)] * 3
    return filas


@pytest.fixture
def sas() -> SasFalso:
    s = SasFalso()
    s.agregar(
        "DWH.CLIENTES_MES",
        CLIENTES,
        filas_clientes(),
        etiqueta="Clientes por mes",
        orden=("FECHA_CORTE", "ID_CLIENTE"),
        indice=("ID_CLIENTE", "FECHA_CORTE"),
    )
    s.agregar(
        "DWH.PRODUCTOS",
        [("COD_PRODUCTO", "char", 4, "", ""), ("DESC_PRODUCTO", "char", 60, "", "")],
        [("P0", "uno"), ("P1", "dos"), ("P2", "tres"), ("P2", "tres bis")],
    )
    s.agregar(
        "DWH.MOVIMIENTOS",
        [("FECHA_MOV", "num", 8, "DATETIME20.", None)],
        nobs=float("nan"),
        modate=pd.NaT,
    )
    s.formatos["$SEGMEN"] = [
        ("C", "A", "A", "Premium", ""),
        ("C", "B", "B", "Masivo", ""),
        ("C", "**OTHER**", "**OTHER**", "Sin clasificar", "O"),
    ]
    return s


@pytest.fixture
def carpeta(tmp_path, monkeypatch):
    """Un catálogo suelto, sin proyecto."""
    ruta = tmp_path / "catalogo"
    ruta.mkdir()
    monkeypatch.setenv("MLSAS_CATALOGO", str(ruta))
    monkeypatch.chdir(tmp_path)
    return ruta


def escanear(sas, **mas):
    return escaneo.escanear(None, "dwh", sesion=sas, ahora=AHORA, **mas)


# --- escaneo --------------------------------------------------------------------------------


def test_escaneo_guarda_lo_que_dice_el_diccionario(sas, carpeta):
    r = escanear(sas)
    assert r["altas"] == ["DWH.CLIENTES_MES", "DWH.MOVIMIENTOS", "DWH.PRODUCTOS"]
    assert r["fichas_creadas"] == r["altas"] and not r["avisos"]
    c = almacen.Catalogo.abrir(None)
    fila = c.auto("DWH.CLIENTES_MES")
    assert fila["filas"] == "2445" and fila["modificada"] == "2026-12-05T06:40:00"
    assert fila["orden"] == "FECHA_CORTE ID_CLIENTE"
    assert fila["indices"] == "IX(ID_CLIENTE FECHA_CORTE) único"
    # Una base de datos no dice cuántas filas hay: vacío, nunca 0.
    assert c.auto("DWH.MOVIMIENTOS")["filas"] == ""
    columnas = {x["columna"]: x["tipo"] for x in c.leer("DWH.CLIENTES_MES", "columnas")}
    assert list(columnas) == [x[0] for x in CLIENTES]
    assert columnas["FECHA_CORTE"] == "fecha" and columnas["SALDO"] == "num"
    assert c.leer("DWH.MOVIMIENTOS", "columnas")[0]["tipo"] == "fechahora"


def test_el_programa_filtra_con_un_texto_fijo_y_nunca_con_upcase(sas, carpeta):
    escanear(sas)
    diccionario = [x for x in sas.enviados if "dictionary." in x]
    assert len(diccionario) == 4  # cada tabla del diccionario se consulta una sola vez
    assert all("libname = 'DWH'" in x and "upcase" not in x.lower() for x in diccionario)
    assert not any(re.search(r"from\s+DWH\.", x) for x in sas.enviados)  # no abre tablas


def test_un_patron_trae_la_familia_completa(sas, carpeta):
    for mes in ("202608", "202609", "202610", "202611"):
        sas.agregar(f"DWH.SALDOS_{mes}", [("ID", "char", 12, "", "")], [("1",)] * int(mes[-2:]))
    r = escanear(sas, patron="SALDOS_202611")
    assert r["altas"] == ["DWH.SALDOS_{AAAAMM}"] == r["familias"]
    c = almacen.Catalogo.abrir(None)
    assert c.auto("DWH.SALDOS_{AAAAMM}")["miembros"] == "202608..202611 (4)"
    assert c.leer("DWH.SALDOS_{AAAAMM}", "periodos")[-1] == {"periodo": "202611", "filas": "11"}
    with pytest.raises(ErrorConfiguracion, match="NADA"):
        escanear(sas, patron="NADA*")


def test_una_vista_rota_no_marca_tablas_como_ausentes(sas, carpeta):
    escanear(sas)
    del sas.definidas["DWH.PRODUCTOS"]
    sas.falla["dictionary.columns"] = "ERROR: Libref VIEJA is not assigned."
    r = escanear(sas)
    assert r["ausentes"] == [] and "VIEJA" in r["avisos"][0]
    # Las columnas que ya se conocían se conservan.
    assert almacen.Catalogo.abrir(None).leer("DWH.CLIENTES_MES", "columnas")


def test_sin_la_lista_de_tablas_el_escaneo_falla(sas, carpeta):
    sas.falla["dictionary.tables"] = "ERROR: Insufficient authorization."
    with pytest.raises(ErrorSAS, match="Insufficient"):
        escanear(sas)
    assert not (carpeta / "auto").exists()


def test_libreria_mal_escrita_o_sin_asignar(sas, carpeta):
    with pytest.raises(ErrorConfiguracion, match="no es el nombre"):
        escaneo.escanear(None, "DATAWAREHOUSE", sesion=sas)
    with pytest.raises(ErrorSAS, match="no está asignada") as e:
        escaneo.escanear(None, "OTRA", sesion=sas)
    assert "DWH" in e.value.que_hacer


def test_la_sesion_simulada_no_usa_el_diccionario(sas, carpeta):
    sas.metodo = "simulado"
    assert escanear(sas)["tablas"] == 3 and not sas.enviados


def test_las_listas_de_codigos_se_traen_solo_si_se_piden(sas, carpeta):
    assert escanear(sas)["codigos_disponibles"] == ["$SEGMEN"]
    assert not any("proc format" in x for x in sas.enviados)
    assert escanear(sas, con_codigos=True)["codigos"] == ["$SEGMEN"]
    programa = next(x for x in sas.enviados if "proc format" in x)
    assert "library=DWH.FORMATS" in programa and "cntlout=work." in programa
    c = almacen.Catalogo.abrir(None)
    texto = codigos.como_texto(codigos.ver(c, "segmen"))
    assert "A = Premium" in texto and "otros = Sin clasificar" in texto
    with pytest.raises(ErrorConfiguracion, match="NADA"):
        codigos.ver(c, "NADA")


# --- perfil ---------------------------------------------------------------------------------

HOY = date(2026, 12, 3)


def perfilar(sas, tabla="clientes_mes", corte="", **mas):
    mas = {"columna_corte": "FECHA_CORTE", "clave": ["ID_CLIENTE", "FECHA_CORTE"], **mas}
    return perfil.perfilar(None, tabla, corte, sesion=sas, hoy=HOY, **mas)


def test_perfil_elige_el_ultimo_corte_completo(sas, carpeta):
    escanear(sas)
    d = perfilar(sas)
    assert d["corte"] == "2026-10" and d["filas"] == "1,015"
    assert "medio cargar" in d["avisos"][0]
    assert d["periodos"] == [
        {"periodo": "2026-09", "filas": "1000"},
        {"periodo": "2026-10", "filas": "1015"},
        {"periodo": "2026-11", "filas": "430"},
    ]
    assert perfilar(sas, corte="2026-11")["corte"] == "2026-11"


def test_perfil_prueba_la_clave(sas, carpeta):
    escanear(sas)
    prueba = perfilar(sas, corte="2026-10")["pruebas"][0]
    # Dos claves repetidas (la 5 y la vacía) y tres filas sin clave: menos de 11, no se dicen.
    assert prueba["resultado"] == (
        "SE REPITE en menos de 11 casos (hasta 3 filas por clave); "
        "menos de 11 filas con la clave incompleta"
    )
    assert perfilar(sas, corte="2026-09")["pruebas"][0]["resultado"] == "no se repite"


def test_perfil_no_prueba_la_clave_si_la_tabla_no_tiene(sas, carpeta):
    def ficha_con(clave: str) -> None:
        texto = ficha.read_text(encoding="utf-8")
        ficha.write_text(re.sub(r"clave: (\[.*?\]|ninguna) ", f"clave: {clave} ", texto), "utf-8")

    def consejos() -> str:
        return " ".join(h.que_hacer for h in validar.validar(None, "clientes_mes")["hallazgos"])

    escanear(sas)
    ficha = carpeta / "tablas" / "dwh.clientes_mes.md"
    ficha_con("[ID_CLIENTE, FECHA_CORTE]")
    avisos = perfilar(sas, corte="2026-10", clave=())["avisos"]
    assert any("SE REPITE" in a and "va clave: ninguna" in a for a in avisos)
    assert "Si no la hay, escribe clave: ninguna." in consejos()

    ficha_con("ninguna")
    assert "escribe clave: ninguna" not in consejos()  # lo que midió el perfil ya está contestado
    d = perfilar(sas, corte="2026-10", clave=())
    assert d["pruebas"] == [] and not any("clave" in aviso for aviso in d["avisos"])


def test_perfil_no_lee_columnas_prohibidas_ni_muestra_extremos(sas, carpeta):
    escanear(sas)
    antes = len(sas.enviados)
    d = perfilar(sas, corte="2026-09")
    assert not any("NOMBRE_COMPLETO" in x for x in sas.enviados[antes:])
    assert d["prohibidas"] == ["NOMBRE_COMPLETO"]
    medidas = {m["columna"]: m for m in d["columnas"]}
    # Q tiene 7 filas: no aparece, y tampoco se puede calcular restando.
    assert "Q" not in medidas["SEGMENTO"]["valores"]
    assert medidas["SEGMENTO"]["valores"].endswith("otros (34%)")
    assert medidas["SALDO"]["p10"] and medidas["SALDO"]["vacios"] == "2%"
    # EDAD es de cuidado: percentiles sí, lista de valores no.
    assert medidas["EDAD"]["valores"] == "" and medidas["EDAD"]["p50"] == "44"
    with pytest.raises(ErrorConfiguracion, match="prohibida"):
        perfilar(sas, columnas=["NOMBRE_COMPLETO"])


def test_perfil_copia_el_corte_a_work_solo_si_la_tabla_vive_en_sas(sas, carpeta):
    escanear(sas)
    perfilar(sas, corte="2026-09")
    copias = [x for x in sas.enviados if "create table work._MLSAS_CORTE" in x]
    assert len(copias) == 1 and "between '01SEP2026'd and '30SEP2026'd" in copias[0]

    sas.motor, sas.enviados = "ORACLE", []
    escanear(sas)
    perfilar(sas, corte="2026-09")
    assert not any("_MLSAS_CORTE" in x for x in sas.enviados)


def test_perfil_queda_guardado_y_ver_lo_muestra(sas, carpeta):
    escanear(sas)
    ficha = carpeta / "tablas" / "dwh.clientes_mes.md"
    texto = ficha.read_text(encoding="utf-8")
    texto = texto.replace("clave: [] ", "clave: [ID_CLIENTE, FECHA_CORTE] ")
    texto = texto.replace(
        "cruces: [] ", 'cruces: [{con: DWH.PRODUCTOS, por: "COD_PRODUCTO", cardinalidad: "n:1"}] '
    )
    ficha.write_text(texto, encoding="utf-8")
    d = perfilar(sas, corte="2026-09", cruces=True, clave=())
    cruce = d["pruebas"][1]["resultado"]
    assert "DUPLICA: hasta 2 por llave" in cruce
    assert any("la ficha dice que no" in a for a in d["avisos"])
    visto = lectura.como_texto(lectura.ver(None, "clientes_mes"))
    assert "[perfil 2026-09: no se repite]" in visto and "2026-09: 1,000" in visto
    assert ficha.read_text(encoding="utf-8") == texto  # el perfil tampoco toca la ficha


def test_perfil_mide_el_periodo_que_le_sirve_al_proyecto(sas, carpeta):
    """Una tabla de facturas es diaria, y a un modelo mensual no le dice nada un solo día."""
    escanear(sas)
    ficha = carpeta / "tablas" / "dwh.clientes_mes.md"
    texto = ficha.read_text(encoding="utf-8")
    assert "granularidad: mes" in texto
    ficha.write_text(texto.replace("granularidad: mes", "granularidad: dia"), encoding="utf-8")
    d = perfilar(sas, corte="2026-10")
    assert d["corte"] == "2026-10" and "'01OCT2026'd and '31OCT2026'd" in d["filtro"]
    assert perfilar(sas, corte="2026-10-31")["corte"] == "2026-10-31"  # un día, si se pide

    cual = perfil._granularidad
    mensual, semanal = (SimpleNamespace(datos=SimpleNamespace(frecuencia=x)) for x in
                        ("mensual", "semanal"))  # fmt: skip
    assert (cual("dia", None, ""), cual("dia", semanal, ""), cual("dia", mensual, "")) == (
        "dia", "semana", "mes")  # fmt: skip
    assert cual("mes", semanal, "") == "mes" and cual("trimestre", mensual, "2026-10") == (
        "trimestre"
    )


def test_probar_otra_clave_no_acusa_a_la_de_la_ficha(sas, carpeta):
    escanear(sas)
    ficha = carpeta / "tablas" / "dwh.clientes_mes.md"
    texto = ficha.read_text(encoding="utf-8")
    ficha.write_text(texto.replace("clave: [] ", "clave: [ID_CLIENTE] "), encoding="utf-8")

    def avisos() -> str:
        return " ".join(h.mensaje for h in validar.validar(None, "clientes_mes")["hallazgos"])

    perfilar(sas, corte="2026-10", clave=["SEGMENTO"])
    assert "SE REPITE" not in avisos()
    perfilar(sas, corte="2026-10", clave=())
    assert "en el perfil de 2026-10 la clave SE REPITE" in avisos()


def test_perfil_pide_la_columna_de_corte_si_no_la_sabe(sas, carpeta):
    escanear(sas)
    with pytest.raises(ErrorConfiguracion) as e:
        perfilar(sas, columna_corte="")
    assert "FECHA_CORTE es fecha_sas" in e.value.que_hacer
    # Una tabla chica y sin fechas se mide entera.
    d = perfilar(sas, "productos", columna_corte="", clave=["COD_PRODUCTO"])
    assert d["corte"] == "completa" and d["filas"] == "menos de 11"


def test_perfil_con_el_tipo_equivocado_lo_explica(sas, carpeta):
    escanear(sas)
    with pytest.raises(ErrorDatos, match="no tiene cortes"):
        perfilar(sas, tipo_corte="yyyymm_num")


def test_perfil_de_una_familia_lee_la_tabla_del_mes(sas, carpeta):
    for mes, n in (("202609", 50), ("202610", 60), ("202611", 5)):
        sas.agregar(
            f"DWH.SALDOS_{mes}", [("ID", "char", 12, "", "")], [(str(i),) for i in range(n)]
        )
    escanear(sas)
    d = perfilar(sas, "saldos_aaaamm", columna_corte="", clave=["ID"])
    assert d["corte"] == "2026-10" and d["filas"] == "60"
    with pytest.raises(ErrorDatos, match="2026-01"):
        perfilar(sas, "saldos_aaaamm", corte="2026-01", columna_corte="", clave=["ID"])


def test_perfil_en_sesion_simulada(sas, carpeta):
    sas.metodo = "simulado"
    escanear(sas)
    medidas = {m["columna"]: m for m in perfilar(sas, corte="2026-09")["columnas"]}
    assert medidas["SALDO"]["p50"]


# --- corte ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tipo, esperado",
    [
        ("fecha_sas", "F between '01NOV2026'd and '30NOV2026'd"),
        ("fecha_hora_sas", "F >= '01NOV2026:00:00:00'dt and F < '01DEC2026:00:00:00'dt"),
        ("yyyymm_num", "F = 202611"),
        ("yyyymm_char", "F = '202611'"),
        ("yyyymmdd_num", "F between 20261101 and 20261130"),
        ("sin_corte", "1=1"),
    ],
)
def test_filtro_segun_el_tipo_de_corte(tipo, esperado):
    assert corte.condicion("F", tipo, corte.interpretar("2026-11")) == esperado


def test_cortes_por_granularidad():
    casos = {
        ("mes", "202611"): ("2026-11", "2026-10"),
        ("trimestre", "2026-T4"): ("2026-T4", "2026-T3"),
        ("trimestre", "2026-02"): ("2026-T1", "2025-T4"),
        ("anio", "2026"): ("2026", "2025"),
        ("semana", "2026-12-03"): ("2026-11-30", "2026-11-23"),
        ("dia", "20261201"): ("2026-12-01", "2026-11-30"),
    }
    for (granularidad, texto), (etiqueta, anterior) in casos.items():
        rango = corte.interpretar(texto, granularidad)
        assert (rango.etiqueta, rango.mover(-1).etiqueta) == (etiqueta, anterior)
