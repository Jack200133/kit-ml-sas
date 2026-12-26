"""Gancho de seguridad: mira lo que un agente está por hacer y frena lo que no debe.

Claude Code, Codex y GitHub Copilot pueden llamar a un programa antes de usar una herramienta y
pasarle, por la entrada estándar, un JSON con lo que van a hacer. Aquí se lee y se contesta:

- Para permitir: código 0 y nada impreso.
- Para negar: un JSON en stdout, el motivo en stderr y código 2. Hacen falta las tres cosas,
  porque cada programa mira una distinta.

Es una ayuda contra descuidos, no una barrera de seguridad: un mismo comando se puede escribir de
muchas formas y aquí se reconocen las comunes. Lo que de verdad protege son los permisos de la
cuenta de SAS y la protección de la rama principal.

Ante una entrada que no entiende deja pasar y avisa: un gancho roto no debe detener el trabajo.
Sólo usa la biblioteca estándar, porque corre antes de cada herramienta y tiene que ser rápido.
"""

from __future__ import annotations

import glob
import json
import os
import posixpath
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

CODIGO_NEGAR = 2
VARIABLE_APROBACION = "MLSAS_APROBACION"

MOTIVOS = {
    "secretos": (
        "Eso mostraría contraseñas, y lo que se muestra aquí llega al modelo de lenguaje. Para "
        "saber qué variables existen, abre .env.example. Para probar la conexión, corre "
        "«mlsas diagnostico»: mlsas lee .env por su cuenta."
    ),
    "buscar_secretos": (
        "Esa búsqueda entra también en .env y mostraría contraseñas. Usa rg, que se lo salta, o "
        "agrega --exclude='.env*'."
    ),
    "escribir_secretos": (
        "Ese archivo guarda contraseñas y lo llena la persona en su editor. Si todavía no existe, "
        "copia .env.example con el nombre .env y dile qué variables faltan."
    ),
    "campeon": (
        "modelos/campeon* es el modelo en producción y no se edita a mano. Se cambia con "
        "«mlsas proponer VERSION» y la aprobación de una persona. Para deshacer un cambio, usa git."
    ),
    "crudo": (
        "datos/crudo guarda lo que bajó de SAS junto con su huella, y no se toca. Si un dato está "
        "mal, corrige el programa en sas/ y corre «mlsas extraer»; si hay que transformarlo, hazlo "
        "en src/variables.py. Si falta espacio, la persona decide qué cortes viejos borrar."
    ),
    "auto": (
        "catalogo/auto lo escribe «mlsas catalogo escanear» y se reemplaza en cada escaneo. Lo que "
        "sepas de una tabla va en su ficha, dentro de catalogo/tablas."
    ),
    "promover": (
        "Poner un modelo en producción lo decide una persona. Muéstrale el reporte y pídele que "
        "ejecute «mlsas promover» en su propia terminal. Si trabajan con GitHub, usa "
        "«mlsas proponer VERSION --pr» y que lo apruebe en el pull request."
    ),
    "rama_principal": (
        "Los cambios llegan a la rama principal por pull request, para que otra persona los vea. "
        "Sube una rama (git switch -c TEMA, git push -u origin TEMA) y abre el pull request. Si "
        "hay que subir directo, que lo haga la persona."
    ),
    "aprobar": (
        "Aprobar o unir un pull request le toca a una persona: así se revisan los cambios y así se "
        "aprueba un modelo. Pásale el enlace y dile qué mirar."
    ),
    "saspy": (
        "La sesión de SAS se abre con el kit: «mlsas sas probar», «mlsas sas tablas LIBRERIA», "
        "«mlsas catalogo perfil LIBRERIA.TABLA» o «mlsas extraer». Así se revisa que el programa "
        "sólo lea, la sesión se cierra siempre y no se imprimen filas."
    ),
}


@dataclass(frozen=True)
class Negacion:
    """Lo que se frena: el nombre de la regla y qué hacer en su lugar."""

    regla: str

    @property
    def motivo(self) -> str:
        return MOTIVOS[self.regla]


# --- qué es secreto y qué no se edita -------------------------------------------------------

_SECRETOS = frozenset(
    ".env .envrc .authinfo _authinfo authinfo .authinfo.gpg .netrc _netrc .pgpass pgpass.conf "
    ".git-credentials sascfg_personal.py".split()
)
_DE_EJEMPLO = re.compile(r"\.(example|ejemplo|sample|template|plantilla|dist|tpl)$")
_CLAVE_PRIVADA = re.compile(r"^id_(rsa|dsa|ecdsa|ed25519)$|\.(key|pem|pfx|p12|ppk)$")
_CERTIFICADO = re.compile(r"cert|crt|bundle|chain|public|(^|[-_.])ca([-_.]|$)")

# SAS_CLAVE_ARCHIVO dice dónde está la clave, no cuál es.
_VARIABLE = (
    r"(?:[A-Z0-9_]*_)?(?:CLAVE|PASSWORD|PASSWD|CONTRASENA|SECRETO?|TOKEN|WEBHOOK|API_?KEY|"
    r"ACCESS_KEY|PRIVATE_KEY)(?!_ARCHIVO|_FILE)(?:_[A-Z0-9_]*)?"
)
# ${VAR:+texto} sólo dice si existe. En minúsculas suele ser una variable del propio programa
# («for clave in ...»), no una del entorno.
_USA_VARIABLE = re.compile(
    rf"\$(?:{_VARIABLE}\b|\{{!?{_VARIABLE}\b(?!:?\+))"
    rf"|(?i:\$\{{?env:{_VARIABLE}\b|%{_VARIABLE}%)"
)
_ES_VARIABLE = re.compile(rf"^{_VARIABLE}$", re.I)
_MUESTRAS = ("SAS_CLAVE=x", "GITHUB_TOKEN=x", "CONNECT_API_KEY=x", "DB_PASSWORD=x", "MI_SECRETO=x")

