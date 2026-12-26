"""``proyecto.yaml``: nada se convierte a escondidas y cada error dice qué campo y qué poner."""

from __future__ import annotations

import pytest
import yaml
from conftest import _yaml_clientes, _yaml_demanda

from mlsas import config
from mlsas.errores import ErrorConfiguracion


@pytest.fixture(autouse=True)
def _sin_variables(monkeypatch):
    for nombre in ("SAS_LIB_TRABAJO", "MLSAS_TRABAJO", "MLSAS_PROYECTO"):
        monkeypatch.delenv(nombre, raising=False)


def _cargar(tmp_path, texto: str) -> config.Proyecto:
    (tmp_path / "proyecto.yaml").write_text(texto, encoding="utf-8")
    return config.cargar(tmp_path)


def _hallazgos(contenido: dict, tmp_path, **cambios: dict) -> dict[str, tuple[str, str]]:
    for seccion, valores in cambios.items():
        contenido.setdefault(seccion, {}).update(valores)
    p = config.desde_dict(contenido, tmp_path)
    vistos = [(x.donde, x.gravedad, f"{x.mensaje} {x.que_hacer}") for x in config.revisar(p)]
    donde = [v[0] for v in vistos]
    assert len(set(donde)) == len(donde), "el mismo campo no debe dar dos hallazgos"
    return {d: (g, m) for d, g, m in vistos}


def _errores(contenido: dict, tmp_path, **cambios: dict) -> set[str]:
    return {d for d, (g, _) in _hallazgos(contenido, tmp_path, **cambios).items() if g == "error"}


# --- YAML -----------------------------------------------------------------------------------


def test_nada_se_convierte_a_escondidas(tmp_path):
    p = _cargar(
        tmp_path,
        "datos: {objetivo: NO, categoricas: [on, si, 01]}\n"
        "sas: {historia: 012, parametros: {PAIS: NO, BODEGA: 01, HORA: 12:30, TOPE: 1E3, N: 5}}\n"
        "modelo: {parametros: {hgb: {learning_rate: 1e-3, max_iter: 200}}}\n"
        "produccion: {publicar_csv: true}\n",
    )
    assert p.datos.objetivo == "no"
    assert p.datos.categoricas == ["on", "si", "01"]
    assert p.sas.historia == 12
    assert p.sas.parametros == {
        "PAIS": "NO", "BODEGA": "01", "HORA": "12:30", "TOPE": "1E3", "N": 5,
    }  # fmt: skip
    assert p.modelo.parametros["hgb"] == {"learning_rate": 0.001, "max_iter": 200}
    assert p.produccion.publicar_csv is True
    assert p.hallazgos_lectura == []


@pytest.mark.parametrize("texto", ["si", "sí", "Sí", "yes", "TRUE"])
def test_un_campo_logico_acepta_si(tmp_path, texto):
    assert _cargar(tmp_path, f"produccion: {{publicar_csv: {texto}}}").produccion.publicar_csv
    p = _cargar(tmp_path, "produccion: {publicar_csv: NO}")
    assert (p.produccion.publicar_csv, p.hallazgos_lectura) == (False, [])


@pytest.mark.parametrize(
    ("texto", "dice"),
    [
        ("datos:\n\tfecha: x\n", "línea 2"),
        ("caso:\n  nombre: 'x\n", "comillas"),
        ("datos: {fecha: a}\ncaso: {}\ndatos: {objetivo: b}\n", "repite 'datos'"),
        ("validacion:\n  cortes: 3\n  cortes: 8\n", "repite 'cortes'"),
        ("- a\n- b\n", "secciones"),
    ],
)
def test_yaml_roto_se_explica_en_espanol(tmp_path, texto, dice):
    with pytest.raises(ErrorConfiguracion) as e:
        _cargar(tmp_path, texto)
    assert dice in str(e.value)
    assert not any(x in str(e.value) for x in ("expected", "found", "mapping"))


def test_archivo_de_bloc_de_notas(tmp_path):
    texto = yaml.safe_dump(_yaml_demanda(), allow_unicode=True).replace("\n", "\r\n")
    (tmp_path / "proyecto.yaml").write_bytes(b"\xef\xbb\xbf" + texto.encode())
    assert config.cargar(tmp_path).nombre == "demanda-prueba"
    (tmp_path / "proyecto.yaml").write_bytes("caso: {decision: año}".encode("cp1252"))
    with pytest.raises(ErrorConfiguracion, match="UTF-8"):
        config.cargar(tmp_path)


