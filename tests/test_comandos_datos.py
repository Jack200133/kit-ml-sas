"""Los comandos de SAS y de datos, tal como los escribe una persona."""

from __future__ import annotations

import json
import shutil
from datetime import date

import pandas as pd
import pytest

from mlsas import cli, demo

CORTE = "2026-05"


@pytest.fixture(scope="module")
def _original(tmp_path_factory):
    with pytest.MonkeyPatch.context() as m:
        m.setenv("SAS_METODO", "simulado")
        destino = tmp_path_factory.mktemp("Mis proyectos") / "cancelación"
        demo.crear("cancelacion", destino, date(2026, 6, 10), anotar=lambda _: None)
    return destino


@pytest.fixture
def raiz(_original, tmp_path, monkeypatch):
    monkeypatch.setenv("SAS_METODO", "simulado")
    for variable in ("SAS_SIMULADO", "SAS_LIB_TRABAJO", "MLSAS_TRABAJO", "MLSAS_CATALOGO"):
        monkeypatch.delenv(variable, raising=False)
    destino = tmp_path / "cancelación"
    shutil.copytree(_original, destino)
    monkeypatch.chdir(destino)
    return destino


@pytest.fixture
def mlsas(capsys):
    """Ejecuta un comando y devuelve (código, stdout, stderr)."""

    def correr(*argumentos: str) -> tuple[int, str, str]:
        capsys.readouterr()
        codigo = cli.principal(list(argumentos))
        return codigo, *capsys.readouterr()

    return correr


def como_json(resultado: tuple[int, str, str]):
    return json.loads(resultado[1])


# --- sas ------------------------------------------------------------------------------------


def test_mirar_que_hay_en_sas(raiz, mlsas):
    codigo, texto, _ = mlsas("sas", "probar")
    assert codigo == 0 and "no es SAS" in texto and "DWH (lectura): 2 tablas" in texto
    usos = {x["nombre"]: x["uso"] for x in como_json(mlsas("sas", "librerias", "--json"))}
    esperado = {"DWH": "lectura", "VENTAS": "lectura", "TRABAJO": "trabajo", "WORK": "escritura"}
    assert usos == esperado
    codigo, texto, _ = mlsas("sas", "tablas", "dwh", "--contiene", "uso")
    assert codigo == 0 and "USO_MES" in texto and "CLIENTES_MES" not in texto
    columnas = como_json(mlsas("sas", "columnas", "DWH.CLIENTES_MES", "--json"))
    assert {"nombre", "tipo", "largo", "formato", "etiqueta"} == set(columnas[0])
    assert mlsas("sas", "columnas", "CLIENTES_MES")[0] == 2


def test_probar_avisa_si_falta_una_libreria(raiz, mlsas):
    ruta = raiz / "proyecto.yaml"
    ruta.write_text(
        ruta.read_text(encoding="utf-8").replace("[DWH, VENTAS]", "[DWH, FALTANTE]"),
        encoding="utf-8",
    )
    codigo, texto, _ = mlsas("sas", "probar")
    assert codigo == 2 and "No están en la sesión: FALTANTE." in texto


def test_revisar_programas_sin_conectarse(raiz, mlsas, monkeypatch):
    monkeypatch.setenv("SAS_SIMULADO", str(raiz / "no" / "existe.sqlite"))
    codigo, texto, _ = mlsas("sas", "revisar", "sas")
    assert codigo == 0 and texto.count("[OK]") == 4
    malo = raiz / "malo.sas"
    malo.write_text(
        "proc sql;\n create table DWH.X as select PLAN from DWH.CLIENTES_MES\n"
        " where FECHA_CORTE <= today();\nquit;\n",
        encoding="utf-8",
    )
    codigo, texto, _ = mlsas("sas", "revisar", "malo.sas", "--json")
    r = json.loads(texto)
    assert codigo == 2 and not r["valido"]
    mensajes = " ".join(h["mensaje"] for h in r["archivos"]["malo.sas"])
    assert "DWH" in mensajes and "fecha_sistema" in mensajes
    assert mlsas("sas", "revisar", "no_existe.sas")[0] == 2
    # Dentro del proyecto falta además el encabezado, y se dice junto con lo demás.
    dentro = raiz / "sas" / "historia" / "09_malo.sas"
    dentro.write_text(malo.read_text(encoding="utf-8"), encoding="utf-8")
    texto = mlsas("sas", "revisar", str(dentro))[1]
    assert "no tiene encabezado" in texto and "fecha_sistema" in texto
    dentro.write_text(
        "/* mlsas\ndescripción: con acento\ncrea: X\n*/\ndata &LIB..X; run;\n", encoding="utf-8"
    )
    assert "encabezado" not in mlsas("sas", "revisar", str(dentro))[1]
    assert not (raiz / "no").exists()


