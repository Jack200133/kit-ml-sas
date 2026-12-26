"""Avisos contra un canal de chat y un servidor de correo locales."""

from __future__ import annotations

import email
import email.policy
import http.client
import http.server
import json
import os
import smtplib
import socketserver
import threading

import pytest

from mlsas import notificar

SECRETO = "T0/B0/SECRETO"
TEXTO = "# caso\n\n**Sin novedades.**\n\n- Predicción: 10 casos\n- uno\n\n| a | b |\n|---|---|"


@pytest.fixture(autouse=True)
def limpio(monkeypatch):
    for variable in list(os.environ):
        if variable.startswith(("AVISO_", "SMTP_")):
            monkeypatch.delenv(variable)
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setattr(notificar, "_ESPERA", 0.5)


def _servir(servidor):
    threading.Thread(target=servidor.serve_forever, args=(0.02,), daemon=True).start()
    return servidor


@pytest.fixture
def chat(monkeypatch):
    """Canal local que anota lo que recibe; ``chat.codigo`` es lo que contesta."""

    class Canal(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
            self.server.recibidos.append(json.loads(cuerpo))
            self.send_response(self.server.codigo)
            self.send_header("Location", "/entrar")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):  # la página de entrada a la que manda una redirección
            self.send_error(200)

        def log_message(self, *_):
            pass

    class SinCifrar(http.client.HTTPConnection):
        """Ocupa el lugar de HTTPS: un certificado de prueba vencería algún día."""

        def __init__(self, host, context=None, check_hostname=None, **opciones):
            super().__init__(host, **opciones)

    monkeypatch.setattr(http.client, "HTTPSConnection", SinCifrar)
    servidor = _servir(http.server.ThreadingHTTPServer(("127.0.0.1", 0), Canal))
    servidor.recibidos, servidor.codigo = [], 200
    monkeypatch.setenv("AVISO_WEBHOOK", f"https://127.0.0.1:{servidor.server_port}/{SECRETO}")
    yield servidor
    servidor.shutdown()
    servidor.server_close()


@pytest.fixture
def correo(monkeypatch):
    """Servidor de correo mínimo, sin cifrado. ``correo.mudo`` lo deja sin contestar."""

    class Buzon(socketserver.StreamRequestHandler):
        def decir(self, texto):
            self.wfile.write(texto.encode() + b"\r\n")

        def handle(self):
            s = self.server
            if s.mudo:
                s.fin.wait(5)
                return
            self.decir("220 listo")
            while linea := self.rfile.readline():
                orden = linea.decode().strip()
                s.ordenes.append(orden)
                verbo = orden[:4].upper()
                if verbo == "EHLO":
                    self.decir("250-prueba")
                    self.decir("250 AUTH PLAIN LOGIN")
                elif verbo == "RCPT" and "malo" in orden:
                    self.decir("550 no existe")
                elif verbo == "DATA":
                    self.decir("354 adelante")
                    partes = []
                    while (renglon := self.rfile.readline()) != b".\r\n":
                        partes.append(renglon[1:] if renglon[:2] == b".." else renglon)
                    s.mensajes.append(
                        email.message_from_bytes(b"".join(partes), policy=email.policy.default)
                    )
                    self.decir("250 recibido")
                elif verbo == "QUIT":
                    self.decir("221 adiós")
                    return
                else:
                    self.decir("250 bien")

    class Servidor(socketserver.ThreadingTCPServer):
        daemon_threads = True

    servidor = _servir(Servidor(("127.0.0.1", 0), Buzon))
    servidor.mensajes, servidor.ordenes = [], []
    servidor.mudo, servidor.fin = False, threading.Event()
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SMTP_PUERTO", str(servidor.server_address[1]))
    monkeypatch.setenv("SMTP_DE", "modelo@ejemplo.com")
    monkeypatch.setenv("AVISO_CORREO", "ana@ejemplo.com; luis@ejemplo.com")
    yield servidor
    servidor.fin.set()
    servidor.shutdown()
    servidor.server_close()


# --- cuándo se envía ------------------------------------------------------------------------


def test_sin_configurar_no_envia():
    assert notificar.enviar("t", "x", alerta=True) == [] and not notificar.configurado()