_PROTEGIDAS = (
    ("campeon", re.compile(r"(^|/)modelos/campeon[^/]*(/|$)")),
    ("crudo", re.compile(r"(^|/)datos/crudo(/|$)")),
    ("auto", re.compile(r"(^|/)catalogo/auto(/|$)")),
)
_CONTENEDORAS = {"modelos": "campeon", "datos": "crudo", "catalogo": "auto"}
_ABRE_SAS = re.compile(r"\bSASsession\s*\(|SASObjectManager|\bSAS\.Workspace", re.I)
_DEL_KIT = re.compile(r"(^|/)mlsas/sas/[^/]+\.py$")


def es_secreto(ruta: str) -> bool:
    """¿El nombre es de un archivo con contraseñas o con una clave privada?"""
    nombre = re.split(r"[\\/]", ruta.strip("'\""))[-1].lower()
    # Con espacios en el nombre casi siempre es una frase: git commit -m "lee .env".
    if not nombre or re.search(r"\s", nombre) or _DE_EJEMPLO.search(nombre):
        return False
    if nombre in _SECRETOS or nombre.startswith(".env.") or nombre.endswith(".env"):
        return True
    return bool(_CLAVE_PRIVADA.search(nombre)) and not _CERTIFICADO.search(nombre)


def _nombra_secreto(palabras: list[str], carpeta: str) -> bool:
    """Como :func:`es_secreto`, con comodines (``.env*``) y prefijos (``HEAD:.env``, ``@.env``)."""
    for palabra in palabras:
        for ruta in (palabra, re.split(r"[=@:]", palabra)[-1]):
            if es_secreto(ruta):
                return True
            if re.search(r"[*?\[]", ruta) and "**" not in ruta:
                if any(es_secreto(x) for x in glob.glob(os.path.join(carpeta, ruta))):
                    return True
    return False


def _absoluta(ruta: str, carpeta: str) -> str:
    """Ruta completa con ``/`` y en minúsculas, para comparar igual en Windows y en Linux."""
    ruta, carpeta = ruta.strip("'\"").replace("\\", "/"), carpeta.replace("\\", "/")
    if not re.match(r"/|[A-Za-z]:|[~$%]", ruta):
        ruta = f"{carpeta.rstrip('/')}/{ruta}"
    return posixpath.normpath(ruta).lower()


def _raiz_proyecto(carpeta: str) -> str:
    actual = os.path.abspath(carpeta)
    while not os.path.isfile(os.path.join(actual, "proyecto.yaml")):
        superior = os.path.dirname(actual)
        if superior == actual:
            return carpeta
        actual = superior
    return actual


def protegida(ruta: str, carpeta: str, borra: bool = False) -> str | None:
    """Nombre de la regla si ``ruta`` no se edita a mano.

    Con ``borra`` cuenta también la carpeta que la contiene: ``rm -r datos`` se lleva
    ``datos/crudo``.
    """
    completa = _absoluta(ruta, carpeta)
    # Que el proyecto viva en D:/datos/crudo/x no vuelve intocables a todos sus archivos.
    raiz = _absoluta(".", _raiz_proyecto(carpeta)).rstrip("/")
    if completa == raiz or completa.startswith(raiz + "/"):
        completa = completa[len(raiz) + 1 :]
    if completa.endswith("/.gitkeep"):
        return None
    for regla, patron in _PROTEGIDAS:
        if patron.search(completa):
            return regla
    if borra:
        return _CONTENEDORAS.get(completa.removesuffix("/*").split("/")[-1])
    return None


# --- partir una línea de comandos -----------------------------------------------------------

_FIJO = "\0"  # un «$» que la consola no reemplaza, porque iba entre comillas simples
_INICIO = r"(?<![^\s;|&()])"  # donde empieza una palabra
_SUBORDEN = r"\$\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)"

_COMUN = rf"""
    (?P<blanco>[ \t\r]+)
  | (?P<linea>\n)
  | (?P<bloque>{_INICIO}@['"]\r?\n.*?\n['"]@)          # @' ... '@ de PowerShell
  | (?P<fija>'[^']*'?)
  | (?P<comentario>{_INICIO}\#[^\n]*)
  | (?P<redirige>(?:{_INICIO}[\d*]|&)?(?:<<<|<<-?|<(?!\()|>&[\d-]|>>|>[|&]?))
  | (?P<separa>&&|\|\||<\(|[|;&()]|{_INICIO}[{{}}](?=[\s;|)]|\Z))
"""
# La barra invertida sólo escapa ante un signo de la consola: en datos\crudo es parte de la ruta.
_BASH = re.compile(
    rf"""(?:{_COMUN}
  | (?P<doble>"(?:\\.|{_SUBORDEN}|[^"\\])*"?)
  | (?P<escape>\\[\s"'\\$`;&|<>(){{}}*?\#!~=\[\]])
  | (?P<tal_cual>{_SUBORDEN}|\$\{{[^}}]*\}}|`[^`]*`|[^\s"'`\\$<>|;&()@\#*{{}}\d]+|.))""",
    re.X | re.S,
)
_POWERSHELL = re.compile(
    rf"""(?:{_COMUN}
  | (?P<doble>"(?:`.|{_SUBORDEN}|[^"`])*"?)
  | (?P<escape>`.)
  | (?P<tal_cual>{_SUBORDEN}|\$\{{[^}}]*\}}|[^\s"'`$<>|;&()@\#*{{}}\d]+|.))""",
    re.X | re.S,
)


