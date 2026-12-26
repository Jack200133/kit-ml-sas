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
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_ESPERA = 20
_MAXIMO_CHAT = 3500


def configurado() -> bool:
    return bool(os.environ.get("AVISO_WEBHOOK") or os.environ.get("AVISO_CORREO"))


def enviar(titulo: str, texto: str, alerta: bool, adjuntos: list[Path] | None = None) -> list[str]:
    """Envía a todos los destinos configurados. Devuelve los problemas, sin secretos."""
    if os.environ.get("AVISO_CUANDO", "siempre").strip().lower() == "alerta" and not alerta:
        return []
    titulo = " ".join(titulo.split())  # un salto de línea en el asunto agregaría encabezados
    problemas = []
    if os.environ.get("AVISO_WEBHOOK"):
        problemas += _webhook(os.environ["AVISO_WEBHOOK"].strip(), titulo, texto, alerta)
    if os.environ.get("AVISO_CORREO"):
        problemas += _correo(titulo, texto, alerta, adjuntos or [])
    return problemas


# --- chat -----------------------------------------------------------------------------------


def cuerpo_webhook(direccion: str, titulo: str, texto: str, alerta: bool) -> dict:
    """Mensaje en el formato que entiende cada servicio, según su dirección."""
    servidor = (urlsplit(direccion).hostname or "").lower()
    marca = "ALERTA: " if alerta else ""
    texto = _recortar(texto)
    if servidor.endswith("slack.com"):
        return {"text": _para_slack(f"**{marca}{titulo}**\n{_sin_tablas(texto)}")}
    if servidor.endswith(
        (".logic.azure.com", ".powerplatform.com", ".powerautomate.com", ".office.com")
    ):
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


def _webhook(direccion: str, titulo: str, texto: str, alerta: bool) -> list[str]:
    # La dirección completa es un secreto y varios errores la llevan en su texto: de todos se
    # dice sólo el tipo.
    try:
        if urlsplit(direccion).scheme != "https":
            return ["AVISO_WEBHOOK debe empezar con https://"]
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
        return [f"El canal de chat respondió {error.code}; revisa AVISO_WEBHOOK."]
    except urllib.error.URLError as error:
        causa = error.reason if isinstance(error.reason, Exception) else error
        return [f"No se pudo enviar al canal de chat ({type(causa).__name__})."]
    except OSError as error:
        return [f"No se pudo enviar al canal de chat ({type(error).__name__})."]
    except (ValueError, http.client.HTTPException):
        return ["AVISO_WEBHOOK no es una dirección válida: cópiala otra vez, completa."]
    return []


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


def _correo(titulo: str, texto: str, alerta: bool, adjuntos: list[Path]) -> list[str]:
    servidor = os.environ.get("SMTP_HOST", "").strip()
    if not servidor:
        return ["AVISO_CORREO está definido, pero falta SMTP_HOST."]
    usuario, clave = os.environ.get("SMTP_USUARIO", "").strip(), os.environ.get("SMTP_CLAVE", "")
    try:
        puerto = int(os.environ.get("SMTP_PUERTO") or 587)
    except ValueError:
        return ["SMTP_PUERTO debe ser un número."]
    # Outlook separa con punto y coma
    destinos = [x.strip() for x in re.split("[,;]", os.environ["AVISO_CORREO"]) if x.strip()]
    if not destinos:
        return ["AVISO_CORREO no tiene ninguna dirección."]
    try:
        mensaje = EmailMessage()
        mensaje["Subject"] = f"{'[ALERTA] ' if alerta else ''}{titulo}"
        mensaje["From"] = os.environ.get("SMTP_DE", "").strip() or usuario or destinos[0]
        mensaje["To"] = ", ".join(destinos)
    except ValueError:
        return ["AVISO_CORREO o SMTP_DE tiene una dirección mal escrita."]
    mensaje.set_content(texto.replace("**", ""), cte="quoted-printable")
    for ruta in adjuntos:
        if ruta.is_file():
            pagina = ruta.read_text(encoding="utf-8")
            mensaje.add_attachment(pagina, subtype="html", cte="base64", filename=ruta.name)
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
                    return ["El servidor de correo no cifra la conexión: no se envió la clave."]
            if usuario:
                conexion.login(usuario, clave)
            rechazados = conexion.send_message(mensaje, to_addrs=destinos)
    except (smtplib.SMTPException, OSError, ValueError, OverflowError) as error:
        return [f"No se pudo enviar el correo ({type(error).__name__})."]
    if rechazados:
        return [f"El servidor de correo rechazó {len(rechazados)} de {len(destinos)} direcciones."]
    return []
