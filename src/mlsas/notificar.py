"""Envía el resumen de una corrida por correo o a un canal de chat.

Todo se configura con variables de entorno, porque llevan direcciones y claves:

======================  ====================================================================
``AVISO_WEBHOOK``       Dirección del canal (Slack, Microsoft Teams o cualquiera que acepte JSON)
``AVISO_CORREO``        Destinatarios separados por coma
``AVISO_CUANDO``        ``siempre`` (por defecto) o ``alerta``
``SMTP_HOST``           Servidor de correo; ``SMTP_PUERTO`` (587 por defecto)
``SMTP_USUARIO``        Usuario y ``SMTP_CLAVE``; vacíos si el servidor interno no los pide
``SMTP_DE``             Remitente; por defecto, ``SMTP_USUARIO``
======================  ====================================================================

El mensaje lleva sólo cifras agregadas. Si el envío falla, la corrida no falla: se anota.
"""

from __future__ import annotations

import json
import os
import re
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlsplit

_ESPERA = 20


def configurado() -> bool:
    return bool(os.environ.get("AVISO_WEBHOOK") or os.environ.get("AVISO_CORREO"))


def enviar(titulo: str, texto: str, alerta: bool, adjuntos: list[Path] | None = None) -> list[str]:
    """Envía a todos los destinos configurados. Devuelve los problemas, sin secretos."""
    if os.environ.get("AVISO_CUANDO", "siempre").strip().lower() == "alerta" and not alerta:
        return []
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
    if servidor.endswith("slack.com"):
        return {"text": f"*{marca}{titulo}*\n{_para_slack(texto)}"}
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
    if urlsplit(direccion).scheme != "https":
        return ["AVISO_WEBHOOK debe empezar con https://"]
    solicitud = urllib.request.Request(
        direccion,
        data=json.dumps(cuerpo_webhook(direccion, titulo, texto, alerta)).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "mlsas"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(solicitud, timeout=_ESPERA) as respuesta:
            respuesta.read()
    except urllib.error.HTTPError as error:
        return [f"El canal de chat respondió {error.code}; revisa AVISO_WEBHOOK."]
    except (urllib.error.URLError, OSError) as error:
        # La dirección completa es un secreto: sólo se dice el tipo de falla.
        return [f"No se pudo enviar al canal de chat ({type(error).__name__})."]
    return []


def _sin_tablas(texto: str) -> str:
    """Quita títulos y tablas de Markdown, que un mensaje corto no muestra bien."""
    lineas = [x for x in texto.splitlines() if not x.startswith(("|", "# "))]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lineas)).strip()


def _para_slack(texto: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"*\1*", _sin_tablas(texto))


# --- correo ---------------------------------------------------------------------------------


def _correo(titulo: str, texto: str, alerta: bool, adjuntos: list[Path]) -> list[str]:
    servidor = os.environ.get("SMTP_HOST", "").strip()
    if not servidor:
        return ["AVISO_CORREO está definido, pero falta SMTP_HOST."]
    usuario, clave = os.environ.get("SMTP_USUARIO", ""), os.environ.get("SMTP_CLAVE", "")
    try:
        puerto = int(os.environ.get("SMTP_PUERTO") or 587)
    except ValueError:
        return ["SMTP_PUERTO debe ser un número."]
    destinos = [x.strip() for x in os.environ["AVISO_CORREO"].split(",") if x.strip()]
    mensaje = EmailMessage()
    mensaje["Subject"] = f"{'[ALERTA] ' if alerta else ''}{titulo}"
    mensaje["From"] = os.environ.get("SMTP_DE") or usuario or destinos[0]
    mensaje["To"] = ", ".join(destinos)
    mensaje.set_content(texto.replace("**", ""))
    for ruta in adjuntos:
        if ruta.is_file():
            mensaje.add_attachment(
                ruta.read_bytes(), maintype="text", subtype="html", filename=ruta.name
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
                    return ["El servidor de correo no cifra la conexión: no se envió la clave."]
            if usuario:
                conexion.login(usuario, clave)
            conexion.send_message(mensaje)
    except (smtplib.SMTPException, OSError) as error:
        return [f"No se pudo enviar el correo ({type(error).__name__})."]
    return []
