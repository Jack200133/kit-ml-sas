"""El servidor MCP: qué deja ver, qué niega y qué hace cuando SAS falla."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pandas as pd
import pytest

from mlsas import cli, servidor_mcp
from mlsas.errores import (
    DependenciaFaltante,
    ErrorConexion,
    ErrorConfiguracion,
    ErrorSAS,
    SASNoDisponible,
)
from mlsas.sas import resumen, simulador
from mlsas.sas.simulador import SesionSimulada
from mlsas.servidor_mcp import AVISO, Herramientas, limpio

CON_MCP = pytest.mark.skipif(
    importlib.util.find_spec("mcp") is None, reason="falta el paquete opcional mcp"
)
YAML = "caso: {nombre: prueba}\nsas: {libreria_trabajo: TRABAJO, librerias_lectura: [VENTAS]}\n"
ORDEN = "Saldo\u200b\u202e al\ncierre"


@pytest.fixture
def proyecto(tmp_path, monkeypatch):
    """Un proyecto con la base simulada; el entorno queda como estaba."""
    antes = dict(os.environ)
    for nombre in [k for k in os.environ if k.startswith(("SAS_", "MLSAS_"))]:
        monkeypatch.delenv(nombre)
    raiz = tmp_path / "mi proyecto"
    (raiz / "catalogo" / "tablas").mkdir(parents=True)
    (raiz / "proyecto.yaml").write_text(YAML, encoding="utf-8")
    (raiz / ".env").write_text("SAS_METODO=simulado\n", encoding="utf-8")
    df = pd.DataFrame(
        {
            "ZONA": ["N"] * 60 + ["S"] * 40,
            "SALDO": range(100),
            "CORREO": ["a@ejemplo.com"] * 100,
            "RARA": ["x"] * 100,
        }
    )
    with SesionSimulada(raiz / ".mlsas" / "simulado.sqlite", ["VENTAS", "OCULTA"]) as s:
        s.subir(df, "VENTAS", "FACTURAS", "Facturas", {"SALDO": ORDEN})
        s.subir(df, "OCULTA", "SECRETOS")
    monkeypatch.chdir(raiz)
    yield raiz
    os.environ.clear()
    os.environ.update(antes)


class Trabajador:
    """El proceso hijo, sin proceso: anota lo que le piden y falla cuando se le dice."""

    falla: dict[str, Exception] = {}
    todos: list[Trabajador] = []

    def __init__(self):
        self.motivo = ""
        self.pedidos = []
        self.entorno = dict(os.environ)
        self.cerrado = threading.Event()
        Trabajador.todos.append(self)

    def pedir(self, op, limite, **args):
        self.pedidos.append((op, limite))
        if op in self.falla:
            raise self.falla[op]
        if op == "abrir":
            self.sesion = SesionSimulada(simulador_de(args["proyecto"]), ["VENTAS", "TRABAJO"])
            return {"metodo": self.entorno.get("SAS_METODO", "iom")}
        if op == "resumir":
            return resumen.resumir(self.sesion, **args)
        return getattr(self.sesion, op)(**args)

    def matar(self, motivo):
        self.motivo = self.motivo or motivo

    def cerrar(self):
        self.matar("ya se cerró")
        self.cerrado.set()


def simulador_de(proyecto) -> Path:
    return Path(proyecto) / ".mlsas" / "simulado.sqlite"


@pytest.fixture
def hijos(monkeypatch):
    monkeypatch.setattr(servidor_mcp, "Trabajador", Trabajador)
    monkeypatch.setattr(Trabajador, "falla", {})
    monkeypatch.setattr(Trabajador, "todos", [])
    # La base de SQLite sólo se usa en el hilo que la abrió, y aquí no hay un proceso aparte.
    conectar = simulador.sqlite3.connect
    monkeypatch.setattr(
        simulador.sqlite3,
        "connect",
        lambda *a, **k: conectar(*a, **{**k, "check_same_thread": False}),
    )
    return Trabajador.todos


def usar(*llamadas):
    """Corre varias llamadas seguidas en el mismo servidor; un error cuenta como respuesta."""

    async def todas():
        h = Herramientas()
        salidas = []
        for nombre, *args in llamadas:
            if callable(nombre):
                nombre()
                continue
            try:
                salidas.append(await getattr(h, nombre)(*args))
            except Exception as error:
                salidas.append(error)
        return salidas

    return asyncio.run(todas())


# --- qué se ve ------------------------------------------------------------------------------


def test_sin_libreria_no_hace_falta_sas(proyecto, hijos):
    (texto,) = usar(("sas_tablas",))
    assert "VENTAS | lectura" in texto and "TRABAJO" in texto and "OCULTA" not in texto
    assert hijos == []


def test_tablas_y_columnas(proyecto, hijos):
    tablas, columnas, una = usar(
        ("sas_tablas", "ventas"),
        ("sas_columnas", "VENTAS", "ventas.facturas"),
        ("sas_columnas", "VENTAS", "FACTURAS", "cierre"),
    )
    assert "VENTAS: 1 tabla\nFACTURAS | 100 filas | Facturas" in tablas
    assert "no es SAS" in tablas
    assert "SALDO | num 8 |  | Saldo al cierre" in columnas
    assert "CORREO | char 13 |  |  | PROHIBIDA, parece personal" in columnas
    assert "1 de 4" in una and "ZONA" not in una
    assert len(hijos) == 1  # una sola sesión para todo


def test_resumen(proyecto, hijos):
    (texto,) = usar(("sas_resumen", "VENTAS", "FACTURAS", "SALDO", "ZONA"))
    assert "VENTAS.FACTURAS.SALDO (número)" in texto
    assert "N | filas: 60 | vacías: 0% | valores distintos: 60 | media: 30" in texto


@pytest.mark.parametrize("libreria", ["OCULTA", "WORK", "SASHELP"])
def test_otra_libreria_no_llega_a_sas(proyecto, hijos, libreria):
    for error in usar(
        ("sas_tablas", libreria),
        ("sas_columnas", libreria, "SECRETOS"),
        ("sas_resumen", libreria, "SECRETOS", "SALDO"),
    ):
        assert isinstance(error, ErrorConfiguracion) and "VENTAS" in str(error)
    assert hijos == []


def test_work_no_se_ve_aunque_este_en_la_lista(proyecto, hijos):
    yaml = "caso: {nombre: prueba}\nsas: {librerias_lectura: [work, VENTAS]}\n"
    (proyecto / "proyecto.yaml").write_text(yaml, encoding="utf-8")
    (texto,) = usar(("sas_tablas",))
    assert "VENTAS" in texto and "WORK" not in texto


def test_tablas_chicas_y_listas_largas(proyecto, hijos, monkeypatch):
    monkeypatch.setattr(servidor_mcp, "MAXIMO", 2)
    with SesionSimulada(simulador_de(proyecto), ["VENTAS"]) as s:
        s.subir(pd.DataFrame({"X": [1.0] * 7}), "VENTAS", "CHICA")
    tablas, columnas = usar(("sas_tablas", "VENTAS"), ("sas_columnas", "VENTAS", "FACTURAS"))
    assert "CHICA | menos de 11 filas" in tablas
    assert "4 columnas" in columnas and "2 más: usa 'buscar'" in columnas and "RARA" not in columnas


def test_sin_lista_no_se_ve_nada_y_se_nota_al_corregir(proyecto, hijos):
    archivo = proyecto / "proyecto.yaml"
    archivo.write_text("caso: {nombre: prueba}\n", encoding="utf-8")
    antes, despues = usar(
        ("sas_tablas", "VENTAS"),
        (lambda: archivo.write_text(YAML, encoding="utf-8"),),
        ("sas_tablas", "VENTAS"),
    )
    assert "librerias_lectura" in str(antes) and "FACTURAS" in despues


@pytest.mark.parametrize("malo", ["x; drop", "FACTURAS(obs=1)", "../otro", ""])
def test_nombres_invalidos_no_llegan_a_sas(proyecto, hijos, malo):
    for error in usar(("sas_columnas", "VENTAS", malo), ("sas_columnas", malo, "FACTURAS")):
        assert isinstance(error, ErrorSAS)
    assert hijos == []


# --- columnas sensibles ---------------------------------------------------------------------


def _ficha(proyecto, nombre, sensibilidad):
    archivo = nombre.lower().replace("{", "").replace("}", "")
    (proyecto / "catalogo" / "tablas" / f"{archivo}.md").write_text(
        f"---\ntabla: {nombre}\nstatus: stable\nsensibilidad: {sensibilidad}\n---\n",
        encoding="utf-8",
    )


def _pedidos(hijos):
    return [op for hijo in hijos for op, _ in hijo.pedidos]


def test_no_resume_lo_que_parece_personal(proyecto, hijos):
    for error in usar(
        ("sas_resumen", "VENTAS", "FACTURAS", "correo"),
        ("sas_resumen", "VENTAS", "FACTURAS", "SALDO", " Correo "),
    ):
        assert "PROHIBIDA" in str(error)
    assert "resumir" not in _pedidos(hijos)


def test_manda_la_ficha(proyecto, hijos):
    _ficha(proyecto, "VENTAS.FACTURAS", "{prohibidas: [RARA], permitidas: [CORREO]}")
    rara, correo = usar(
        ("sas_resumen", "VENTAS", "FACTURAS", "RARA"),
        ("sas_resumen", "VENTAS", "FACTURAS", "CORREO"),
    )
    assert "PROHIBIDA, lo dice la ficha" in str(rara)
    assert isinstance(correo, str)


def test_la_ficha_de_la_familia_vale_para_cada_mes(proyecto, hijos):
    with SesionSimulada(simulador_de(proyecto), ["VENTAS"]) as s:
        s.subir(pd.DataFrame({"RARA": ["x"] * 50}), "VENTAS", "SALDOS_202611")
    _ficha(proyecto, "VENTAS.SALDOS_{AAAAMM}", "{prohibidas: [RARA]}")
    (error,) = usar(("sas_resumen", "VENTAS", "SALDOS_202611", "RARA"))
    assert "PROHIBIDA" in str(error)


def test_una_ficha_ilegible_tambien_cuenta_para_las_copias(proyecto, hijos):
    with SesionSimulada(simulador_de(proyecto), ["TRABAJO"]) as s:
        s.subir(pd.DataFrame({"RARA": ["x"] * 50}), "TRABAJO", "BASE")
    ficha = proyecto / "catalogo" / "tablas" / "ventas.facturas.md"
    ficha.write_text("---\ntabla: [VENTAS\n---\n", encoding="utf-8")
    (error,) = usar(("sas_resumen", "TRABAJO", "BASE", "RARA"))
    assert "ventas.facturas.md" in str(error)


def test_la_marca_sigue_a_la_copia_en_la_libreria_del_proyecto(proyecto, hijos):
    """La extracción copia columnas a TRABAJO, donde nadie escribe una ficha."""
    df = pd.DataFrame({"RARA": ["x"] * 50, "RIESGO": ["alto"] * 50, "ZONA": ["N"] * 50})
    with SesionSimulada(simulador_de(proyecto), ["VENTAS", "TRABAJO"]) as s:
        s.subir(df, "TRABAJO", "BASE")
        s.subir(df, "VENTAS", "OTRA")
    _ficha(proyecto, "VENTAS.FACTURAS", "{prohibidas: [RARA], cuidado: [RIESGO]}")
    columnas, rara, riesgo, zona, otra = usar(
        ("sas_columnas", "TRABAJO", "BASE"),
        ("sas_resumen", "TRABAJO", "BASE", "RARA"),
        ("sas_resumen", "TRABAJO", "BASE", "ZONA", "RIESGO"),
        ("sas_resumen", "TRABAJO", "BASE", "ZONA"),
        ("sas_resumen", "VENTAS", "OTRA", "RARA"),
    )
    assert "RARA | char 1 |  |  | PROHIBIDA, lo dice la ficha" in columnas
    assert "PROHIBIDA" in str(rara) and "SENSIBLE" in str(riesgo)
    assert "N: 50" in zona and "x: 50" in otra  # en otra librería manda su propia ficha
    _ficha(proyecto, "TRABAJO.BASE", "{permitidas: [RARA]}")
    (permitida,) = usar(("sas_resumen", "TRABAJO", "BASE", "RARA"))
    assert "x: 50" in permitida


def test_datos_sensibles_de_proyecto_yaml(proyecto, hijos):
    (proyecto / "proyecto.yaml").write_text(YAML + "datos: {sensibles: [rara]}\n", encoding="utf-8")
    columnas, error = usar(
        ("sas_columnas", "VENTAS", "FACTURAS"), ("sas_resumen", "VENTAS", "FACTURAS", "RARA")
    )
    assert "SENSIBLE, está en datos.sensibles" in columnas
    assert "no se resume" in str(error)


def test_sin_poder_leer_las_marcas_no_se_resume(proyecto, hijos):
    ficha = proyecto / "catalogo" / "tablas" / "ventas.facturas.md"
    ficha.write_text("---\ntabla: [VENTAS\n---\n", encoding="utf-8")
    yaml = YAML + "catalogo: {carpetas: [../no-existe]}\n"
    rota, perdida = usar(
        ("sas_resumen", "VENTAS", "FACTURAS", "SALDO"),
        (lambda: (proyecto / "proyecto.yaml").write_text(yaml, encoding="utf-8"),),
        ("sas_resumen", "VENTAS", "FACTURAS", "SALDO"),
    )
    assert "ventas.facturas.md" in str(rota)
    assert "no-existe" in str(perdida)


# --- la sesión de SAS -----------------------------------------------------------------------


def test_una_clave_rechazada_no_se_repite(proyecto, hijos, monkeypatch):
    """Un agente insiste solo, y tres intentos bloquean la cuenta."""
    monkeypatch.setattr(Trabajador, "falla", {"abrir": ErrorConexion("Clave mala.", "Corrígela.")})
    pedir = ("sas_tablas", "VENTAS")
    corregir = "SAS_METODO=simulado\nSAS_CLAVE=otra\n"
    salidas = usar(
        pedir, pedir, pedir,
        (lambda: (proyecto / ".env").write_text(corregir, encoding="utf-8"),),
        pedir,
    )  # fmt: skip
    assert all(isinstance(s, ErrorConexion) for s in salidas)
    assert "No se volvió a intentar" in str(salidas[1])
    assert len(hijos) == 2  # el primero, y otro cuando cambió la clave
    assert hijos[1].entorno["SAS_CLAVE"] == "otra"


def test_corregir_authinfo_vuelve_a_intentar(proyecto, hijos, monkeypatch):
    archivo = proyecto / "authinfo"
    monkeypatch.setattr(servidor_mcp, "archivo_authinfo", lambda: archivo)
    monkeypatch.setattr(Trabajador, "falla", {"abrir": ErrorConexion("Clave mala.", "Corrígela.")})
    usar(
        ("sas_tablas", "VENTAS"),
        (lambda: archivo.write_text("default user x password y\n", encoding="utf-8"),),
        ("sas_tablas", "VENTAS"),
        ("sas_tablas", "VENTAS"),
    )
    assert len(hijos) == 2


def test_si_se_pasa_del_tiempo_no_propone_repetir(proyecto, hijos, monkeypatch):
    """El consejo general, subir SAS_LIMITE_PASO, aquí no cambia nada."""

    def pedir(self, op, limite, **args):
        if op == "resumir":
            self.motivo = f"no contestó en {limite:g} segundos"
            raise SASNoDisponible("SAS no contestó.", "Sube SAS_LIMITE_PASO.")
        return original(self, op, limite, **args)

    original = Trabajador.pedir
    monkeypatch.setattr(Trabajador, "pedir", pedir)
    (error,) = usar(("sas_resumen", "VENTAS", "FACTURAS", "SALDO"))
    assert "240 segundos" in str(error) and "catalogo perfil" in str(error)
    assert "SAS_LIMITE_PASO" not in str(error)


def test_si_sas_no_responde_si_se_reintenta(proyecto, hijos, monkeypatch):
    monkeypatch.setattr(Trabajador, "falla", {"tablas": SASNoDisponible("Se cayó.")})
    mal, bien = usar(
        ("sas_tablas", "VENTAS"),
        (lambda: monkeypatch.setattr(Trabajador, "falla", {}),),
        ("sas_tablas", "VENTAS"),
    )
    assert isinstance(mal, SASNoDisponible) and "FACTURAS" in bien
    assert len(hijos) == 2 and hijos[0].motivo


def test_cambiar_el_metodo_abre_otra_sesion(proyecto, hijos):
    """Con la sesión de práctica abierta, los datos inventados pasarían por los de SAS."""
    antes, despues = usar(
        ("sas_tablas", "VENTAS"),
        (lambda: (proyecto / ".env").write_text("SAS_METODO=iom\n", encoding="utf-8"),),
        ("sas_tablas", "VENTAS"),
    )
    assert "no es SAS" in antes and "no es SAS" not in despues
    assert hijos[0].cerrado.wait(5)


def test_limites_menores_que_los_del_agente(proyecto, hijos, monkeypatch):
    monkeypatch.setenv("SAS_LIMITE_ABRIR", "9000")
    usar(("sas_resumen", "VENTAS", "FACTURAS", "SALDO"))
    assert sum(limite for _, limite in hijos[0].pedidos) + servidor_mcp.COLA < 600


def test_una_consulta_a_la_vez_y_cierre_por_inactividad(proyecto, hijos, monkeypatch):
    monkeypatch.setattr(servidor_mcp, "INACTIVA", 0.05)
    monkeypatch.setattr(servidor_mcp, "COLA", 0.05)

    async def prueba():
        h = Herramientas()
        async with h.sesion.turno(h.leer()):
            with pytest.raises(SASNoDisponible, match="otra consulta"):
                await h.sas_tablas("VENTAS")
        await asyncio.sleep(0.2)

    asyncio.run(prueba())
    assert len(hijos) == 1 and hijos[0].cerrado.wait(5)


def test_el_catalogo_no_necesita_sas(proyecto, hijos, monkeypatch):
    _ficha(proyecto, "VENTAS.FACTURAS", "{prohibidas: [CORREO]}")
    buscar, ver = usar(("catalogo_buscar", "facturas"), ("catalogo_ver", "FACTURAS"))
    assert "VENTAS.FACTURAS" in buscar and "CORREO" in ver
    assert hijos == []


def test_limpio():
    assert limpio(ORDEN) == "Saldo al cierre"
    assert limpio("\x1b[2Jhola\x07") == "[2Jhola"
    assert len(limpio("a" * 500)) == 200


# --- con el paquete mcp ---------------------------------------------------------------------


def test_falta_el_paquete(proyecto, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "mcp.server", None)
    with pytest.raises(DependenciaFaltante, match="pip install"):
        servidor_mcp.crear(Herramientas())
    assert cli.principal(["mcp"]) == 2
    assert capsys.readouterr().out == ""


@CON_MCP
def test_probar(proyecto, capsys):
    assert cli.principal(["mcp", "--probar", "--json"]) == 0
    datos = json.loads(capsys.readouterr().out)
    assert datos["herramientas"] == [
        "sas_tablas", "sas_columnas", "sas_resumen", "catalogo_buscar", "catalogo_ver",
    ]  # fmt: skip
    assert (datos["metodo"], datos["librerias"]) == ("simulado", {"VENTAS": 1, "TRABAJO": 0})


@CON_MCP
def test_cancelar_corta_la_consulta(proyecto, hijos, monkeypatch):
    """Si el agente se cansa de esperar, SAS no debe seguir leyendo una tabla enorme."""
    empezo, soltar = threading.Event(), threading.Event()
    original = Trabajador.pedir

    def pedir(self, op, limite, **args):
        if op == "resumir":
            empezo.set()
            soltar.wait(10)
        return original(self, op, limite, **args)

    async def prueba():
        from mcp import Client

        args = {"libreria": "VENTAS", "tabla": "FACTURAS", "columna": "ZONA"}
        async with Client(servidor_mcp.crear(Herramientas())) as cliente:
            tarea = asyncio.create_task(cliente.call_tool("sas_resumen", args))
            await asyncio.to_thread(empezo.wait, 5)
            tarea.cancel()
            for _ in range(100):
                if hijos[0].motivo:
                    break
                await asyncio.sleep(0.02)
            soltar.set()
            return await cliente.call_tool("sas_tablas", {"libreria": "VENTAS"})

    monkeypatch.setattr(Trabajador, "pedir", pedir)
    r = asyncio.run(prueba())
    assert "canceló" in hijos[0].motivo
    assert "FACTURAS" in r.content[0].text and len(hijos) == 2  # la siguiente abre otra sesión


@CON_MCP
def test_lo_que_sale_al_agente(proyecto, monkeypatch):
    """Sin caracteres ocultos y, si algo inesperado falla, sin citar datos."""

    async def falla(self, texto):
        raise ValueError("could not convert 'Persona Ejemplo'")

    async def ver(self, tabla):
        return "Una factura\u202e\npor línea"

    async def llamar():
        from mcp import Client

        async with Client(servidor_mcp.crear(Herramientas())) as cliente:
            ficha = await cliente.call_tool("catalogo_ver", {"tabla": "x"})
            return ficha, await cliente.call_tool("catalogo_buscar", {"texto": "x"})

    monkeypatch.setattr(Herramientas, "catalogo_buscar", falla)
    monkeypatch.setattr(Herramientas, "catalogo_ver", ver)
    ficha, r = asyncio.run(llamar())
    assert ficha.content[0].text == f"{AVISO}\n\nUna factura \npor línea"
    assert r.is_error
    assert "Error inesperado: ValueError" in r.content[0].text
    assert "Persona" not in r.content[0].text


@CON_MCP
def test_de_verdad_por_stdio(proyecto):
    """El programa que arrancan los agentes, con su proceso hijo, leído renglón por renglón."""
    entorno = {**os.environ, "PYTHONPATH": str(Path(servidor_mcp.__file__).parents[1])}
    (proyecto / "sas").mkdir()
    p = subprocess.Popen(
        [sys.executable, "-m", "mlsas", "mcp"], cwd=proyecto / "sas", env=entorno,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )  # fmt: skip

    def pedir(id_, metodo, **params):
        mensaje = {"jsonrpc": "2.0", "id": id_, "method": metodo, "params": params}
        p.stdin.write((json.dumps(mensaje) + "\n").encode())
        p.stdin.flush()
        return json.loads(p.stdout.readline())["result"]

    try:
        cliente = {"name": "prueba", "version": "0"}
        inicio = pedir(
            1, "initialize", protocolVersion="2025-11-25", capabilities={}, clientInfo=cliente
        )
        assert "SÓLO LECTURA" in inicio["instructions"][:250]
        p.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        for t in pedir(2, "tools/list")["tools"]:
            assert t["description"] and t["annotations"]["readOnlyHint"] is True
        args = {"libreria": "VENTAS", "tabla": "FACTURAS", "columna": "ZONA"}
        bien = pedir(3, "tools/call", name="sas_resumen", arguments=args)
        texto = bien["content"][0]["text"]
        assert texto.startswith(AVISO) and "N: 60" in texto
        mal = pedir(4, "tools/call", name="sas_tablas", arguments={"libreria": "OCULTA"})
        assert mal["isError"] and "Qué hacer:" in mal["content"][0]["text"]
        p.stdin.close()
        assert p.wait(5) == 0
        assert p.stdout.read() == b""
    finally:
        p.kill()
        p.stdout.close()
        p.stderr.close()
        p.wait()


def test_catalogo_ver_trae_lo_que_advierte_el_diccionario(proyecto, hijos):
    nota = "Se ajusta con los pagos del mes siguiente"
    texto = f"Campo;Descripción;Observaciones\nSALDO;Saldo al cierre;{nota}\n"
    (proyecto / "dic.csv").write_text(texto, encoding="utf-8")
    importar = ["catalogo", "importar", "dic.csv", "--mapeo", "tabla=VENTAS.FACTURAS"]
    assert [cli.principal(importar), cli.principal([*importar, "--confirmar"])] == [3, 0]
    _ficha(proyecto, "VENTAS.FACTURAS", "{}")
    [ver] = usar(("catalogo_ver", "VENTAS.FACTURAS"))
    assert f"SALDO: PUEDE TRAER INFORMACIÓN DEL FUTURO, pregunta cuándo se conoce. {nota}" in ver


def test_el_numero_de_una_factura_no_se_niega(proyecto, hijos):
    detalle = pd.DataFrame({"NUM_DOC": [1, 1], "LINEA": [1, 2], "CANTIDAD": [3, 4]})
    with SesionSimulada(proyecto / ".mlsas" / "simulado.sqlite", ["VENTAS"]) as s:
        s.subir(detalle, "VENTAS", "FACTURAS_DET", "Detalle de facturas")
    _ficha(proyecto, "VENTAS.FACTURAS_DET", "{}")
    [columnas] = usar(("sas_columnas", "VENTAS", "FACTURAS_DET"))
    assert "NUM_DOC | num 8" in columnas and "PROHIBIDA" not in columnas