@dataclass
class Orden:
    """Una orden simple: un programa con sus argumentos."""

    palabras: list[str] = field(default_factory=list)  # tal cual; aquí los «$» fijos van marcados
    salidas: list[tuple[str, str]] = field(default_factory=list)  # (">" o ">>", archivo)
    fuente: str = ""  # el archivo de «< archivo»
    entrada: str = ""  # el texto de «<<FIN ... FIN»
    abre: str = ""  # el signo que la separa de la anterior
    previa: Orden | None = None  # la que le pasa datos con «|»
    siguiente: Orden | None = None  # la que recibe los suyos
    programa: str = ""
    args: list[str] = field(default_factory=list)
    por_xargs: bool = False


def _sin_escape(texto: str, signo: str) -> str:
    """Quita los escapes de un texto entre comillas dobles y marca los ``$`` que no cuentan."""
    patron = r"`(.)" if signo == "`" else r'\\(["\\$`\n])'
    return re.sub(patron, lambda m: {"$": _FIJO, "\n": ""}.get(m[1], m[1]), texto, flags=re.S)


def separar(texto: str, powershell: bool = False) -> list[Orden]:
    """Parte una línea en órdenes simples. Entiende lo común de bash, PowerShell y cmd."""
    ordenes, espera = [Orden()], ""
    trozos: list[str] | None = None
    documentos: list[tuple[Orden, str]] = []

    def cerrar_palabra() -> None:
        nonlocal trozos, espera
        if trozos is None:
            return
        palabra, orden, trozos = "".join(trozos), ordenes[-1], None
        if not espera:
            orden.palabras.append(palabra)
            return
        palabra = palabra.replace(_FIJO, "$")
        if espera == "<<<":
            orden.entrada = palabra
        elif espera.startswith("<<"):
            documentos.append((orden, palabra))
        elif espera == "<":
            orden.fuente = palabra
        else:
            orden.salidas.append((">>" if espera == ">>" else ">", palabra))
        espera = ""

    def cerrar_orden(signo: str) -> None:
        cerrar_palabra()
        actual = ordenes[-1]
        if not (actual.palabras or actual.salidas or actual.fuente):
            actual.abre = signo
            return
        ordenes.append(Orden(abre=signo))
        if signo == "|":
            actual.siguiente, ordenes[-1].previa = ordenes[-1], actual

    piezas, i = _POWERSHELL if powershell else _BASH, 0
    while i < len(texto):
        pieza = piezas.match(texto, i)
        assert pieza is not None  # la última alternativa acepta cualquier letra
        clase, valor, i = pieza.lastgroup, pieza.group(), pieza.end()
        if clase == "blanco":
            cerrar_palabra()
        elif clase == "linea":
            cerrar_palabra()
            for orden, fin in documentos:
                cuerpo = re.compile(rf"(.*?)^\s*{re.escape(fin)}\s*?$\n?", re.S | re.M)
                hallado = cuerpo.match(texto, i)
                orden.entrada = hallado[1] if hallado else texto[i:]
                i = hallado.end() if hallado else len(texto)
            documentos.clear()
            cerrar_orden("\n")
        elif clase == "redirige":
            cerrar_palabra()
            espera = valor.lstrip("0123456789*&")
            if re.fullmatch(r">&[\d-]", espera):  # 2>&1
                espera = ""
        elif clase == "separa":
            cerrar_orden(valor)
        elif clase != "comentario":
            if clase == "fija":
                valor = valor[1:].removesuffix("'").replace("$", _FIJO)
            elif clase == "doble":
                valor = _sin_escape(valor[1:].removesuffix('"'), "`" if powershell else "\\")
            elif clase == "escape":
                valor = {"$": _FIJO, "\n": ""}.get(valor[1], valor[1])
            elif clase == "bloque":
                valor = valor[2:-2].strip("\r\n")
            trozos = trozos if trozos is not None else []
            trozos.append(valor)
    cerrar_orden("")
    return [o for o in ordenes if o.palabras or o.salidas or o.fuente]


_ENVOLTURAS = frozenset(
    "if then else elif do while until ! time sudo nohup command exec builtin nice winpty call wsl "
    "uvx env xargs".split()
)
_CON_RUN = frozenset("uv poetry pipenv pdm hatch conda mamba micromamba".split())
_OPCION_CON_VALOR = frozenset(
    "-n -u -g -p --name --prefix --with --with-requirements --extra --group --python --env-file "
    "--directory --project --package --from -I -L -P -d -X -W".split()
)


def _nombre(palabra: str) -> str:
    """``C:\\Python\\python.exe`` → ``python``."""
    return re.sub(r"\.(exe|cmd|bat|com|ps1)$", "", re.split(r"[\\/]", palabra)[-1].lower())


def _saltar_opciones(palabras: list[str], i: int) -> int:
    while i < len(palabras) and re.match(r"-(?![cm]$|$)", palabras[i]):
        i += 2 if palabras[i] in _OPCION_CON_VALOR else 1
    return i


def _unir(palabras: list[str]) -> str:
    if len(palabras) == 1:
        return palabras[0]
    return " ".join(f'"{p}"' if re.search(r"\s", p) else p for p in palabras)