# --- egp ------------------------------------------------------------------------------------


def test_egp_guarda_los_programas_como_referencia(raiz, mlsas, proyecto_egp):
    codigo, texto, _ = mlsas("egp", str(proyecto_egp), "--solo-ver")
    assert codigo == 0 and "importa" not in texto and "Consulta visual" in texto
    assert not (raiz / "sas" / "referencia").exists()
    codigo, texto, avance = mlsas("egp", str(proyecto_egp))
    carpeta = raiz / "sas" / "referencia" / "flujo_de_ventas"
    assert codigo == 0 and "INDICE.md" in avance
    assert (carpeta / "INDICE.md").is_file() and len(list(carpeta.glob("*.sas"))) == 2
    guardado = "".join(x.read_text(encoding="utf-8") for x in carpeta.iterdir())
    assert "alguien" not in guardado + texto and "Nombre De Persona" not in guardado + texto
    # Lo que se guarda como referencia no se cuela entre los pasos de la extracción.
    assert mlsas("extraer", "--corte", CORTE, "--solo-revisar")[0] == 0
    assert mlsas("egp", "no_existe.egp")[0] == 2


@pytest.fixture
def proyecto_egp(tmp_path):
    import zipfile

    def tarea(identificador: str, nombre: str, tipo: str) -> str:
        return (
            f'<Element Type="SAS.EG.ProjectElements.{tipo}"><Element><Label>{nombre}</Label>'
            f"<ID>{identificador}</ID><ModifiedBy>Nombre De Persona</ModifiedBy></Element>"
            "<SubmitableElement><HASERROR>False</HASERROR></SubmitableElement></Element>"
        )

    xml = (
        '<?xml version="1.0" encoding="utf-16"?><ProjectCollection><Elements>'
        + tarea("CodeTask-A", "Ventas", "CodeTask")
        + tarea("Query-B", "Consulta visual", "Query")
        + "</Elements></ProjectCollection>"
    )
    ruta = tmp_path / "Flujo de ventas.egp"
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("project.xml", b"\xff\xfe" + xml.encode("utf-16-le"))
        z.writestr("CodeTask-A/code.sas", "libname V 'C:\\Users\\alguien\\datos';")
    return ruta


# --- extraer y datos ------------------------------------------------------------------------


