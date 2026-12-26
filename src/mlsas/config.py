"""``proyecto.yaml``: el contrato del proyecto.

Todo lo que cambia un resultado vive en ese archivo (qué se predice, con qué ventana, contra
qué línea base y con qué umbral). Los secretos no: van en ``.env`` o en el archivo authinfo.

``cargar()`` lee y arma objetos con valores por defecto; ``revisar()`` dice qué falta, en
palabras que sirven para completar el archivo.
"""

from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from .errores import ErrorConfiguracion
from .periodos import FRECUENCIAS, INICIOS_SEMANA, Periodo
from .salida import Hallazgo

ARCHIVO = "proyecto.yaml"
TIPOS = ("pronostico", "regresion", "clasificacion")
ESQUEMAS = ("origen_movil", "fuera_de_tiempo", "por_entidad")
RELLENOS = ("cero", "nada")
TRANSFORMACIONES = ("ninguna", "log1p")
CANDIDATOS = ("hgb", "lightgbm", "lineal")
PENDIENTE = "PENDIENTE"

METRICAS_POR_TIPO = {
    "pronostico": ("wape", "mae", "rmse", "mase", "sesgo"),
    "regresion": ("mae", "rmse", "wape", "r2", "mape", "dentro_20", "sesgo"),
    "clasificacion": ("auc", "gini", "ks", "ap", "brier", "logloss", "lift_10"),
}
LINEAS_BASE_POR_TIPO = {
    "pronostico": ("ultimo", "estacional", "media_movil", "columna"),
    "regresion": ("mediana", "media", "columna"),
    "clasificacion": ("tasa", "columna"),
}


@dataclass
class Caso:
    """Paso 1: qué se predice, para qué decisión y quién responde."""

    nombre: str = ""
    tipo: str = ""
    descripcion: str = ""
    decision: str = ""
    poblacion: str = ""
    duenos: dict[str, str] = field(default_factory=dict)


@dataclass
class Datos:
    """Forma de la tabla con la que se entrena y se predice.

    ``maduracion`` son los períodos que hay que esperar para conocer el objetivo. Si se predice
    «cancela en los próximos 3 meses», vale 3: los cortes más recientes todavía no tienen
    respuesta completa y entrenar con ellos enseñaría que casi nadie cancela.
    """

    entidad: list[str] = field(default_factory=list)
    fecha: str = ""
    frecuencia: str = ""
    inicio_semana: str = "lunes"
    objetivo: str = ""
    unidad: str = ""
    categoricas: list[str] = field(default_factory=list)
    conocidas_futuro: list[str] = field(default_factory=list)
    excluir: list[str] = field(default_factory=list)
    sensibles: list[str] = field(default_factory=list)
    rellenar: str = "cero"
    maduracion: int = 0
    objetivo_minimo: float | None = None
    objetivo_maximo: float | None = None


@dataclass
class Conjunto:
    """Un grupo de programas SAS que termina en una tabla que se baja a Python."""

    nombre: str = ""
    carpeta: str = ""
    tabla: str = "BASE"
    llave: list[str] = field(default_factory=list)
    con_objetivo: bool = True
    parametros: dict[str, Any] = field(default_factory=dict)


@dataclass
class Sas:
    """Paso 3: de dónde salen los datos y dónde se permite escribir."""

    libreria_trabajo: str = "WORK"
    librerias_escritura: list[str] = field(default_factory=list)
    librerias_lectura: list[str] = field(default_factory=list)
    historia: int = 24
    parametros: dict[str, Any] = field(default_factory=dict)
    conjuntos: dict[str, Conjunto] = field(default_factory=dict)
    entrenamiento: str = "historia"
    prediccion: str = "historia"


@dataclass
class Validacion:
    """Paso 4: cómo se separa el tiempo para no engañarse."""

    esquema: str = ""
    horizonte: int = 1
    cortes: int = 3
    prueba: int = 1
    paso: int | None = None