def preparar(orden: Orden) -> tuple[str, bool] | None:
    """Quita envolturas (``sudo``, ``uv run``...) y llena ``programa`` y ``args``.

    Si la orden abre otra consola (``bash -c "..."``) devuelve lo que se ejecuta dentro y si es
    PowerShell.
    """
    p, i, nombre = list(orden.palabras), 0, ""
    while i < len(p):
        nombre = _nombre(p[i])
        asigna = re.match(r"\w+\+?=|\$[\w:]+=(?=.)", p[i])
        if p[i].startswith("$") and p[i + 1 : i + 2] == ["="]:  # $x = Get-Content ...
            i += 2
        elif asigna and p[i].startswith("$"):
            p[i] = p[i][asigna.end() :]
        elif asigna:
            i += 1
        elif nombre == "timeout":
            i = _saltar_opciones(p, i + 1) + 1  # lo que sigue es cuánto esperar
        elif nombre in _ENVOLTURAS:
            orden.por_xargs |= nombre == "xargs"
            i = _saltar_opciones(p, i + 1)
        elif nombre in _CON_RUN and p[i + 1 : i + 2] == ["run"]:
            i = _saltar_opciones(p, i + 2)
            if p[i : i + 1] == ["-m"]:  # uv run -m modulo
                p.insert(i, "python")
        else:
            break
    if i >= len(p):
        orden.programa = nombre if nombre == "env" else ""
        return None
    orden.programa, *orden.args = (x.replace(_FIJO, "$") for x in p[i:])
    orden.programa, args = _nombre(orden.programa), orden.args
    if orden.programa in ("bash", "sh", "zsh", "dash", "ksh"):
        for k, a in enumerate(args):
            if re.match(r"-\w*c$", a):
                return _unir(args[k + 1 : k + 2]), False
        return (orden.entrada, False) if orden.entrada else None
    if orden.programa in ("cmd", "powershell", "pwsh"):
        es_cmd = orden.programa == "cmd"
        for k, a in enumerate(args):
            if re.match(r"/+[ck]$" if es_cmd else r"-c(om\w*)?$", a, re.I):
                return _unir(args[k + 1 :]), not es_cmd
    if orden.programa in ("eval", "iex", "invoke-expression"):
        return _unir(args), orden.programa != "eval"
    if re.fullmatch(r"(?:i?python|pythonw?)[\d.]*|py", orden.programa):
        orden.programa, orden.args = "python", args[_saltar_opciones(args, 0) :]
        if orden.args[:2] == ["-m", "mlsas"]:
            orden.programa, orden.args = "mlsas", orden.args[2:]
    return None


# --- reglas: secretos -----------------------------------------------------------------------

_MUESTRAN = frozenset(
    "cat bat batcat type get-content gc more less most head tail nl tac rev sort uniq cut paste "
    "column fold strings xxd od hexdump format-hex base64 awk gawk sed perl jq yq diff cmp comm fc "
    "compare-object dd tar zip 7z compress-archive gzip scp sftp rsync pbcopy clip xclip "
    "set-clipboard import-csv dotenv view envsubst".split()
)
_BUSCAN = frozenset("grep egrep fgrep rg ag ack findstr select-string sls".split())
_ESCRIBEN_TEXTO = frozenset("echo printf write-output write-host write write-information".split())
_COPIAN = frozenset("cp copy copy-item cpi xcopy robocopy install ln".split())
_MUEVEN = frozenset("mv move move-item mi".split())
_DESCARGAN = frozenset("curl wget invoke-webrequest iwr invoke-restmethod irm".split())
_GIT_MUESTRA = frozenset("add show diff cat-file blame archive".split())
_LECTURA_NET = re.compile(r"::(Read|Open)\w*$", re.I)  # [IO.File]::ReadAllText(".env")
_ENTORNO_NET = re.compile(r"::GetEnvironmentVariable$", re.I)


@dataclass
class _Contexto:
    carpeta: str
    entorno: Mapping[str, str]
    rama: str | None = None


def _rutas(args: list[str]) -> list[str]:
    """Argumentos que pueden ser archivos. ``--env-file`` se usa sin mostrar nada."""
    texto = [a for k, a in enumerate(args) if not k or args[k - 1] != "--env-file"]
    return [a for a in texto if a[:1] != "-" or "=" in a and not a.startswith("--env-file")]


def _opcion(orden: Orden, letras: str, *largas: str) -> bool:
    """¿Lleva alguna de estas opciones, sola o pegada a otras (``-rn``)?"""
    cortas = re.compile(rf"-\w*[{letras}]")
    return any(a.lower() in largas or a[:2] != "--" and cortas.match(a) for a in orden.args)


def _patron_y_archivos(orden: Orden) -> tuple[str, list[str]]:
    """En ``grep PATRON archivos`` separa el patrón, que también puede decir «.env»."""
    args = orden.args
    for k, a in enumerate(args):
        if a.lower() in ("-e", "--regexp", "-pattern"):
            return "".join(args[k + 1 : k + 2]), _rutas(args[:k] + args[k + 2 :])
    opcion = r"-|/\w\b" if orden.programa == "findstr" else "-"
    rutas = [a for a in args if not re.match(opcion, a)]
    return "".join(rutas[:1]), rutas[1:]


def _halla_variables(patron: str) -> bool:
    """¿Esa búsqueda encontraría un renglón como ``SAS_CLAVE=...``?"""
    try:
        return any(re.search(patron, m, re.I) for m in _MUESTRAS)
    except re.error:
        return any(patron.lower() in m.lower() for m in _MUESTRAS)


