"""Envío de mails por el relay interno (Postfix "notificador").

El relay no pide credenciales: la app solo tiene que estar en la red Docker
"correo". El remitente tiene que ser la cuenta con la que el relay se
autentica en Office 365 (MAIL_FROM); si no, Office 365 lo rechaza.
"""

from __future__ import annotations

import smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import config


class CorreoNoConfigurado(RuntimeError):
    pass


def configurado() -> bool:
    return bool(config.SMTP_HOST and config.MAIL_FROM)


def enviar(destinatarios: list[str], asunto: str, cuerpo: str) -> None:
    """Entrega el mail al relay. Lanza una excepción si el relay no lo acepta."""
    if not configurado():
        raise CorreoNoConfigurado("Falta SMTP_HOST o MAIL_FROM en el .env de la app.")
    if not destinatarios:
        raise ValueError("No hay destinatarios configurados.")
    m = EmailMessage()
    m["From"] = f"Info Mercado <{config.MAIL_FROM}>"
    m["To"] = ", ".join(destinatarios)
    m["Subject"] = asunto
    m["Date"] = formatdate(localtime=True)
    m["Message-ID"] = make_msgid(domain="infomercado.rivara.local")
    m.set_content(cuerpo)
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20) as smtp:
        smtp.send_message(m)