def test_extraer_y_revisar_los_datos(raiz, mlsas):
    assert mlsas("datos", "validar")[0] == 4  # todavía no hay nada extraído
    codigo, texto, _ = mlsas("datos", "cortes")
    assert codigo == 0 and "mlsas extraer" in texto

    codigo, texto, _ = mlsas("extraer", "--corte", CORTE, "--solo-revisar")
    assert codigo == 0 and "%let HASTA = '31MAY2026'd;" in texto and "4 programas" in texto
    assert not (raiz / "datos").exists()

    codigo, texto, avance = mlsas("extraer", "--corte", CORTE)
    assert codigo == 0 and "Listo:" in texto and "04_base.sas" in avance
    manifiesto = como_json(mlsas("extraer", "--corte", CORTE, "--desde", "4", "--json"))
    assert [bool(x.get("reutilizado")) for x in manifiesto["pasos"]] == [True, True, True, False]
    assert (raiz / ".mlsas" / "candado").read_text("utf-8") == ""

    [corte] = como_json(mlsas("datos", "cortes", "--json"))
    assert corte["corte"] == CORTE and corte["filas"] == manifiesto["filas"]
    r = como_json(mlsas("datos", "validar", "--json"))
    assert r["valida"] and r["hallazgos"] == []

    base = pd.read_parquet(raiz / "datos/crudo/historia" / CORTE / "base.parquet")
    codigo, texto, _ = mlsas("datos", "perfil", "--periodos", "4")
    assert codigo == 0 and "total cancela" in texto and "2026-02" in texto
    assert "2026-01 " not in texto
    assert not any(x in texto for x in base["ID_CLIENTE"].unique())
    r = como_json(mlsas("datos", "perfil", "--json", "--periodos", "4"))
    marzo = r["periodos"][1]
    propios = base[base["MES"] == "2026-03-01"]
    febrero = set(base.loc[base["MES"] == "2026-02-01", "ID_CLIENTE"])
    assert marzo["total"] == propios["CANCELA"].sum()
    assert marzo["nuevos"] == len(set(propios["ID_CLIENTE"]) - febrero)
    assert marzo["ya_no_estan"] == len(febrero - set(propios["ID_CLIENTE"]))
    assert r["periodos"][-1]["total"] is None  # todavía no se sabe quién canceló


def test_el_perfil_oculta_los_grupos_pequenos(raiz, mlsas):
    carpeta = raiz / "datos/crudo/historia/2026-05"
    carpeta.mkdir(parents=True)
    n = 40
    pd.DataFrame(
        {
            "MES": [pd.Timestamp("2026-04-01")] * n + [pd.Timestamp("2026-05-01")] * 5,
            "ID_CLIENTE": [f"C{i}" for i in range(n)] + [f"C{i}" for i in range(5)],
            "PLAN": ["BASICO"] * (n + 2) + ["SECRETO"] * 3,
            "CANCELA": [1.0] * 3 + [0.0] * (n + 2),
        }
    ).to_parquet(carpeta / "base.parquet")
    codigo, texto, _ = mlsas("datos", "perfil")
    assert codigo == 0 and "SECRETO" not in texto
    abril, mayo = como_json(mlsas("datos", "perfil", "--json"))["periodos"]
    assert abril["total"] is None and mayo["total"] is None


def _otra_base(raiz, **columnas) -> None:
    """Dos meses de 40 clientes, con las columnas que se pidan."""
    carpeta = raiz / "datos/crudo/historia/2026-05"
    carpeta.mkdir(parents=True)
    pd.DataFrame(
        {
            "MES": [pd.Timestamp("2026-04-01")] * 40 + [pd.Timestamp("2026-05-01")] * 40,
            "ID_CLIENTE": [f"C{i}" for i in range(40)] * 2,
            "CANCELA": [1.0] * 12 + [0.0] * 28 + [None] * 40,
            **columnas,
        }
    ).to_parquet(carpeta / "base.parquet")


def test_el_perfil_de_una_columna_dice_desde_cuando_cambio(raiz, mlsas):
    descuento = [0.1, 0.2] * 20 + [10.0, 20.0] * 20
    _otra_base(raiz, DESCUENTO=descuento, PLAN=["BASICO"] * 77 + ["SECRETO"] * 3)
    codigo, texto, _ = mlsas("datos", "perfil", "--columna", "Descuento")
    assert codigo == 0 and "período" in texto and "98% central" in texto
    abril, mayo = como_json(mlsas("datos", "perfil", "--columna", "descuento", "--json"))[
        "periodos"
    ]
    assert (abril["periodo"], abril["media"], abril["p99"]) == ("2026-04", 0.15, 0.2)
    assert (mayo["periodo"], mayo["media"], mayo["ceros"]) == ("2026-05", 15, 0)
    _, texto, _ = mlsas("datos", "perfil", "--columna", "plan")
    assert "BASICO (37)" in texto and "SECRETO" not in texto  # tres clientes no son un grupo