def _muestra_entorno(orden: Orden) -> bool:
    """``env``, ``set`` o ``dir env:`` enseñan todas las variables, también las secretas."""
    args, siguiente = orden.args, orden.siguiente
    pedidas = [a[4:].strip("\\/") for a in args if a.lower().startswith("env:")]
    if orden.programa == "printenv":
        pedidas = args or ["*"]
    elif orden.programa in ("env", "set", "export", "declare", "typeset"):
        pedidas = [] if args and args[0] not in ("-p", "-x") or args[1:] else ["*"]
    if any(_ES_VARIABLE.match(x) for x in pedidas):
        return True
    if not any(x in ("", "*") for x in pedidas):
        return False
    if siguiente is None:
        return True
    if siguiente.programa in _BUSCAN and not _opcion(siguiente, "v", "-notmatch"):
        return _halla_variables(_patron_y_archivos(siguiente)[0])
    solo_nombres = siguiente.programa == "cut" and re.search(r"-f\s?1\b", " ".join(siguiente.args))
    return siguiente.programa != "wc" and not solo_nombres


def _busca_en_secretos(orden: Orden, patron: str, archivos: list[str], ctx: _Contexto) -> bool:
    """``grep -r SAS_ .`` entra en ``.env``. ``rg`` no, porque respeta ``.gitignore``."""
    if orden.programa in ("rg", "ag", "ack") or not _halla_variables(patron):
        return False
    todo = " ".join([*(orden.previa.args if orden.previa else []), *orden.args]).lower()
    recursiva = "-recurse" in todo or _opcion(orden, "rR", "--recursive", "/s")
    if not recursiva or re.search(r"exclude|--include|-filter", todo):
        return False
    carpetas = [os.path.join(ctx.carpeta, x.rstrip("*") or ".") for x in archivos or ["."]]
    return any(es_secreto(x) for c in carpetas if os.path.isdir(c) for x in os.listdir(c))


def _regla_secretos(orden: Orden, ctx: _Contexto) -> str | None:
    programa, args, siguiente = orden.programa, orden.args, orden.siguiente

    def nombra(palabras: list[str]) -> str | None:
        return "secretos" if _nombra_secreto(palabras, ctx.carpeta) else None

    if _muestra_entorno(orden):
        return "secretos"
    if programa in _ESCRIBEN_TEXTO and _USA_VARIABLE.search(" ".join(orden.palabras)):
        recibe = " ".join(siguiente.args) if siguiente else ""
        return None if re.search(r"--password-stdin|^secret\b", recibe) else "secretos"
    # En PowerShell, escribir sólo $env:SAS_CLAVE la imprime; dentro de «if (...)», no.
    if len(orden.palabras) == 1 and orden.abre != "(" and _USA_VARIABLE.search(orden.palabras[0]):
        return None if "[bool]" in orden.palabras[0].lower() else "secretos"
    if orden.fuente and programa != "wc" and nombra([orden.fuente]):
        return "secretos"
    if programa in _BUSCAN:
        if _opcion(orden, "qcl", "--quiet", "--count", "--files-with-matches", "-quiet"):
            return None
        patron, archivos = _patron_y_archivos(orden)
        if _busca_en_secretos(orden, patron, archivos, ctx):
            return "buscar_secretos"
        return nombra(archivos)
    if programa == "sed" and _opcion(orden, "i", "--in-place"):
        return None  # no muestra, cambia
    if programa in _MUESTRAN:
        heredadas = orden.previa.args if orden.por_xargs and orden.previa else []
        return nombra(_rutas([*args, *heredadas]))
    if programa in _COPIAN | _MUEVEN:
        origenes, destino = _origen_y_destino(orden)
        return None if es_secreto(destino) else nombra(origenes)
    if programa == "git":
        accion, *resto = _sin_opciones_de_git(args, ctx)[1] or [""]
        muestra = accion in _GIT_MUESTRA or accion == "log" and "-p" in resto
        return nombra(_rutas(resto)) if muestra else None
    if programa == "gh" and args[:1] == ["gist"]:
        return nombra(_rutas(args))
    if programa in _DESCARGAN:
        return nombra([a for a in args if "@" in a])
    if programa == "find" and "-exec" in args and _MUESTRAN & set(args):
        return nombra(args)
    return None


# --- reglas: lo que no se edita a mano ------------------------------------------------------

_BORRAN = frozenset("rm del erase rmdir rd remove-item ri unlink shred truncate".split())
_REEMPLAZAN = frozenset(
    "set-content sc out-file clear-content clc tee tee-object touch new-item ni rename-item ren "
    "rni".split()
)


def _origen_y_destino(orden: Orden) -> tuple[list[str], str]:
    args = orden.args
    for k, a in enumerate(args):
        if a.lower() in ("-destination", "-t", "--target-directory"):
            return _rutas(args[:k] + args[k + 2 :]), "".join(args[k + 1 : k + 2])
    rutas = [a for a in args if not re.match(r"-|/[A-Za-z]$", a)]
    if orden.programa == "robocopy":
        return rutas[:1], "".join(rutas[1:2])
    return (rutas[:-1], rutas[-1]) if len(rutas) > 1 else (rutas, "")


