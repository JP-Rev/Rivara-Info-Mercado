"""Interpretación del webhook MESSAGES_UPSERT de Evolution API v2."""

from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import TZ

log = logging.getLogger("uvicorn.error")

# Envoltorios con los que WhatsApp manda el mensaje real adentro: mensajes
# temporales, de una sola vez, etc.
_ENVOLTORIOS = ("ephemeralMessage", "viewOnceMessage", "viewOnceMessageV2", "viewOnceMessageV2Extension",
                "documentWithCaptionMessage", "editedMessage")


def _texto(message: dict) -> str | None:
    if not message:
        return None
    for env in _ENVOLTORIOS:
        interno = (message.get(env) or {}).get("message")
        if interno:
            return _texto(interno)
    if message.get("conversation"):
        return message["conversation"]
    for clave in ("extendedTextMessage", "imageMessage", "videoMessage", "documentMessage",
                  "documentWithCaptionMessage"):
        m = message.get(clave) or {}
        if clave == "documentWithCaptionMessage":
            m = (m.get("message") or {}).get("documentMessage") or {}
        txt = m.get("text") or m.get("caption")
        if txt:
            return txt
    # mensajes editados
    edit = (message.get("editedMessage") or {}).get("message") or (message.get("protocolMessage") or {}).get("editedMessage")
    if edit:
        return _texto(edit)
    return None


def _timestamp(valor) -> datetime:
    if isinstance(valor, dict):  # {"low": ..., "high": ...}
        valor = valor.get("low", 0)
    ts = int(valor or 0) or int(datetime.now().timestamp())
    return datetime.fromtimestamp(ts, ZoneInfo(TZ)).replace(tzinfo=None)


def extraer_mensajes(payload: dict) -> list[dict]:
    """Devuelve los mensajes de texto entrantes contenidos en el payload del webhook."""
    evento = str(payload.get("event", "")).lower().replace("_", ".")
    if evento != "messages.upsert":
        return []
    data = payload.get("data")
    items = data if isinstance(data, list) else (data.get("messages") if isinstance(data, dict) and "messages" in data else [data])
    salida = []
    for d in items or []:
        if not isinstance(d, dict):
            continue
        key = d.get("key") or {}
        jid = key.get("remoteJid") or ""
        if key.get("fromMe") or jid == "status@broadcast" or jid.endswith("@newsletter"):
            log.info("webhook: descartado (propio/estado/canal) %s", jid.split("@")[-1])
            continue
        # Con la numeración nueva de WhatsApp (@lid) el número real viene aparte.
        if jid.endswith("@lid") and str(key.get("remoteJidAlt", "")).endswith("@s.whatsapp.net"):
            jid = key["remoteJidAlt"]
        texto = _texto(d.get("message") or {})
        if not texto or not texto.strip():
            # Sin contenido del mensaje en el log: solo qué tipo llegó.
            log.info("webhook: descartado (sin texto) tipo=%s claves=%s", d.get("messageType"),
                     sorted((d.get("message") or {}).keys()))
            continue
        es_grupo = jid.endswith("@g.us")
        salida.append(
            {
                "wa_id": key.get("id"),
                "chat_jid": jid,
                "es_grupo": es_grupo,
                "remitente": d.get("pushName"),
                "remitente_jid": key.get("participant") or jid,
                "fecha": _timestamp(d.get("messageTimestamp")),
                "texto": texto,
            }
        )
    return salida
