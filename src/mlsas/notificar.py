"""Envía el resumen de una corrida por correo o a un canal de chat.

Todo se configura con variables de entorno, porque llevan direcciones y claves:

======================  ====================================================================
``AVISO_WEBHOOK``       Dirección del canal (Slack, Microsoft Teams o cualquiera que acepte JSON)
``AVISO_CORREO``        Destinatarios separados por coma o punto y coma
``AVISO_CUANDO``        ``siempre`` (por defecto) o ``alerta``
``SMTP_HOST``           Servidor de correo; ``SMTP_PUERTO`` (587 por defecto)
``SMTP_USUARIO``        Usuario y ``SMTP_CLAVE``; vacíos si el servidor interno no los pide
``SMTP_DE``             Remitente; por defecto, ``SMTP_USUARIO``
======================  ====================================================================

El mensaje lleva sólo cifras agregadas. Si el envío falla, la corrida no falla: se anota.
Para probarlo sin correr nada: ``mlsas diagnostico --aviso``.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .salida import Hallazgo

_ESPERA = 20
_MAXIMO_CHAT = 3500
_COPIAR = "Copia otra vez la dirección que te dio el canal, completa, en AVISO_WEBHOOK."
_DIRECCIONES = "Escríbelas así, separadas por coma: ana@ejemplo.com, luis@ejemplo.com"
_SALIR = (
    "Revisa que este equipo tenga salida a internet. Si tu empresa usa un proxy, pon su dirección "
    "en HTTPS_PROXY."
)
# Del error más preciso al más general.
_QUE_REVISAR: tuple[tuple[Any, str], ...] = (
    (
        smtplib.SMTPAuthenticationError,
        "Antes de repetir revisa SMTP_USUARIO y SMTP_CLAVE: varios intentos con una clave mala "
        "bloquean la cuenta. Si están bien, pide a sistemas que esa cuenta pueda enviar correos "
        "desde un programa.",
    ),
    (
        smtplib.SMTPNotSupportedError,
        "Si el servidor no pide clave, deja vacíos SMTP_USUARIO y SMTP_CLAVE. Escribe las "
        "direcciones sin acentos ni ñ.",
    ),
    (
        (smtplib.SMTPSenderRefused, smtplib.SMTPDataError),
        "Revisa SMTP_DE: el servidor no deja enviar con ese remitente. Casi siempre es la misma "
        "cuenta de SMTP_USUARIO.",
    ),
    (smtplib.SMTPRecipientsRefused, "Revisa AVISO_CORREO: el servidor no aceptó ninguna."),
    (
        ssl.SSLCertVerificationError,
        "Escribe en SMTP_HOST el nombre completo del servidor, no un alias ni su número: debe ser "
        "el de su certificado. Si ya es ese, pide a sistemas que este equipo confíe en él.",
    ),
    (
        Exception,
        "Revisa SMTP_HOST y SMTP_PUERTO, que casi siempre es 587. Si el servidor es interno, "
        "conecta la VPN.",
    ),
)


def configurado() -> bool:
    return bool(os.environ.get("AVISO_WEBHOOK") or os.environ.get("AVISO_CORREO"))


def enviar(titulo: str, texto: str, alerta: bool, adjuntos: list[Path] | None = None) -> list[str]:
    """Envía a todos los destinos configurados. Devuelve los problemas, sin secretos."""
    if _solo_alertas() and not alerta:
        return []
    envios = _enviar(titulo, texto, alerta, adjuntos or [])
    return [h.mensaje for h in envios if h.gravedad == "error"]


def probar(nombre: str) -> list[Hallazgo]:
    """Manda un mensaje de prueba a cada destino configurado y dice qué pasó, sin secretos."""
    if not configurado():
        return [
            Hallazgo(
                "error",
                "avisos",
                "no hay a dónde avisar: AVISO_WEBHOOK y AVISO_CORREO están vacíos",
                "Llena uno de los dos en .env. AVISO_WEBHOOK es la dirección de un canal de Teams "
                "o Slack. AVISO_CORREO son los correos; el servidor que los envía va en SMTP_HOST.",
            )
        ]
    texto = "Es sólo una prueba: no tienes que hacer nada. Aquí van a llegar los avisos del modelo."
    envios = _enviar(f"{nombre}: aviso de prueba", texto, alerta=False, adjuntos=[])
    if _solo_alertas():
        cuando = "está en alerta: las corridas sólo avisan cuando alguien debe mirar algo"
        envios.append(Hallazgo("nota", "AVISO_CUANDO", cuando))
    return envios


def _solo_alertas() -> bool:
    return os.environ.get("AVISO_CUANDO", "siempre").strip().lower() == "alerta"


def _enviar(titulo: str, texto: str, alerta: bool, adjuntos: list[Path]) -> list[Hallazgo]:
    titulo = " ".join(titulo.split())  # un salto de línea en el asunto agregaría encabezados
    envios = []
    if os.environ.get("AVISO_WEBHOOK"):
        envios.append(_webhook(os.environ["AVISO_WEBHOOK"].strip(), titulo, texto, alerta))
    if os.environ.get("AVISO_CORREO"):
        envios.append(_correo(titulo, texto, alerta, adjuntos))
    return envios


# --- chat -----------------------------------------------------------------------------------


def _servicio(direccion: str) -> str:
    servidor = (urlsplit(direccion).hostname or "").lower()
    if servidor.endswith("slack.com"):
        return "Slack"
    teams = (".logic.azure.com", ".powerplatform.com", ".powerautomate.com", ".office.com")
    return "Teams" if servidor.endswith(teams) else ""


def cuerpo_webhook(direccion: str, titulo: str, texto: str, alerta: bool) -> dict:
    """Mensaje en el formato que entiende cada servicio, según su dirección."""
    servicio = _servicio(direccion)
    marca = "ALERTA: " if alerta else ""
    texto = _recortar(texto)
    if servicio == "Slack":
        return {"text": _para_slack(f"**{marca}{titulo}**\n{_sin_tablas(texto)}")}
    if servicio == "Teams":
        bloques = [
            {"type": "TextBlock", "text": f"{marca}{titulo}", "weight": "Bolder", "wrap": True},
            {"type": "TextBlock", "text": _sin_tablas(texto), "wrap": True},
        ]
        return {
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": {
                        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                        "type": "AdaptiveCard",
                        "version": "1.4",
                        "body": bloques,
                    },
                }
            ],
        }
    return {"text": f"{marca}{titulo}\n\n{texto}", "titulo": titulo, "alerta": alerta}


def _webhook(direccion: str, titulo: str, texto: str, alerta: bool) -> Hallazgo:
    # La dirección completa es un secreto y varios errores la llevan en su texto: de todos se
    # dice sólo el tipo.
    mal = partial(Hallazgo, "error", "chat")
    try:
        if urlsplit(direccion).scheme != "https":
            return mal("AVISO_WEBHOOK debe empezar con https://", _COPIAR)
        solicitud = urllib.request.Request(
            direccion,
            data=json.dumps(cuerpo_webhook(direccion, titulo, texto, alerta)).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "mlsas"},
            method="POST",
        )
        abrir = urllib.request.build_opener(_SinRedirigir).open
        with abrir(solicitud, timeout=_ESPERA) as respuesta:
            respuesta.read()
    except urllib.error.HTTPError as error:
        if error.code == 429 or error.code >= 500:
            mensaje = f"El canal de chat respondió {error.code}: está ocupado o caído."
            return mal(mensaje, "Prueba otra vez en unos minutos.")
        return mal(
            f"El canal de chat respondió {error.code}; revisa AVISO_WEBHOOK.",
            "Puede estar incompleta, vencida o borrada: crea otra dirección en el canal y cópiala.",
        )
    except urllib.error.URLError as error:
        causa = error.reason if isinstance(error.reason, Exception) else error
        return mal(f"No se pudo enviar al canal de chat ({type(causa).__name__}).", _SALIR)
    except OSError as error:
        return mal(f"No se pudo enviar al canal de chat ({type(error).__name__}).", _SALIR)
    except (ValueError, http.client.HTTPException):
        return mal("AVISO_WEBHOOK no es una dirección válida.", _COPIAR)
    servicio = _servicio(direccion) or "como texto simple: la dirección no es de Teams ni de Slack"
    return Hallazgo("ok", "chat", f"salió por AVISO_WEBHOOK ({servicio})")


class _SinRedirigir(urllib.request.HTTPRedirectHandler):
    """Al redirigir, el mensaje se perdería: la página de destino contesta bien y no lo recibe."""

    def redirect_request(self, *_: Any) -> None:
        return None


def _recortar(texto: str) -> str:
    """Slack y Teams rechazan los mensajes muy largos. Se corta entre renglones."""
    if len(texto) <= _MAXIMO_CHAT:
        return texto
    return texto[:_MAXIMO_CHAT].rpartition("\n")[0].rstrip() + "\n\n(Mensaje recortado.)"


def _sin_tablas(texto: str) -> str:
    """Quita títulos y tablas de Markdown, que un mensaje corto no muestra bien."""
    lineas = [x for x in texto.splitlines() if not x.startswith(("|", "# "))]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lineas)).strip()


def _para_slack(texto: str) -> str:
    """Negritas de Slack, y sin los signos con que se menciona a todo un canal."""
    limpio = texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"\*\*(.+?)\*\*", r"*\1*", limpio)


# --- correo ---------------------------------------------------------------------------------


def _correo(titulo: str, texto: str, alerta: bool, adjuntos: list[Path]) -> Hallazgo:
    mal = partial(Hallazgo, "error", "correo")
    servidor = os.environ.get("SMTP_HOST", "").strip()
    if not servidor:
        return mal(
            "AVISO_CORREO está definido, pero falta SMTP_HOST.",
            "Pide a sistemas el servidor que envía los correos de los programas, y su puerto.",
        )
    usuario, clave = os.environ.get("SMTP_USUARIO", "").strip(), os.environ.get("SMTP_CLAVE", "")
    try:
        puerto = int(os.environ.get("SMTP_PUERTO") or 587)
    except ValueError:
        return mal("SMTP_PUERTO debe ser un número.", "Casi siempre es 587.")
    # Outlook separa con punto y coma
    destinos = [x.strip() for x in re.split("[,;]", os.environ["AVISO_CORREO"]) if x.strip()]
    if not destinos:
        return mal("AVISO_CORREO no tiene ninguna dirección.", _DIRECCIONES)
    try:
        mensaje = EmailMessage()
        mensaje["Subject"] = f"{'[ALERTA] ' if alerta else ''}{titulo}"
        mensaje["From"] = os.environ.get("SMTP_DE", "").strip() or usuario or destinos[0]
        mensaje["To"] = ", ".join(destinos)
    except ValueError:
        return mal("AVISO_CORREO o SMTP_DE tiene una dirección mal escrita.", _DIRECCIONES)
    mensaje.set_content(texto.replace("**", ""), cte="quoted-printable")
    for ruta in adjuntos:
        if ruta.is_file():
            pagina = ruta.read_text(encoding="utf-8")
            mensaje.add_attachment(pagina, subtype="html", cte="base64", filename=ruta.name)
    if usuario and not f"{usuario}{clave}".isascii():
        return mal(
            "SMTP_USUARIO o SMTP_CLAVE tiene una ñ o un acento, y el correo no los acepta.",
            "Pide a sistemas que esa cuenta tenga un usuario y una clave sin ñ ni acentos.",
        )
    try:
        contexto = ssl.create_default_context()
        if puerto == 465:
            conexion: smtplib.SMTP = smtplib.SMTP_SSL(
                servidor, puerto, timeout=_ESPERA, context=contexto
            )
        else:
            conexion = smtplib.SMTP(servidor, puerto, timeout=_ESPERA)
        with conexion:
            if puerto != 465:
                conexion.ehlo()
                if conexion.has_extn("starttls"):
                    conexion.starttls(context=contexto)
                    conexion.ehlo()
                elif usuario:
                    return mal(
                        "El servidor de correo no cifra la conexión: no se envió la clave.",
                        "Prueba con SMTP_PUERTO=587 o 465. Si el servidor no pide clave, deja "
                        "vacíos SMTP_USUARIO y SMTP_CLAVE.",
                    )
            if usuario:
                _un_solo_intento(conexion)
                conexion.login(usuario, clave)
            rechazados = conexion.send_message(mensaje, to_addrs=destinos)
    except (smtplib.SMTPException, OSError, ValueError, OverflowError) as error:
        que_hacer = next(texto for tipo, texto in _QUE_REVISAR if isinstance(error, tipo))
        return mal(f"No se pudo enviar el correo ({type(error).__name__}).", que_hacer)
    if rechazados:
        cuales = ", ".join(str(i) for i, x in enumerate(destinos, 1) if x in rechazados)
        return mal(
            f"El servidor de correo rechazó {len(rechazados)} de {len(destinos)} direcciones.",
            f"Revisa en AVISO_CORREO la dirección número {cuales}; las demás las aceptó.",
        )
    return Hallazgo(
        "ok", "correo", f"salió por SMTP_HOST (direcciones de AVISO_CORREO: {len(destinos)})"
    )


def _un_solo_intento(conexion: smtplib.SMTP) -> None:
    """Con una clave mala, ``login`` la repite con cada mecanismo y así bloquea la cuenta."""
    ofrece = conexion.esmtp_features.get("auth", "").split()
    for mecanismo in ("PLAIN", "LOGIN", "CRAM-MD5"):
        if mecanismo in ofrece:
            conexion.esmtp_features["auth"] = mecanismo
            return