def _cambios(orden: Orden) -> Iterator[tuple[str, str]]:
    """Archivos que la orden cambia, como ``(forma, ruta)``.

    Formas: ``agrega``, ``reemplaza``, ``copia`` (llega ahí desde otro archivo) y ``borra``.
    """
    for signo, ruta in orden.salidas:
        yield ("agrega" if signo == ">>" else "reemplaza"), ruta
    programa, rutas = orden.programa, _rutas(orden.args)
    if programa in _COPIAN | _MUEVEN:
        origenes, destino = _origen_y_destino(orden)
        yield "copia", destino
        if programa in _MUEVEN:
            yield from (("borra", x) for x in origenes)
    elif programa in _BORRAN:
        previa = orden.previa  # Get-ChildItem datos | Remove-Item; find datos | xargs rm
        while previa:
            rutas, previa = [*rutas, *_rutas(previa.args)], previa.previa
        yield from (("borra", x) for x in rutas)
    elif programa == "find" and ("-delete" in orden.args or _BORRAN & set(orden.args)):
        for ruta in orden.args:
            if ruta[:1] in ("-", "(", "!"):
                break
            yield "borra", ruta
    elif programa in ("rsync", "scp"):
        yield "copia", "".join(rutas[-1:])
    elif programa in _REEMPLAZAN and "directory" not in " ".join(orden.args).lower():
        yield from (("reemplaza", x) for x in rutas)
    elif programa in ("add-content", "ac"):
        yield from (("agrega", x) for x in rutas)
    elif programa in ("sed", "perl", "yq") and _opcion(orden, "i", "--in-place"):
        yield from (("reemplaza", x) for x in rutas)
    elif programa == "git" and orden.args[:1] == ["clean"] and _opcion(orden, "xX"):
        if not _opcion(orden, "n", "--dry-run"):
            yield "borra", "datos/crudo"  # -x borra también lo que git ignora


def _regla_cambios(orden: Orden, ctx: _Contexto) -> str | None:
    texto = " ".join([*orden.args, orden.entrada])
    for forma, ruta in _cambios(orden):
        regla = protegida(ruta, ctx.carpeta, borra=forma == "borra") if ruta else None
        if regla:
            return regla
        if es_secreto(ruta) and orden.programa != "touch":
            pone_clave = re.search(rf"\b{_VARIABLE}\s*=", texto)
            if forma == "reemplaza" or forma == "agrega" and pone_clave:
                return "escribir_secretos"
        if ruta.lower().endswith((".py", ".ipynb")) and _ABRE_SAS.search(texto):
            return "saspy"
    return None


# --- reglas: git ----------------------------------------------------------------------------


def _rama_actual(carpeta: str) -> str:
    """Nombre de la rama en uso, leído de ``.git/HEAD`` para no arrancar otro programa."""
    actual = os.path.abspath(carpeta)
    while True:
        punto = os.path.join(actual, ".git")
        try:
            if os.path.isfile(punto):  # en un worktree, .git dice dónde está lo demás
                with open(punto, encoding="utf-8") as archivo:
                    punto = os.path.join(actual, archivo.read().split(":", 1)[1].strip())
            with open(os.path.join(punto, "HEAD"), encoding="utf-8") as archivo:
                cabeza = archivo.read().strip()
            return cabeza.removeprefix("ref: refs/heads/") if cabeza.startswith("ref:") else ""
        except (OSError, IndexError):
            superior = os.path.dirname(actual)
            if superior == actual:
                return ""
            actual = superior


def _sin_opciones_de_git(args: list[str], ctx: _Contexto) -> tuple[str, list[str]]:
    """Quita las opciones que van antes del subcomando. Devuelve la carpeta y el resto."""
    carpeta, i = ctx.carpeta, 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C":
            carpeta = os.path.join(carpeta, "".join(args[i + 1 : i + 2]))
        i += 2 if args[i] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    return carpeta, args[i:]


def _regla_git(orden: Orden, ctx: _Contexto) -> str | None:
    if orden.programa != "git":
        return None
    carpeta, resto = _sin_opciones_de_git(orden.args, ctx)
    accion, opciones = "".join(resto[:1]), {a for a in resto[1:] if a.startswith("-")}
    nombres = [a for a in resto[1:] if not a.startswith("-")]
    if accion in ("switch", "checkout") and "--" not in resto and nombres:
        crea = {"-b", "-B", "-c", "-C", "--create", "--force-create"} & opciones
        if crea or not os.path.exists(os.path.join(carpeta, nombres[0])):
            ctx.rama = nombres[0]
    if accion != "push" or {"--dry-run", "-n", "-h", "--help"} & opciones:
        return None
    if {"--all", "--mirror", "--branches"} & opciones:
        return "rama_principal"
    actual = ctx.rama if ctx.rama is not None else _rama_actual(carpeta)
    referencias = nombres[1:]  # el primero es el servidor: origin
    if not referencias and "--tags" not in opciones:
        referencias = [actual]
    for referencia in referencias:
        destino = referencia.lstrip("+").split(":")[-1].removeprefix("refs/heads/")
        if (actual if destino in ("HEAD", "@") else destino) in ("main", "master", "*"):
            return "rama_principal"
    return None


# --- reglas: mlsas promover y código de Python ----------------------------------------------


def _regla_github(orden: Orden, ctx: _Contexto) -> str | None:
    """Aprobar o unir un pull request es la decisión que el kit deja a una persona."""
    args = orden.args
    if orden.programa != "gh" or {"-h", "--help"} & set(args):
        return None
    aprueba = args[:2] == ["pr", "review"] and {"-a", "--approve"} & set(args)
    return "aprobar" if aprueba or args[:2] == ["pr", "merge"] else None


def _regla_promover(orden: Orden, ctx: _Contexto) -> str | None:
    """Pasa sólo si la persona dejó escrita la versión antes de abrir el agente.

    Se lee del entorno del gancho, que es el de quien abrió el agente. Un comando no puede
    cambiarlo: ``MLSAS_APROBACION=x mlsas promover x`` sólo cambia el entorno de ese comando.
    """
    args = orden.args
    if orden.programa != "mlsas" or args[:1] != ["promover"] or {"-h", "--help"} & set(args):
        return None
    con_valor = ("--aprobado-por", "--motivo", "--proyecto")
    sueltas = [a for k, a in enumerate(args) if a[:1] != "-" and args[k - 1] not in con_valor]
    pedida = "regresar" if "--regresar" in args else "".join(sueltas[1:2])
    aprobada = ctx.entorno.get(VARIABLE_APROBACION, "").strip()
    return None if aprobada and aprobada == pedida else "promover"