def test_el_perfil_de_una_columna_cuida_lo_mismo(raiz, mlsas):
    pocos = [None] * 78 + [7.5, 8.5]
    _otra_base(raiz, SALDO=pocos)
    codigo, texto, _ = mlsas("datos", "perfil", "--columna", "saldo")
    assert codigo == 0 and "muy pocos casos" in texto and "8.5" not in texto and "7.5" not in texto
    codigo, _, error = mlsas("datos", "perfil", "--columna", "id_cliente")
    assert codigo == 2 and "no se resume" in error
    codigo, _, error = mlsas("datos", "perfil", "--columna", "otra")
    assert codigo == 2 and "Tiene: mes, id_cliente, cancela, saldo" in error


def test_avisa_si_los_datos_son_de_antes_del_ultimo_cambio_en_sas(raiz, mlsas):
    """Una extracción que falla conserva la base anterior, y validar la daba por buena."""
    assert mlsas("extraer", "--corte", CORTE)[0] == 0
    programa = raiz / "sas/historia/04_base.sas"
    original = programa.read_bytes()
    # git cambia los fines de línea entre Windows y Linux: eso no es un cambio.
    programa.write_bytes(original.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert "último cambio" not in mlsas("datos", "validar")[1]
    programa.write_bytes(original.replace(b"proc sql", b"proc sqll", 1))
    assert mlsas("extraer", "--corte", CORTE)[0] != 0
    codigo, texto, _ = mlsas("datos", "validar")
    assert codigo == 0 and "antes del último cambio en 04_base.sas" in texto
    programa.write_bytes(original)
    (programa.parent / "03_nuevo.sas").write_bytes(b"/* crea: NUEVA */")
    texto = mlsas("datos", "validar")[1]
    assert "último cambio" not in texto  # dos programas con el 03: lo explica extraer


def test_validar_sale_con_2_si_hay_que_corregir(raiz, mlsas):
    assert mlsas("extraer", "--corte", CORTE)[0] == 0
    archivo = raiz / "datos/crudo/historia" / CORTE / "base.parquet"
    base = pd.read_parquet(archivo)
    pd.concat([base, base.head(20)]).to_parquet(archivo)
    codigo, texto, _ = mlsas("datos", "validar")
    assert codigo == 2 and "[ERROR]" in texto and "corrige los errores" in texto


def test_errores_de_uso(raiz, mlsas):
    codigo, _, error = mlsas("extraer", "--conjunto", "otro", "--corte", CORTE)
    assert codigo == 2 and "hay: historia" in error
    codigo, _, error = mlsas("extraer", "--corte", CORTE, "--desde", "9")
    assert codigo == 2 and "01, 02, 03, 04" in error
    codigo, texto, _ = mlsas("extraer", "--corte", "2026-07", "--json")
    assert codigo == 4 and json.loads(texto)["codigo"] == 4
    assert mlsas("datos", "perfil", "--conjunto", "otro")[0] == 2


def test_no_extrae_mientras_hay_otra_corrida(raiz, mlsas):
    from mlsas import candado

    with candado.tomar(raiz / ".mlsas" / "candado", "mlsas correr 2026-05"):
        codigo, _, error = mlsas("extraer", "--corte", CORTE)
    assert codigo == 4 and "mlsas correr 2026-05" in error


# --- demo -----------------------------------------------------------------------------------


def test_comando_demo(tmp_path, mlsas, monkeypatch):
    monkeypatch.setenv("SAS_METODO", "simulado")
    monkeypatch.chdir(tmp_path)
    codigo, texto, _ = mlsas("demo", "demanda", "--hasta", "2026-06-10")
    assert codigo == 0 and "mlsas extraer --corte 2026-06-01" in texto
    assert (tmp_path / "demo-demanda" / "proyecto.yaml").is_file()
    assert mlsas("demo", "demanda")[0] == 2  # ya existe
    codigo, texto, _ = mlsas("demo", "demanda", "--solo-datos", "--hasta", "2026-06-20")
    assert codigo == 0 and "mlsas correr --corte 2026-06-08" in texto
    assert mlsas("demo", "demanda", "otra", "--hasta", "ayer")[0] == 2
    assert mlsas("demo", "ventas")[0] == 2