@dataclass
class Metrica:
    """Paso 1: con qué se mide y desde dónde es aceptable."""

    principal: str = ""
    aceptable: float | None = None
    alerta: float | None = None
    secundarias: list[str] = field(default_factory=list)
    mejora_minima: float = 0.02


@dataclass
class LineaBase:
    """Lo que habría que superar para que el modelo valga la pena."""

    metodo: str = ""
    periodo: int | None = None
    ventana: int = 4
    columna: str = ""


@dataclass
class Modelo:
    candidatos: list[str] = field(default_factory=lambda: ["hgb", "lineal"])
    transformacion: str = "ninguna"
    variables: str = "src/variables.py"
    semilla: int = 42
    parametros: dict[str, Any] = field(default_factory=dict)


@dataclass
class Registro:
    """Paso 5: nombres en MLflow."""

    nombre: str = ""
    experimento: str = ""


@dataclass
class Monitoreo:
    """Paso 7: qué dispara una alerta."""

    psi_alerta: float = 0.25
    faltantes_alerta: float = 0.10
    filas_alerta: float = 0.30
    periodos_evaluacion: int = 4


@dataclass
class Produccion:
    """Paso 6: la corrida periódica.

    ``espera_dias`` son los días que tarda la fuente en cargar después del cierre: con 0, el
    lunes ya se usa la semana que terminó el domingo; con 1, se usa a partir del martes.
    """

    espera_dias: int = 0
    publicar_csv: bool = False
    tabla_sas: str = ""


@dataclass
class Catalogo:
    """Dónde está la documentación de las tablas (además de ``catalogo/`` del proyecto)."""

    carpetas: list[str] = field(default_factory=list)


_SECCIONES: dict[str, type] = {
    "caso": Caso,
    "datos": Datos,
    "sas": Sas,
    "validacion": Validacion,
    "metrica": Metrica,
    "linea_base": LineaBase,
    "modelo": Modelo,
    "registro": Registro,
    "monitoreo": Monitoreo,
    "produccion": Produccion,
    "catalogo": Catalogo,
}