_TOPE_PROGRAMA = 300_000
_PROMUEVE = re.compile(r"\bpromocion\s*\.\s*(?:promover|regresar)\s*\(")
_LEE_VARIABLE = re.compile(
    r"(?<!bool\()(?<!bool\(os\.)\b(?:environ\s*\[|environ\.get\(|getenv\()"
    rf"\s*['\"]{_VARIABLE}['\"]|print\(\W*(?:dict\()?\W*(?:os\.)?environ\W*\)",
    re.I,
)
_ABRE_ARCHIVO = re.compile(r"\bopen\(|read_text|read_bytes|readlines|dotenv_values")
_CADENA = r"""[rf]?(?:'([^'\n]+)'|"([^"\n]+)")"""
_ESCRIBE_ARCHIVO = re.compile(
    rf"(?:\.to_\w+|\bdump|rmtree|\bremove|\bunlink|\brename|os\.replace|\bmove)\(\s*"
    rf"(?:[\w.]+\s*,\s*)?(?:Path\(\s*)?{_CADENA}"
    rf"|\bopen\(\s*{_CADENA}\s*,\s*(?:mode\s*=\s*)?['\"][wax]"
    rf"|Path\(\s*{_CADENA}\s*\)\s*\.(?:write_|unlink|rename|replace|rmdir)"
)


def _codigo_de(orden: Orden, ctx: _Contexto) -> tuple[str, bool]:
    """Código que ejecuta ``python`` y si está a la vista (``-c`` o la entrada estándar)."""
    primero, resto = "".join(orden.args[:1]), orden.args[1:]
    if primero in ("", "-"):
        previa = orden.previa
        return orden.entrada or (" ".join([*previa.args, previa.entrada]) if previa else ""), True
    if primero == "-c":
        return "".join(resto[:1]), True
    try:
        ruta = os.path.join(ctx.carpeta, primero)
        if not _DEL_KIT.search(_absoluta(ruta, "")) and os.path.getsize(ruta) <= _TOPE_PROGRAMA:
            with open(ruta, encoding="utf-8", errors="replace") as archivo:
                return archivo.read(), False
    except OSError:
        pass
    return "", False


def _regla_codigo(orden: Orden, ctx: _Contexto) -> str | None:
    if orden.programa == "new-object" and _ABRE_SAS.search(" ".join(orden.args)):
        return "saspy"
    if orden.programa != "python":
        return None
    codigo, a_la_vista = _codigo_de(orden, ctx)
    if _ABRE_SAS.search(codigo):
        return "saspy"
    if _PROMUEVE.search(codigo):
        return "promover"
    if not a_la_vista:
        return None
    if re.search("print|write", codigo) and _LEE_VARIABLE.search(codigo):
        return "secretos"
    literales = ["".join(x) for x in re.findall(_CADENA, codigo)]
    if _ABRE_ARCHIVO.search(codigo) and any(es_secreto(x) for x in literales):
        return "secretos"
    rutas = ["".join(filter(None, m.groups())) for m in _ESCRIBE_ARCHIVO.finditer(codigo)]
    return next(filter(None, (protegida(x, ctx.carpeta) for x in rutas)), None)


# --- revisar un comando, un archivo o un parche ---------------------------------------------

_REGLAS = (
    _regla_secretos,
    _regla_cambios,
    _regla_git,
    _regla_github,
    _regla_promover,
    _regla_codigo,
)
_ANIDADA = re.compile(rf"{_SUBORDEN}|`[^`]*`")


def _revisar_texto(texto: str, ctx: _Contexto, powershell: bool, nivel: int = 0) -> str | None:
    if nivel > 5:
        return None
    ordenes = separar(texto, powershell)
    otras_consolas = [preparar(o) for o in ordenes]
    anterior = ""
    for orden, otra in zip(ordenes, otras_consolas, strict=True):
        dentro = [
            (m.strip("$()`"), powershell) for p in orden.palabras for m in _ANIDADA.findall(p)
        ]
        for codigo, es_powershell in [*dentro, *([otra] if otra else [])]:
            regla = _revisar_texto(codigo, ctx, es_powershell, nivel + 1)
            if regla:
                return regla
        if orden.abre == "(" and _LECTURA_NET.search(anterior) and es_secreto(orden.programa):
            return "secretos"
        if orden.abre == "(" and _ENTORNO_NET.search(anterior):
            if _ES_VARIABLE.match("".join(orden.palabras[:1])):
                return "secretos"
        if orden.programa in ("cd", "chdir", "pushd", "set-location", "sl") and orden.args:
            ctx.carpeta = os.path.normpath(os.path.join(ctx.carpeta, orden.args[-1]))
        elif otra is None:
            regla = next(filter(None, (r(orden, ctx) for r in _REGLAS)), None)
            if regla:
                return regla
        anterior = "".join(orden.palabras[-1:])
    return None


def revisar_comando(
    comando: str,
    carpeta: str | None = None,
    entorno: Mapping[str, str] | None = None,
    powershell: bool = False,
) -> Negacion | None:
    """Revisa una línea de comandos. ``None`` significa que puede seguir."""
    ctx = _Contexto(carpeta or os.getcwd(), os.environ if entorno is None else entorno)
    regla = _revisar_texto(comando, ctx, powershell)
    return Negacion(regla) if regla else None


