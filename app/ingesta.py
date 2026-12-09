"""Guardar mensajes y generar sus cotizaciones."""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import Cotizacion, Mensaje
from .parser import VERSION_PARSER, parsear_mensaje


def huella(corredor: str | None, fecha: datetime, texto: str, wa_id: str | None = None) -> str:
    base = wa_id or f"{corredor}|{fecha:%Y-%m-%d %H:%M}|{texto.strip()}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def generar_cotizaciones(msg: Mensaje) -> int:
    filas = parsear_mensaje(msg.texto, msg.fecha)
    msg.cotizaciones.clear()
    for f in filas:
        msg.cotizaciones.append(Cotizacion(fecha=msg.fecha, corredor=msg.corredor, **f))
    msg.tipo = "cotizacion" if filas else "informativo"
    if filas:
        msg.revisado = True  # al reprocesar con un parser mejor, deja de ser alerta
    msg.version_parser = VERSION_PARSER
    return len(filas)


def guardar_mensaje(
    s: Session,
    *,
    texto: str,
    fecha: datetime,
    corredor: str | None,
    origen: str,
    remitente: str | None = None,
    chat_jid: str | None = None,
    wa_id: str | None = None,
) -> tuple[Mensaje | None, int]:
    """Guarda el mensaje (si no existía) y sus cotizaciones. Devuelve (mensaje, n_filas).

    Si el mensaje ya estaba guardado devuelve (None, 0).
    """
    h = huella(corredor, fecha, texto, wa_id)
    if s.scalar(select(Mensaje.id).where(Mensaje.huella == h)):
        return None, 0
    msg = Mensaje(
        huella=h, origen=origen, wa_id=wa_id, chat_jid=chat_jid, remitente=remitente,
        corredor=corredor, fecha=fecha, texto=texto,
    )
    s.add(msg)
    n = generar_cotizaciones(msg)
    msg.revisado = not (origen == "evolution" and n == 0)
    return msg, n


def reprocesar(s: Session, solo_desactualizados: bool = False, desde: datetime | None = None) -> dict:
    """Vuelve a parsear los mensajes guardados (después de mejorar el parser).

    Con `desde` solo toca los mensajes de esa fecha en adelante: lo anterior
    queda como estaba. Los mensajes eliminados o corregidos a mano no se tocan.
    """
    q = select(Mensaje).where(Mensaje.eliminado.is_(False), Mensaje.editado.is_(False))
    if solo_desactualizados:
        q = q.where(Mensaje.version_parser < VERSION_PARSER)
    if desde is not None:
        q = q.where(Mensaje.fecha >= desde)
    if not solo_desactualizados and desde is None:
        # Todo: más rápido borrar de una vez (menos lo corregido a mano).
        s.execute(delete(Cotizacion).where(
            Cotizacion.mensaje_id.in_(select(Mensaje.id).where(Mensaje.editado.is_(False)))))
    n_msg = n_filas = 0
    for msg in s.scalars(q.execution_options(yield_per=500)):
        n_filas += generar_cotizaciones(msg)
        n_msg += 1
        if n_msg % 1000 == 0:
            s.flush()
    s.commit()
    return {"mensajes": n_msg, "cotizaciones": n_filas}