@dataclass
class Proyecto:
    """Configuración leída, con la carpeta raíz a la que se refieren todas las rutas."""

    raiz: Path
    caso: Caso = field(default_factory=Caso)
    datos: Datos = field(default_factory=Datos)
    sas: Sas = field(default_factory=Sas)
    validacion: Validacion = field(default_factory=Validacion)
    metrica: Metrica = field(default_factory=Metrica)
    linea_base: LineaBase = field(default_factory=LineaBase)
    modelo: Modelo = field(default_factory=Modelo)
    registro: Registro = field(default_factory=Registro)
    monitoreo: Monitoreo = field(default_factory=Monitoreo)
    produccion: Produccion = field(default_factory=Produccion)
    catalogo: Catalogo = field(default_factory=Catalogo)
    hallazgos_lectura: list[Hallazgo] = field(default_factory=list, repr=False)
    crudo: dict[str, Any] = field(default_factory=dict, repr=False)

    # --- rutas ------------------------------------------------------------------------

    @property
    def trabajo(self) -> Path:
        """Dónde vive lo que no va a git: datos, reportes, candidatos y estado local.

        Es la misma raíz, salvo que ``MLSAS_TRABAJO`` diga otra carpeta. Hace falta donde el
        código se copia de cero en cada corrida (Docker, GitHub Actions) y lo demás debe quedar.
        """
        fuera = os.environ.get("MLSAS_TRABAJO", "").strip()
        return Path(fuera).expanduser().resolve() if fuera else self.raiz

    def ruta(self, *partes: str | Path) -> Path:
        """Ruta absoluta dentro del proyecto; lo que no va a git sale de :attr:`trabajo`."""
        ruta = Path(*partes)
        if ruta.is_absolute():
            return ruta
        return (self.trabajo if _no_va_a_git(ruta) else self.raiz) / ruta

    @property
    def estado(self) -> Path:
        """Carpeta local del kit (bitácoras, candados, base de MLflow)."""
        return self.ruta(".mlsas")

    def carpeta_datos(self, conjunto: str, corte: Periodo) -> Path:
        return self.ruta("datos", "crudo", conjunto, corte.etiqueta)

    def carpeta_salida(self, corte: Periodo) -> Path:
        return self.ruta("datos", "salida", corte.etiqueta)

    def carpeta_reporte(self, tipo: str, nombre: str) -> Path:
        return self.ruta("reportes", tipo, nombre)

    # --- atajos -----------------------------------------------------------------------

    @property
    def nombre(self) -> str:
        return self.caso.nombre

    @property
    def tipo(self) -> str:
        return self.caso.tipo

    @property
    def es_pronostico(self) -> bool:
        return self.caso.tipo == "pronostico"

    @property
    def llave(self) -> list[str]:
        """Entidad más fecha: una fila por cada combinación."""
        return [*self.datos.entidad, self.datos.fecha]

    @property
    def nombre_registro(self) -> str:
        return self.registro.nombre or self.caso.nombre

    @property
    def experimento(self) -> str:
        return self.registro.experimento or self.caso.nombre

    def periodo(self, texto: str | int) -> Periodo:
        """Interpreta un corte con la frecuencia del proyecto."""
        return Periodo.desde_texto(texto, self.datos.frecuencia, self.datos.inicio_semana)

    def conjunto(self, nombre: str) -> Conjunto:
        try:
            return self.sas.conjuntos[nombre]
        except KeyError:
            conocidos = ", ".join(self.sas.conjuntos) or "ninguno"
            raise ErrorConfiguracion(
                f"No existe el conjunto de datos {nombre!r} en {ARCHIVO} (hay: {conocidos}).",
                "Defínelo en la sección sas.conjuntos.",
            ) from None

    @property
    def librerias_escribibles(self) -> set[str]:
        """Únicas librerías SAS donde el kit acepta crear o borrar tablas."""
        return {
            "WORK",
            self.sas.libreria_trabajo.upper(),
            *(lib.upper() for lib in self.sas.librerias_escritura),
        }


def _no_va_a_git(ruta: Path) -> bool:
    """Lo mismo que ignora el ``.gitignore`` del proyecto."""
    partes = ruta.parts
    return partes[:1] in ((".mlsas",), ("datos",), ("reportes",)) or partes[:2] in (
        ("modelos", "candidatos"),
        ("modelos", "anteriores"),
    )


# --- lectura --------------------------------------------------------------------------------


def buscar_raiz(desde: Path | str | None = None) -> Path:
    """Carpeta que contiene ``proyecto.yaml``, buscando hacia arriba."""
    inicio = Path(desde or os.environ.get("MLSAS_PROYECTO") or Path.cwd()).resolve()
    if inicio.is_file():
        inicio = inicio.parent
    for carpeta in (inicio, *inicio.parents):
        if (carpeta / ARCHIVO).is_file():
            return carpeta
    raise ErrorConfiguracion(
        f"No encuentro {ARCHIVO} en {inicio} ni en las carpetas de arriba.",
        "Crea un proyecto con: mlsas nuevo mi-proyecto   (o entra a la carpeta del proyecto).",
    )


def _lista(valor: Any) -> list[str]:
    if valor is None:
        return []
    if isinstance(valor, (list, tuple)):
        return [str(v) for v in valor]
    return [parte.strip() for parte in str(valor).split(",") if parte.strip()]