# --- valores --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("valor", "dice"),
    [
        ("35%", "0.35"),
        ("45 %", "sin el signo"),
        ("0,35", "punto decimal"),
        ("1,500", "sin comas"),
        ("mucho", "se esperaba un número"),
        (float("nan"), "se esperaba un número"),
        (True, "se esperaba un número"),
        ([1], "se esperaba un número"),
    ],
)
def test_numero_mal_escrito(tmp_path, valor, dice):
    gravedad, mensaje = _hallazgos(_yaml_demanda(), tmp_path, metrica={"aceptable": valor})[
        "metrica.aceptable"
    ]
    assert gravedad == "error" and dice in mensaje
    assert "could not" not in mensaje


def test_pendiente_cuenta_como_vacio_en_cualquier_tipo(tmp_path):
    cambios = {
        "metrica": {"aceptable": "PENDIENTE", "alerta": "pendiente: preguntar"},
        "datos": {"entidad": "PENDIENTE", "fecha": "PENDIENTE", "objetivo": "PENDIENTE"},
        "validacion": {"cortes": "PENDIENTE"},
        "produccion": {"publicar_csv": "PENDIENTE"},
    }
    h = _hallazgos(_yaml_demanda(), tmp_path, **cambios)
    assert h["metrica.aceptable"][1].startswith("falta")
    assert h["metrica.alerta"] == ("aviso", h["metrica.alerta"][1])
    assert {"datos.entidad", "datos.fecha", "datos.objetivo"} <= set(h)
    assert not {"validacion.cortes", "produccion.publicar_csv"} & set(h)


def test_una_columna_puede_llamarse_pendiente_algo(tmp_path):
    c = _yaml_demanda()
    c["datos"].update(objetivo="Pendientes", excluir=["PENDIENTE_PAGO", "PENDIENTE", "costo"])
    d = config.desde_dict(c, tmp_path).datos
    assert (d.objetivo, d.excluir) == ("pendientes", ["pendiente_pago", "costo"])


@pytest.mark.parametrize("valor", [True, ["a", "b"], {"a": 1}])
def test_un_nombre_que_no_es_nombre(tmp_path, valor):
    assert "datos.objetivo" in _errores(_yaml_demanda(), tmp_path, datos={"objetivo": valor})
    assert "datos.entidad" in _errores(_yaml_demanda(), tmp_path, datos={"entidad": [valor]})


def test_columnas_en_minusculas_y_sin_repetir(tmp_path):
    c = _yaml_demanda()
    c["datos"].update(
        entidad=["PRODUCTO", " Bodega", "producto"], fecha="SEMANA", objetivo="Unidades",
        categoricas="ZONA, Zona", conocidas_futuro=["PROMO"], excluir=["COSTO"], sensibles=["X"],
    )  # fmt: skip
    c["linea_base"] = {"metodo": "columna", "columna": "PLAN"}
    p = config.desde_dict(c, tmp_path)
    assert p.llave == ["producto", "bodega", "semana"]
    d = p.datos
    assert (d.objetivo, d.categoricas, d.conocidas_futuro) == ("unidades", ["zona"], ["promo"])
    assert (d.excluir, d.sensibles, p.linea_base.columna) == (["costo"], ["x"], "plan")


def test_campos_desconocidos_sugieren_el_parecido(tmp_path):
    c = _yaml_demanda() | {"metricas": {}}
    h = _hallazgos(c, tmp_path, datos={"objetibo": "x"})
    assert "'objetivo'" in h["datos.objetibo"][1] and "'metrica'" in h["metricas"][1]


@pytest.mark.parametrize("conjuntos", ["sas/historia", ["historia"], {"historia": "sas/historia"}])
def test_conjuntos_mal_escritos(tmp_path, conjuntos):
    c = _yaml_demanda()
    c["sas"]["conjuntos"] = conjuntos
    assert "sas.conjuntos" in _errores(c, tmp_path)


# --- revisar --------------------------------------------------------------------------------


@pytest.mark.parametrize("crear", [_yaml_demanda, lambda: _yaml_clientes("regresion"),
                                   lambda: _yaml_clientes("clasificacion")])  # fmt: skip
def test_un_proyecto_bueno_no_tiene_errores(tmp_path, crear):
    assert _errores(crear(), tmp_path) == set()


