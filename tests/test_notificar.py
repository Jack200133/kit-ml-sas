"""Avisos contra un canal de chat y un servidor de correo locales."""

from __future__ import annotations

import email
import email.policy
import http.client
import http.server
import io
import json
import os
import smtplib
import socketserver
import ssl
import threading
import urllib.request

import pytest

from mlsas import diagnostico, notificar
from mlsas.cli import principal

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
                elif verbo == "AUTH" and s.clave_mala:
                    self.decir("535 clave mala")
                elif verbo == "QUIT":
                    self.decir("221 adiós")
                    return
                else:
                    self.decir("250 bien")

    class Servidor(socketserver.ThreadingTCPServer):
        daemon_threads = True

    servidor = _servir(Servidor(("127.0.0.1", 0), Buzon))
    servidor.mensajes, servidor.ordenes = [], []
    servidor.mudo, servidor.clave_mala, servidor.fin = False, False, threading.Event()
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

        esmtp_features = {"auth": " CRAM-MD5 PLAIN LOGIN"}

        def login(self, usuario, clave):
            pasos.append(f"clave {self.esmtp_features['auth']}")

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
    assert pasos == [*cifrar, "clave PLAIN", "mensaje"]


def test_una_clave_mala_se_prueba_una_sola_vez(correo, monkeypatch):
    """Dos intentos por corrida bloquean la cuenta en la mitad de las corridas."""
    correo.clave_mala = True
    # El servidor de prueba no cifra: se hace pasar por uno que sí, sin tocar lo que viaja.
    monkeypatch.setattr(smtplib.SMTP, "has_extn", lambda *_: True)
    monkeypatch.setattr(smtplib.SMTP, "starttls", lambda *_, **__: None)
    monkeypatch.setenv("SMTP_USUARIO", "modelo")
    monkeypatch.setenv("SMTP_CLAVE", "mala")
    [problema] = notificar.enviar("t", "x", False)
    assert "SMTPAuthenticationError" in problema
    assert len([x for x in correo.ordenes if x.startswith("AUTH")]) == 1


@pytest.mark.parametrize("variable", ["SMTP_USUARIO", "SMTP_CLAVE"])
def test_una_clave_con_enie_se_dice_antes_de_conectar(correo, monkeypatch, variable):
    monkeypatch.setenv("SMTP_USUARIO", "modelo")
    monkeypatch.setenv(variable, "Contraseña1")
    [h] = notificar.probar("caso")
    assert "una ñ o un acento" in h.mensaje and "Contraseña1" not in str(h)
    assert correo.ordenes == []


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


# --- mlsas diagnostico --aviso --------------------------------------------------------------


@pytest.fixture
def proyecto(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MLSAS_PROYECTO", raising=False)
    monkeypatch.setattr(diagnostico, "revisar", None)  # si tocara SAS o lo demás, fallaría
    (tmp_path / "proyecto.yaml").write_text("caso:\n  nombre: ventas\n", encoding="utf-8")
    return tmp_path


def test_prueba_solo_el_aviso(chat, correo, proyecto, monkeypatch, capsys):
    monkeypatch.setenv("AVISO_CUANDO", "alerta")
    assert principal(["diagnostico", "--aviso"]) == 0
    texto = "".join(capsys.readouterr())
    assert "[OK] chat: salió por AVISO_WEBHOOK (como texto simple" in texto
    assert "[OK] correo: salió por SMTP_HOST (direcciones de AVISO_CORREO: 2)" in texto
    assert "está en alerta" in texto and "Confirma que llegó" in texto
    assert not [x for x in ("SECRETO", "ejemplo.com", "127.0.0.1") if x in texto]
    [recibido], [m] = chat.recibidos, correo.mensajes
    assert recibido["titulo"] == m["Subject"] == "ventas: aviso de prueba"
    assert recibido["alerta"] is False


def test_si_un_aviso_no_sale_lo_dice(chat, correo, proyecto, capsys):
    chat.codigo = 404
    assert principal(["diagnostico", "--aviso", "--json"]) == 2
    datos = json.loads(capsys.readouterr().out)
    malo, bueno = datos["hallazgos"]
    assert (datos["codigo"], malo["gravedad"], bueno["gravedad"]) == (2, "error", "ok")
    assert "404" in malo["mensaje"] and "crea otra dirección" in malo["que_hacer"]
    assert len(correo.mensajes) == 1


def test_sin_a_quien_avisar_no_hay_prueba(proyecto, capsys):
    assert principal(["diagnostico", "--aviso"]) == 2
    texto = capsys.readouterr().out
    assert "AVISO_WEBHOOK y AVISO_CORREO están vacíos" in texto and "Qué hacer: Llena" in texto


def test_prueba_el_aviso_aunque_proyecto_yaml_este_roto(correo, proyecto, monkeypatch):
    monkeypatch.setenv("AVISO_CORREO", "")
    (proyecto / ".env").write_text("AVISO_CORREO=eva@ejemplo.com\n", encoding="utf-8")
    (proyecto / "proyecto.yaml").write_text("caso: [", encoding="utf-8")
    assert principal(["diagnostico", "--aviso"]) == 0
    [m] = correo.mensajes
    assert m["To"] == "eva@ejemplo.com" and m["Subject"] == "mlsas: aviso de prueba"


@pytest.mark.parametrize(
    "servidor, servicio", [("hooks.slack.com", "Slack"), ("x.powerplatform.com:443", "Teams")]
)
def test_dice_a_que_servicio_salio(monkeypatch, servidor, servicio):
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", lambda *_, **__: io.BytesIO())
    monkeypatch.setenv("AVISO_WEBHOOK", f"https://{servidor}/{SECRETO}")
    [h] = notificar.probar("caso")
    assert str(h) == f"[OK] chat: salió por AVISO_WEBHOOK ({servicio})"


@pytest.mark.parametrize(
    "error, revisar",
    [
        (smtplib.SMTPAuthenticationError(535, b"ana@ejemplo.com"), "SMTP_USUARIO y SMTP_CLAVE"),
        (smtplib.SMTPNotSupportedError("ana@ejemplo.com"), "deja vacíos SMTP_USUARIO"),
        (smtplib.SMTPSenderRefused(550, b"no", "ana@ejemplo.com"), "SMTP_DE"),
        (smtplib.SMTPDataError(554, b"ana@ejemplo.com"), "SMTP_DE"),
        (smtplib.SMTPRecipientsRefused({"ana@ejemplo.com": (550, b"no")}), "AVISO_CORREO"),
        (ssl.SSLCertVerificationError("correo.ejemplo.com"), "nombre completo"),
        (TimeoutError("correo.ejemplo.com"), "SMTP_HOST y SMTP_PUERTO"),
    ],
)
def test_cada_falla_del_correo_dice_que_revisar(correo, monkeypatch, error, revisar):
    def falla(*_, **__):
        raise error

    monkeypatch.setattr(smtplib.SMTP, "send_message", falla)
    [h] = notificar.probar("caso")
    assert revisar in h.que_hacer and "ejemplo.com" not in str(h)


def test_dice_cual_direccion_rechazo_sin_mostrarla(correo, monkeypatch):
    monkeypatch.setenv("AVISO_CORREO", "ana@ejemplo.com,malo@ejemplo.com,luis@ejemplo.com")
    [h] = notificar.probar("caso")
    assert "la dirección número 2;" in h.que_hacer and "malo" not in str(h)