def _construir(clase: type, valores: dict[str, Any], donde: str, avisos: list[Hallazgo]) -> Any:
    conocidos = {f.name: f for f in fields(clase)}
    limpio: dict[str, Any] = {}
    for clave, valor in valores.items():
        if clave not in conocidos:
            parecido = difflib.get_close_matches(str(clave), conocidos, n=1)
            sugerencia = f"¿Quisiste escribir '{parecido[0]}'?" if parecido else "Bórralo."
            avisos.append(
                Hallazgo("aviso", f"{donde}.{clave}", "campo desconocido, se ignora", sugerencia)
            )
            continue
        if valor is None:
            continue
        tipo = str(conocidos[clave].type)
        if tipo.startswith("list"):
            limpio[clave] = _lista(valor)
            continue
        try:
            if tipo.startswith("dict"):
                if not isinstance(valor, dict):
                    raise ValueError("se esperaba un mapa de clave: valor")
                limpio[clave] = valor
            elif tipo == "bool":
                if not isinstance(valor, bool):
                    raise ValueError("se esperaba true o false")
                limpio[clave] = valor
            elif tipo.startswith("int"):
                if isinstance(valor, bool) or float(valor) != int(float(valor)):
                    raise ValueError("se esperaba un número entero")
                limpio[clave] = int(float(valor))
            elif tipo.startswith("float"):
                if isinstance(valor, bool):
                    raise ValueError("se esperaba un número")
                limpio[clave] = float(valor)
            else:
                limpio[clave] = str(valor).strip()
        except (TypeError, ValueError) as error:
            avisos.append(Hallazgo("error", f"{donde}.{clave}", f"valor {valor!r}: {error}"))
    return clase(**limpio)


def desde_dict(crudo: dict[str, Any], raiz: Path) -> Proyecto:
    """Arma un :class:`Proyecto` a partir del contenido de ``proyecto.yaml``."""
    avisos: list[Hallazgo] = []
    secciones: dict[str, Any] = {}
    for clave, valor in crudo.items():
        if clave == "version":
            continue
        if clave not in _SECCIONES:
            parecido = difflib.get_close_matches(str(clave), _SECCIONES, n=1)
            sugerencia = f"¿Quisiste escribir '{parecido[0]}'?" if parecido else "Bórrala."
            avisos.append(Hallazgo("aviso", str(clave), "sección desconocida", sugerencia))
            continue
        if valor is not None and not isinstance(valor, dict):
            avisos.append(Hallazgo("error", clave, "debe ser un grupo de campos"))
            continue
        contenido = dict(valor or {})
        conjuntos = contenido.pop("conjuntos", None) if clave == "sas" else None
        seccion = _construir(_SECCIONES[clave], contenido, clave, avisos)
        if conjuntos:
            for nombre, definicion in dict(conjuntos).items():
                definido = _construir(
                    Conjunto, dict(definicion or {}), f"sas.conjuntos.{nombre}", avisos
                )
                definido.nombre = str(nombre)
                definido.carpeta = definido.carpeta or f"sas/{nombre}"
                seccion.conjuntos[str(nombre)] = definido
        secciones[clave] = seccion
    return Proyecto(raiz=raiz, crudo=crudo, hallazgos_lectura=avisos, **secciones)


def cargar(ruta: Path | str | None = None) -> Proyecto:
    """Lee ``proyecto.yaml`` (buscándolo hacia arriba) y carga ``.env`` si existe."""
    import yaml

    raiz = buscar_raiz(ruta)
    archivo = raiz / ARCHIVO
    try:
        crudo = yaml.safe_load(archivo.read_text(encoding="utf-8-sig")) or {}
    except yaml.YAMLError as error:
        raise ErrorConfiguracion(
            f"{ARCHIVO} no es un YAML válido: {error}",
            "Revisa la sangría y las comillas cerca de la línea indicada.",
        ) from error
    except UnicodeDecodeError as error:
        raise ErrorConfiguracion(
            f"{ARCHIVO} no está en UTF-8.", "Guárdalo de nuevo con codificación UTF-8."
        ) from error
    if not isinstance(crudo, dict):
        raise ErrorConfiguracion(f"{ARCHIVO} debe contener secciones (caso:, datos:, ...).")
    cargar_env(raiz)
    p = desde_dict(crudo, raiz)
    if propia := os.environ.get("SAS_LIB_TRABAJO", "").strip():
        p.sas.libreria_trabajo = propia  # cada persona suele tener la suya
    return p