def test_solo_alertas(chat, monkeypatch):
    monkeypatch.setenv("AVISO_CUANDO", "alerta")
    assert notificar.enviar("t", TEXTO, alerta=False) == [] and chat.recibidos == []
    assert notificar.enviar("t", TEXTO, alerta=True) == [] and len(chat.recibidos) == 1


# --- chat -----------------------------------------------------------------------------------


def test_llega_al_canal(chat):
    assert notificar.enviar("caso:\ncorte", TEXTO, alerta=True) == []
    [recibido] = chat.recibidos
    assert recibido["titulo"] == "caso: corte" and recibido["alerta"] is True
    assert "Predicción" in recibido["text"]


def test_formato_de_slack():
    texto = "**Ojo** <!channel> A&B\n| a |\n- uno"
    cuerpo = notificar.cuerpo_webhook("https://hooks.slack.com/services/x", "caso", texto, True)
    assert cuerpo == {"text": "*ALERTA: caso*\n*Ojo* &lt;!channel&gt; A&amp;B\n- uno"}


@pytest.mark.parametrize(
    "servidor",
    ["prod-01.westus.logic.azure.com:443", "x.environment.api.powerplatform.com"],
)
def test_formato_de_teams(servidor):
    cuerpo = notificar.cuerpo_webhook(f"https://{servidor}/w?sig=x", "caso", TEXTO, False)
    [adjunto] = cuerpo["attachments"]
    assert cuerpo["type"] == "message"
    assert adjunto["contentType"] == "application/vnd.microsoft.card.adaptive"
    titulo, texto = (x["text"] for x in adjunto["content"]["body"])
    assert titulo == "caso" and texto.startswith("**Sin novedades.**")
    assert "|" not in texto and "# " not in texto


def test_un_mensaje_largo_se_recorta_entre_renglones():
    largo = "\n".join(f"- ALERTA: columna_{i:04d} cambió" for i in range(3000))
    for servidor in ("hooks.slack.com", "x.logic.azure.com", "ejemplo.com"):
        cuerpo = notificar.cuerpo_webhook(f"https://{servidor}/x", "caso", largo, True)
        assert len(json.dumps(cuerpo)) < 8000 and "(Mensaje recortado.)" in json.dumps(cuerpo)
        assert all(x.endswith("cambió") for x in _textos(cuerpo).splitlines() if x.startswith("- "))


def _textos(cuerpo: dict) -> str:
    if "text" in cuerpo:
        return cuerpo["text"]
    return cuerpo["attachments"][0]["content"]["body"][1]["text"]


def test_el_canal_rechaza(chat):
    for codigo in (400, 404, 500):
        chat.codigo = codigo
        [problema] = notificar.enviar("t", "x", False)
        assert str(codigo) in problema and "SECRETO" not in problema


def test_una_redireccion_no_cuenta_como_enviado(chat):
    chat.codigo = 302
    [problema] = notificar.enviar("t", "x", False)
    assert "302" in problema


@pytest.mark.parametrize(
    "direccion",
    [
        f"http://hooks.slack.com/services/{SECRETO}",
        f"https://hooks.slack.com/services/{SECRETO} RETO",
        f"https://hooks.slack.com/services/{SECRETO}ñ",
        f"https://[::1/{SECRETO}",
        f"https:///{SECRETO}",
        f"https://127.0.0.1:abc/{SECRETO}",
        f"https://127.0.0.1:99999/{SECRETO}",
        f"https://127.0.0.1:1/{SECRETO}",
        f"https://ñandú..ejemplo/{SECRETO}",
        SECRETO,
    ],
)
def test_una_direccion_mala_no_revienta_ni_se_muestra(monkeypatch, direccion):
    monkeypatch.setenv("AVISO_WEBHOOK", direccion)
    [problema] = notificar.enviar("t", "x", False)
    assert "SECRETO" not in problema and "hooks.slack" not in problema


# --- correo ---------------------------------------------------------------------------------