@pytest.mark.parametrize(
    ("metrica", "aceptable", "mal"),
    [
        ("wape", 35, True), ("wape", 0.35, False), ("wape", -0.1, True), ("mae", 35, False),
        ("mae", -1, True), ("mase", 1.2, False),
    ],
)  # fmt: skip
def test_umbral_fuera_de_escala(tmp_path, metrica, aceptable, mal):
    m = {"principal": metrica, "aceptable": aceptable, "alerta": None}
    h = _hallazgos(_yaml_demanda(), tmp_path, metrica=m)
    assert ("metrica.aceptable" in h) is mal
    if aceptable == 35 and mal:
        assert "0.35" in h["metrica.aceptable"][1]


def test_umbral_de_clasificacion(tmp_path):
    m = {"principal": "auc", "aceptable": 70, "alerta": 65}
    assert {"metrica.aceptable", "metrica.alerta"} <= _errores(
        _yaml_clientes("clasificacion"), tmp_path, metrica=m
    )


@pytest.mark.parametrize(
    ("principal", "aceptable", "alerta", "mal"),
    [("wape", 0.3, 0.2, True), ("wape", 0.3, 0.3, False), ("auc", 0.7, 0.8, True),
     ("auc", 0.7, 0.6, False)],
)  # fmt: skip
def test_la_alerta_no_es_mas_exigente(tmp_path, principal, aceptable, alerta, mal):
    c = _yaml_demanda() if principal == "wape" else _yaml_clientes("clasificacion")
    m = {"principal": principal, "aceptable": aceptable, "alerta": alerta}
    assert ("metrica.alerta" in _errores(c, tmp_path, metrica=m)) is mal


@pytest.mark.parametrize(
    ("donde", "cambios"),
    [
        ("datos.objetivo", {"datos": {"objetivo": "bodega"}}),
        ("datos.objetivo", {"datos": {"objetivo": "SEMANA"}}),
        ("datos.fecha", {"datos": {"fecha": "bodega"}}),
        ("datos.excluir", {"datos": {"excluir": ["unidades"]}}),
        ("datos.excluir", {"datos": {"excluir": ["bodega"]}}),
        ("datos.categoricas", {"datos": {"categoricas": ["unidades"]}}),
        ("datos.conocidas_futuro", {"datos": {"conocidas_futuro": ["unidades"]}}),
        ("datos.conocidas_futuro", {"datos": {"conocidas_futuro": ["zona"]}}),
        ("datos.conocidas_futuro", {"datos": {"conocidas_futuro": ["x"], "excluir": ["x"]}}),
        ("datos.objetivo_minimo", {"datos": {"objetivo_minimo": 5, "objetivo_maximo": 1}}),
        ("datos.vigencia", {"datos": {"vigencia": 0}}),
        ("linea_base.columna", {"linea_base": {"metodo": "columna", "columna": "unidades"}}),
        ("linea_base.columna", {"linea_base": {"metodo": "columna", "columna": "PENDIENTE"}}),
        ("linea_base.ventana", {"linea_base": {"metodo": "media_movil", "ventana": 0}}),
        ("linea_base.periodo", {"linea_base": {"metodo": "estacional", "periodo": -52}}),
        ("linea_base.periodo", {"linea_base": {"metodo": "estacional", "periodo": None}}),
        ("validacion.paso", {"validacion": {"paso": -1}}),
        ("validacion.horizonte", {"validacion": {"horizonte": 0}}),
        ("metrica.mejora_minima", {"metrica": {"mejora_minima": 2}}),
        ("metrica.principal", {"metrica": {"principal": "auc"}}),
        ("modelo.semilla", {"modelo": {"semilla": -1}}),
        ("modelo.parametros", {"modelo": {"parametros": {"learning_rate": 0.1}}}),
        ("modelo.parametros", {"modelo": {"parametros": {"hgb": 5}}}),
        ("modelo.candidatos", {"modelo": {"candidatos": ["xgboost"]}}),
        ("monitoreo.filas_alerta", {"monitoreo": {"filas_alerta": 30}}),
        ("produccion.espera_dias", {"produccion": {"espera_dias": -1}}),
        ("sas.historia", {"sas": {"historia": 17}}),
        ("sas.prediccion", {"sas": {"prediccion": "actuales"}}),
    ],
)
def test_contradicciones_que_se_atrapan(tmp_path, donde, cambios):
    c = _yaml_demanda()
    c["sas"]["historia"] = 120
    assert _errores(c, tmp_path, **cambios) == {donde}