_SECRETOS = ("SAS_CLAVE", "SMTP_CLAVE", "AVISO_WEBHOOK")
_LINEA_ENV = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def leer_env(ruta: Path) -> dict[str, str]:
    """Lee un archivo ``.env`` sencillo (``CLAVE=valor``, comentarios con ``#``)."""
    valores: dict[str, str] = {}
    if not ruta.is_file():
        return valores
    for linea in ruta.read_text(encoding="utf-8-sig").splitlines():
        coincide = _LINEA_ENV.match(linea)
        if not coincide or linea.lstrip().startswith("#"):
            continue
        clave, valor = coincide.groups()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        else:
            valor = re.sub(r"\s+#.*$", "", valor)
        valores[clave] = valor
    return valores


def cargar_env(raiz: Path) -> None:
    """Pasa ``.env`` al entorno sin pisar lo que ya esté definido (el servidor manda).

    Una variable vacía cuenta como no definida: así llega un secreto que no existe en GitHub.
    """
    for clave, valor in leer_env(raiz / ".env").items():
        if valor != "" and not os.environ.get(clave):
            os.environ[clave] = valor
    for clave in _SECRETOS:
        archivo = os.environ.get(f"{clave}_ARCHIVO", "").strip()
        if archivo and not os.environ.get(clave):
            os.environ[clave] = _leer_secreto(clave, Path(archivo).expanduser())


def _leer_secreto(clave: str, archivo: Path) -> str:
    """Secreto montado como archivo (Docker, Kubernetes). ``utf-8-sig``: Windows agrega un BOM."""
    try:
        valor = archivo.read_text(encoding="utf-8-sig").strip("\r\n")
    except (OSError, UnicodeDecodeError) as error:
        raise ErrorConfiguracion(
            f"No se pudo leer el archivo de {clave}_ARCHIVO ({type(error).__name__}).",
            "Revisa que exista, que esté en UTF-8 y que este usuario pueda leerlo.",
        ) from None
    if not valor:
        raise ErrorConfiguracion(f"El archivo de {clave}_ARCHIVO está vacío.")
    return valor


# --- revisión -------------------------------------------------------------------------------


def _vacio(valor: Any) -> bool:
    return valor in (None, "", [], {}) or (
        isinstance(valor, str) and valor.strip().upper().startswith(PENDIENTE)
    )


