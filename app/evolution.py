"""Interpretación del webhook MESSAGES_UPSERT de Evolution API v2."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from .config import TZ


def _texto(message: dict) -> str | None:
    if not message:
        return None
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
            continue
        texto = _texto(d.get("message") or {})
        if not texto or not texto.strip():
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