def test_llega_el_correo(correo, tmp_path):
    reporte = tmp_path / "reporte.html"
    reporte.write_text("<p>Predicción</p>", encoding="utf-8")
    adjuntos = [reporte, tmp_path / "no-existe.html"]
    assert notificar.enviar("caso: corte\nBcc: otro@ejemplo.com", TEXTO, True, adjuntos) == []
    [m] = correo.mensajes
    assert m["Subject"] == "[ALERTA] caso: corte Bcc: otro@ejemplo.com" and m["Bcc"] is None
    assert m["From"] == "modelo@ejemplo.com"
    cuerpo = m.get_body().get_content()
    assert "Predicción: 10 casos" in cuerpo and "**" not in cuerpo
    [adjunto] = m.iter_attachments()
    assert adjunto.get_filename() == "reporte.html" and "Predicción" in adjunto.get_content()
    destinos = [x for x in correo.ordenes if x.upper().startswith("RCPT")]
    assert len(destinos) == 2


def test_la_clave_no_viaja_sin_cifrar(correo, monkeypatch):
    monkeypatch.setenv("SMTP_USUARIO", "modelo")
    monkeypatch.setenv("SMTP_CLAVE", "Clave-Muy-Secreta")
    [problema] = notificar.enviar("t", "x", False)
    assert "no cifra" in problema and "Secreta" not in problema
    assert correo.mensajes == [] and not any("AUTH" in x.upper() for x in correo.ordenes)


@pytest.mark.parametrize("puerto", [587, 465])
def test_la_clave_va_despues_de_cifrar(monkeypatch, puerto):
    """587 empieza sin cifrar y cambia con STARTTLS; 465 cifra desde el principio."""
    pasos = []

    class Falso(smtplib.SMTP):
        def __init__(self, servidor, puerto, **_):
            pasos.append(type(self).__name__)

        def __exit__(self, *_):
            pass

        def ehlo(self):
            pass

        def has_extn(self, nombre):
            return nombre == "starttls"

        def starttls(self, context):
            pasos.append(f"starttls {context.check_hostname}")

        def login(self, usuario, clave):
            pasos.append("clave")

        def send_message(self, *_, **__):
            pasos.append("mensaje")

    class FalsoSSL(Falso):
        pass

    monkeypatch.setattr(smtplib, "SMTP", Falso)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FalsoSSL)
    for nombre, valor in (
        ("AVISO_CORREO", "ana@ejemplo.com"),
        ("SMTP_HOST", "correo.ejemplo.com"),
        ("SMTP_PUERTO", str(puerto)),
        ("SMTP_USUARIO", "modelo"),
        ("SMTP_CLAVE", "x"),
    ):
        monkeypatch.setenv(nombre, valor)
    assert notificar.enviar("t", "x", False) == []
    cifrar = ["Falso", "starttls True"] if puerto == 587 else ["FalsoSSL"]
    assert pasos == [*cifrar, "clave", "mensaje"]


def test_una_direccion_rechazada_se_dice(correo, monkeypatch):
    monkeypatch.setenv("AVISO_CORREO", "ana@ejemplo.com,malo@ejemplo.com")
    [problema] = notificar.enviar("t", "x", False)
    assert "rechazó 1 de 2" in problema and len(correo.mensajes) == 1


def test_servidor_que_no_contesta(correo):
    correo.mudo = True
    [problema] = notificar.enviar("t", "x", False)
    assert "No se pudo enviar el correo" in problema


@pytest.mark.parametrize(
    "variables, esperado",
    [
        ({"SMTP_HOST": ""}, "falta SMTP_HOST"),
        ({"SMTP_PUERTO": "abc"}, "debe ser un número"),
        ({"SMTP_PUERTO": "1"}, "No se pudo enviar"),
        ({"SMTP_PUERTO": "99999"}, "No se pudo enviar"),
        ({"SMTP_HOST": "ñandú..ejemplo"}, "No se pudo enviar"),
        ({"AVISO_CORREO": " , "}, "ninguna dirección"),
        ({"SMTP_DE": "a@b.com\nBcc: c@d.com"}, "mal escrita"),
    ],
)
def test_correo_mal_configurado(correo, monkeypatch, variables, esperado):
    for nombre, valor in variables.items():
        monkeypatch.setenv(nombre, valor)
    [problema] = notificar.enviar("t", "x", False)
    assert esperado in problema and correo.mensajes == []


def test_un_destino_que_falla_no_impide_el_otro(chat, correo):
    chat.codigo = 500
    assert len(notificar.enviar("t", TEXTO, False)) == 1 and len(correo.mensajes) == 1