def revisar(p: Proyecto) -> list[Hallazgo]:
    """Todo lo que falta o se contradice en ``proyecto.yaml``."""
    h: list[Hallazgo] = list(p.hallazgos_lectura)

    def error(donde: str, mensaje: str, que_hacer: str = "") -> None:
        h.append(Hallazgo("error", donde, mensaje, que_hacer))

    def aviso(donde: str, mensaje: str, que_hacer: str = "") -> None:
        h.append(Hallazgo("aviso", donde, mensaje, que_hacer))

    # Paso 1: el caso
    if _vacio(p.caso.nombre) or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", p.caso.nombre):
        error(
            "caso.nombre",
            "falta, o tiene mayúsculas, espacios o acentos",
            "Usa minúsculas, números y guiones: demanda-semanal.",
        )
    if p.caso.tipo not in TIPOS:
        error("caso.tipo", f"debe ser uno de: {', '.join(TIPOS)}")
        return h
    if _vacio(p.caso.decision):
        error(
            "caso.decision",
            "falta la decisión que se toma con el resultado",
            "Ejemplo: 'Cuánto comprar por bodega cada lunes'.",
        )
    if _vacio(p.caso.descripcion):
        aviso("caso.descripcion", "falta una frase que explique el caso")
    for rol, explicacion in (
        ("negocio", "quién usa el resultado"),
        ("tecnico", "quién lo mantiene"),
        ("aprueba", "quién autoriza cambiar el modelo en producción"),
    ):
        if _vacio(p.caso.duenos.get(rol)):
            aviso(f"caso.duenos.{rol}", f"falta {explicacion}")

    # Forma de los datos
    for campo, explicacion in (
        ("entidad", "columnas que identifican cada caso (sin la fecha)"),
        ("fecha", "columna de tiempo"),
        ("objetivo", "columna que se quiere predecir"),
    ):
        if _vacio(getattr(p.datos, campo)):
            error(
                f"datos.{campo}",
                f"faltan las {explicacion}" if campo == "entidad" else f"falta la {explicacion}",
            )
    if p.datos.frecuencia not in FRECUENCIAS:
        error("datos.frecuencia", f"debe ser una de: {', '.join(FRECUENCIAS)}")
    if p.datos.inicio_semana not in INICIOS_SEMANA:
        error("datos.inicio_semana", f"debe ser uno de: {', '.join(INICIOS_SEMANA)}")
    if p.datos.rellenar not in RELLENOS:
        error("datos.rellenar", f"debe ser uno de: {', '.join(RELLENOS)}")
    if _vacio(p.datos.unidad) and not p.caso.tipo == "clasificacion":
        aviso(
            "datos.unidad",
            "falta la unidad del objetivo",
            "Escribe unidades, USD, moneda local... Los errores de unidad son difíciles de ver.",
        )
    if p.datos.objetivo and p.datos.objetivo in p.datos.excluir:
        error("datos.excluir", "el objetivo no puede estar excluido")
    if p.datos.objetivo and p.datos.objetivo in p.datos.conocidas_futuro:
        error("datos.conocidas_futuro", "el objetivo no se conoce a futuro: sería fuga")
    if p.datos.conocidas_futuro and not p.es_pronostico:
        aviso("datos.conocidas_futuro", "sólo se usa en pronóstico")
    if p.datos.maduracion < 0:
        error("datos.maduracion", "no puede ser negativa")
    elif p.datos.maduracion and p.es_pronostico:
        aviso("datos.maduracion", "sólo se usa en regresión y clasificación")

    # Validación
    esperados = ("origen_movil",) if p.es_pronostico else ("fuera_de_tiempo", "por_entidad")
    if p.validacion.esquema not in esperados:
        error("validacion.esquema", f"para {p.caso.tipo} debe ser: {' o '.join(esperados)}")
    elif p.validacion.esquema == "por_entidad":
        aviso(
            "validacion.esquema",
            "separar por entidad no mide cómo envejece el modelo",
            "Úsalo sólo si hay un único corte de datos; con más cortes usa fuera_de_tiempo.",
        )
    for campo, minimo in (("horizonte", 1), ("cortes", 1), ("prueba", 1)):
        if getattr(p.validacion, campo) < minimo:
            error(f"validacion.{campo}", f"debe ser {minimo} o más")

    # Métrica y línea base
    metricas = METRICAS_POR_TIPO[p.caso.tipo]
    if p.metrica.principal not in metricas or p.metrica.principal == "sesgo":
        validas = [m for m in metricas if m != "sesgo"]
        error("metrica.principal", f"para {p.caso.tipo} debe ser una de: {', '.join(validas)}")
    for extra in p.metrica.secundarias:
        if extra not in metricas:
            error("metrica.secundarias", f"'{extra}' no aplica; hay: {', '.join(metricas)}")
    if p.metrica.aceptable is None:
        error(
            "metrica.aceptable",
            "falta el valor desde el que el resultado sirve para decidir",
            "Acuérdalo con quien usa el resultado, antes de entrenar.",
        )
    if p.metrica.alerta is None:
        aviso(
            "metrica.alerta",
            "falta el valor que dispara la alerta en producción",
            "Sin él, el monitoreo usa el valor aceptable.",
        )
    elif p.metrica.aceptable is not None and p.metrica.principal in metricas:
        menor_es_mejor = p.metrica.principal in _MENOR_ES_MEJOR
        al_reves = (
            p.metrica.alerta < p.metrica.aceptable
            if menor_es_mejor
            else p.metrica.alerta > p.metrica.aceptable
        )
        if al_reves:
            error(
                "metrica.alerta",
                "la alerta es más exigente que el valor aceptable",
                "La alerta debe estar en el mismo valor o en uno peor.",
            )
    if p.metrica.mejora_minima < 0:
        error("metrica.mejora_minima", "no puede ser negativa")
    bases = LINEAS_BASE_POR_TIPO[p.caso.tipo]
    if p.linea_base.metodo not in bases:
        error("linea_base.metodo", f"para {p.caso.tipo} debe ser una de: {', '.join(bases)}")
    if p.linea_base.metodo == "columna" and _vacio(p.linea_base.columna):
        error("linea_base.columna", "falta la columna con la estimación actual")
    if p.linea_base.metodo == "estacional" and not p.linea_base.periodo:
        error(
            "linea_base.periodo",
            "falta el ciclo estacional",
            "52 para semanas en un año, 12 para meses, 7 para días en una semana.",
        )

    # Modelo
    if not p.modelo.candidatos:
        error("modelo.candidatos", f"elige al menos uno de: {', '.join(CANDIDATOS)}")
    for candidato in p.modelo.candidatos:
        if candidato not in CANDIDATOS:
            error("modelo.candidatos", f"'{candidato}' no existe; hay: {', '.join(CANDIDATOS)}")
    if p.modelo.transformacion not in TRANSFORMACIONES:
        error("modelo.transformacion", f"debe ser una de: {', '.join(TRANSFORMACIONES)}")
    elif p.modelo.transformacion != "ninguna" and p.caso.tipo == "clasificacion":
        error("modelo.transformacion", "no aplica a clasificación")

    # SAS
    if not p.sas.conjuntos:
        error(
            "sas.conjuntos",
            "falta definir al menos un conjunto de programas SAS",
            "Ejemplo: historia: {carpeta: sas/historia, tabla: BASE}.",
        )
    for uso in ("entrenamiento", "prediccion"):
        nombre = getattr(p.sas, uso)
        if p.sas.conjuntos and nombre not in p.sas.conjuntos:
            error(f"sas.{uso}", f"el conjunto '{nombre}' no está en sas.conjuntos")
    if p.sas.historia < 1:
        error("sas.historia", "debe ser 1 o más períodos")
    if p.es_pronostico and p.validacion.horizonte >= 1 and p.sas.historia >= 1:
        paso = p.validacion.paso or p.validacion.horizonte
        necesarios = p.validacion.horizonte + paso * (p.validacion.cortes + p.validacion.prueba - 1)
        if p.linea_base.metodo == "estacional" and p.linea_base.periodo:
            necesarios += p.linea_base.periodo
        if p.sas.historia <= necesarios:
            error(
                "sas.historia",
                f"{p.sas.historia} períodos no alcanzan: la validación y la línea base "
                f"consumen {necesarios}",
                "Pide más historia, o baja validacion.cortes u horizonte.",
            )
    return h


_MENOR_ES_MEJOR = {"wape", "mae", "rmse", "mase", "mape", "brier", "logloss"}


def exigir_valido(p: Proyecto) -> None:
    """Detiene el proceso si ``proyecto.yaml`` tiene errores."""
    errores = [x for x in revisar(p) if x.gravedad == "error"]
    if errores:
        detalle = "\n".join(f"  - {x.donde}: {x.mensaje}" for x in errores)
        raise ErrorConfiguracion(
            f"{ARCHIVO} tiene {len(errores)} error(es):\n{detalle}",
            "Corrígelos y revisa con: mlsas caso",
        )