def revisar_archivo(
    ruta: str, carpeta: str | None = None, escribe: bool = False, contenido: str = ""
) -> Negacion | None:
    """Revisa si se puede leer un archivo, o escribirlo con ``contenido``."""
    carpeta = carpeta or os.getcwd()
    if es_secreto(ruta):
        return Negacion("escribir_secretos" if escribe else "secretos")
    if not escribe:
        return None
    regla = protegida(ruta, carpeta)
    es_programa = ruta.lower().endswith((".py", ".ipynb"))
    if not regla and es_programa and not _DEL_KIT.search(_absoluta(ruta, carpeta)):
        regla = "saspy" if _ABRE_SAS.search(contenido) else None
    return Negacion(regla) if regla else None


def revisar_parche(parche: str, carpeta: str | None = None) -> Negacion | None:
    """Revisa cada archivo de un parche ``*** Begin Patch``."""
    partes = re.split(r"(?m)^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+?)\s*$", parche)
    for ruta, cambios in zip(partes[1::2], partes[2::2], strict=True):
        nuevas = "\n".join(x[1:] for x in cambios.splitlines() if x.startswith("+"))
        negacion = revisar_archivo(ruta, carpeta, True, nuevas)
        if negacion:
            return negacion
    return None


# --- el evento ------------------------------------------------------------------------------

_CONSOLAS = frozenset(
    "bash powershell pwsh shell local_shell exec_command run_in_terminal run_shell_command monitor "
    "write_bash write_powershell write_stdin".split()
)
_ESCRIBEN = frozenset(
    "edit write multiedit notebookedit create str_replace_editor str_replace_based_edit_tool "
    "create_file edit_file write_file insert_edit_into_file replace_string_in_file "
    "multi_replace_string_in_file edit_notebook_file apply_patch".split()
)
_SOLO_NOMBRES = frozenset("glob ls list_dir list_directory file_search".split())
_CLAVES_RUTA = "file_path filePath path notebook_path notebookPath filename file".split()
_CLAVES_TEXTO = "content file_text new_string new_str new_source newString insert_text code".split()


def _juntar(entrada: Any, claves: list[str]) -> list[str]:
    """Textos que hay bajo ``claves``, también dentro de listas como ``edits`` o ``paths``."""
    if isinstance(entrada, str):
        return [entrada]
    if not isinstance(entrada, Mapping):
        return []
    hallados = [entrada[c] for c in claves if isinstance(entrada.get(c), str)]
    for varias in ("edits", "paths", "files"):
        lista = entrada.get(varias)
        for x in lista if isinstance(lista, list) else []:
            hallados += _juntar(x, claves)
    return hallados


def decidir(evento: Mapping[str, Any], entorno: Mapping[str, str] | None = None) -> Negacion | None:
    """Decide sobre el evento de Claude Code, de Codex o de Copilot. ``None`` es permitir."""
    completo = str(evento.get("tool_name") or evento.get("toolName") or "")
    nombre = re.split(r"[.:/]|__", completo)[-1].lower()
    entrada = evento.get("tool_input") or evento.get("toolArgs")
    carpeta = str(evento.get("cwd") or os.getcwd())
    if isinstance(entrada, str):  # Copilot manda a veces el JSON como texto, o el parche solo
        try:
            leida = json.loads(entrada)
        except ValueError:
            leida = None
        entrada = leida if isinstance(leida, dict) else {"command": entrada}
    if not isinstance(entrada, Mapping):
        return None

    comando = next((entrada[c] for c in ("command", "cmd", "input", "patch") if entrada.get(c)), "")
    if isinstance(comando, list):
        comando = _unir([str(x) for x in comando])
    rutas = _juntar(entrada, _CLAVES_RUTA)
    # En str_replace_editor, «command» es la acción (view, create...), no una línea de consola.
    if isinstance(comando, str) and comando and (nombre in _CONSOLAS or not rutas):
        if "*** Begin Patch" in comando:
            return revisar_parche(comando, carpeta)
        return revisar_comando(comando, carpeta, entorno, nombre in ("powershell", "pwsh"))
    if nombre in _SOLO_NOMBRES or entrada.get("output_mode") in ("files_with_matches", "count"):
        return None
    if es_secreto(str(entrada.get("glob") or "").rstrip("*")):
        return Negacion("secretos")
    escribe = nombre in _ESCRIBEN and comando != "view"
    texto = "\n".join(_juntar(entrada, _CLAVES_TEXTO)) if escribe else ""
    return next(filter(None, (revisar_archivo(r, carpeta, escribe, texto) for r in rutas)), None)


def responder(crudo: bytes, entorno: Mapping[str, str] | None = None) -> tuple[int, str, str]:
    """Contesta al agente. Devuelve el código de salida, lo de stdout y lo de stderr."""
    try:
        codificacion = "utf-16" if crudo[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        evento = json.loads(crudo.decode(codificacion, errors="replace"))
        if not isinstance(evento, dict):
            raise ValueError("se esperaba un objeto JSON")
        negacion = decidir(evento, entorno)
    except Exception as error:
        aviso = f"mlsas gancho: no entendí la entrada ({type(error).__name__}); se deja pasar."
        return 0, "", aviso
    if negacion is None:
        return 0, "", ""
    motivo = f"mlsas gancho: {negacion.motivo}"
    # Sin acentos en el JSON: así llega bien aunque la consola no use UTF-8.
    respuesta = json.dumps({"permissionDecision": "deny", "permissionDecisionReason": motivo})
    return CODIGO_NEGAR, respuesta, motivo