def test_historia_justa(tmp_path):
    # 4 semanas por 3 cortes, y antes un ciclo entero para comparar con el año pasado.
    anual = {"linea_base": {"metodo": "estacional", "periodo": 52}}
    assert _errores(_yaml_demanda(), tmp_path, sas={"historia": 65}, **anual) == set()
    assert _errores(_yaml_demanda(), tmp_path, sas={"historia": 64}, **anual) == {"sas.historia"}
    # Mensual, 3 cortes, madura en 3: el más antiguo entrena hasta 8 meses antes del corte.
    c = _yaml_clientes("clasificacion")
    c["datos"]["maduracion"] = 3
    assert _errores(c, tmp_path, sas={"historia": 10}) == set()
    assert _errores(c, tmp_path, sas={"historia": 9}) == {"sas.historia"}


def test_por_entidad_no_admite_mas_cortes_que_grupos(tmp_path):
    c = _yaml_clientes("clasificacion")
    v = {"esquema": "por_entidad", "cortes": 10}
    assert _errores(c, tmp_path, validacion=v) == set()
    assert _errores(c, tmp_path, validacion={"cortes": 100}) == {"validacion.cortes"}


def test_avisos_de_poblacion_y_maduracion(tmp_path):
    c = _yaml_clientes("clasificacion")
    assert "datos.maduracion" not in _hallazgos(c, tmp_path)
    h = _hallazgos(c, tmp_path, datos={"maduracion": 0})
    assert h["datos.maduracion"][0] == h["caso.poblacion"][0] == "aviso"
    assert "datos.maduracion" not in _hallazgos(_yaml_clientes("regresion"), tmp_path)
    assert "caso.poblacion" not in _hallazgos(c, tmp_path, caso={"poblacion": "activos"})


def test_la_vigencia_es_de_pronostico(tmp_path):
    assert "datos.vigencia" not in _hallazgos(_yaml_demanda(), tmp_path, datos={"vigencia": 3})
    h = _hallazgos(_yaml_clientes("regresion"), tmp_path, datos={"vigencia": 3})
    assert h["datos.vigencia"][0] == "aviso"


def test_exigir_valido_dice_los_campos(tmp_path):
    c = _yaml_demanda()
    c["metrica"]["aceptable"] = "0,35"
    with pytest.raises(ErrorConfiguracion, match="metrica.aceptable"):
        config.exigir_valido(config.desde_dict(c, tmp_path))


# --- .env y rutas ---------------------------------------------------------------------------


def test_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MIA", "del servidor")
    for nombre in ("UNA", "DOS", "VACIA"):
        monkeypatch.delenv(nombre, raising=False)
    (tmp_path / ".env").write_text(
        "# nota\nMIA=del archivo\nexport UNA='con # adentro'\nDOS = 2  # nota\nVACIA=\n",
        encoding="utf-8-sig",
    )
    config.cargar_env(tmp_path)
    import os

    assert [os.environ.get(x) for x in ("MIA", "UNA", "DOS", "VACIA")] == [
        "del servidor", "con # adentro", "2", None,
    ]  # fmt: skip


@pytest.mark.parametrize("nombre", [".env", "proyecto.yaml"])
def test_guardado_en_ansi_por_el_bloc_de_notas(tmp_path, nombre):
    """Una ñ o un acento en ANSI no es UTF-8: se dice qué hacer, sin citar el contenido."""
    (tmp_path / "proyecto.yaml").write_text("caso:\n  nombre: x\n", encoding="utf-8")
    (tmp_path / nombre).write_bytes("caso: # contraseña de prueba\n".encode("cp1252"))
    with pytest.raises(ErrorConfiguracion, match="no está en UTF-8") as e:
        config.cargar(tmp_path)
    assert "Guardar como" in str(e.value) and "prueba" not in str(e.value)


def test_lo_que_no_va_a_git_sale_de_la_carpeta_de_trabajo(tmp_path, monkeypatch):
    p = config.desde_dict(_yaml_demanda(), tmp_path / "repo")
    monkeypatch.setenv("MLSAS_TRABAJO", str(tmp_path / "fuera"))
    fuera = (tmp_path / "fuera").resolve()
    assert p.ruta("datos", "x") == fuera / "datos" / "x"
    assert p.ruta("modelos", "candidatos") == fuera / "modelos" / "candidatos"
    assert p.ruta("modelos", "campeon") == tmp_path / "repo" / "modelos" / "campeon"
