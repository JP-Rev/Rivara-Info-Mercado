"""Control de la conexión de WhatsApp en Evolution API, con avisos por mail.

- Cada MONITOR_INTERVALO_SEG consulta el estado de la instancia.
- Si falla MONITOR_FALLOS_PARA_AVISAR veces seguidas, manda "WhatsApp
  desconectado". Cuando vuelve, manda "WhatsApp reconectado".
- Cada N días (configurable, 15 por defecto) manda un informe con el estado,
  esté conectado o no: confirma que el control y el correo siguen andando.

El estado se guarda en la tabla ajustes: reiniciar el contenedor no repite
avisos ni se olvida de que había una caída.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from sqlalchemy.orm import Session

from . import config, correo
from .db import SessionLocal
from .models import Ajuste

log = logging.getLogger("uvicorn.error")

INFORME_DIAS_DEFECTO = 15
_RE_MAIL = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[a-z]{2,}$", re.I)


# --------------------------------------------------------------------------- ajustes

def leer(s: Session, clave: str, defecto: str | None = None) -> str | None:
    a = s.get(Ajuste, clave)
    return a.valor if a and a.valor is not None else defecto


def guardar(s: Session, clave: str, valor) -> None:
    a = s.get(Ajuste, clave)
    valor = None if valor is None else str(valor)
    if a:
        a.valor = valor
    else:
        s.add(Ajuste(clave=clave, valor=valor))


def destinatarios(s: Session) -> list[str]:
    return [d for d in (leer(s, "avisos_destinatarios") or "").split(",") if d]


def normalizar_destinatarios(texto: str | list[str]) -> list[str]:
    partes = texto if isinstance(texto, list) else re.split(r"[,;\s]+", texto or "")
    lista = []
    for p in partes:
        p = p.strip().lower()
        if not p:
            continue
        if not _RE_MAIL.match(p):
            raise ValueError(f"«{p}» no parece una dirección de correo.")
        if p not in lista:
            lista.append(p)
    if len(lista) > 10:
        raise ValueError("Hasta 10 destinatarios.")
    return lista


def informe_dias(s: Session) -> int:
    try:
        return int(leer(s, "informe_dias", str(INFORME_DIAS_DEFECTO)))
    except ValueError:
        return INFORME_DIAS_DEFECTO


def _ahora() -> datetime:
    """Hora de Argentina sin zona, como las fechas de los mensajes (el contenedor corre en UTC)."""
    return datetime.now(ZoneInfo(config.TZ)).replace(tzinfo=None)


def _fecha(txt: str | None) -> datetime | None:
    return datetime.fromisoformat(txt) if txt else None


def estado(s: Session) -> dict:
    """Lo que muestra la interfaz."""
    return {
        "activo": bool(config.EVOLUTION_API_KEY),
        "estado": leer(s, "wa_estado", "desconocido"),  # conectado | caido | desconocido
        "detalle": leer(s, "wa_detalle"),
        "ultimo_control": leer(s, "wa_ultimo_control"),
        "caido_desde": leer(s, "wa_caido_desde"),
        "ultimo_informe": leer(s, "wa_ultimo_informe"),
        "error_mail": leer(s, "mail_ultimo_error"),
    }


# --------------------------------------------------------------------------- Evolution

def consultar_evolution() -> tuple[bool, str]:
    """(conectado, explicación). Nunca lanza: cualquier error es 'no conectado'."""
    url = f"{config.EVOLUTION_URL}/instance/connectionState/{quote(config.EVOLUTION_INSTANCIA)}"
    try:
        with urlopen(Request(url, headers={"apikey": config.EVOLUTION_API_KEY}), timeout=15) as r:
            datos = json.load(r)
    except HTTPError as e:
        if e.code == 404:
            return False, f"La instancia «{config.EVOLUTION_INSTANCIA}» no existe en Evolution API."
        if e.code in (401, 403):
            return False, "Evolution API rechazó la clave (EVOLUTION_API_KEY)."
        return False, f"Evolution API respondió con error {e.code}."
    except (URLError, TimeoutError, OSError, ValueError) as e:
        motivo = getattr(e, "reason", e)
        return False, f"No se pudo hablar con Evolution API ({motivo}). ¿Está corriendo el contenedor?"
    est = (datos.get("instance") or {}).get("state") or datos.get("state")
    if est == "open":
        return True, "Conectado."
    return False, {
        "close": "La sesión de WhatsApp está cerrada: hay que volver a vincular el teléfono (escanear el QR).",
        "connecting": "WhatsApp está intentando reconectar.",
    }.get(est, f"Estado desconocido: {est!r}.")


# --------------------------------------------------------------------------- mails

def _hora(d: datetime) -> str:
    return d.strftime("%d/%m/%Y %H:%M")


def _como_reconectar() -> str:
    manager = f"{config.EVOLUTION_URL_PUBLICA}/manager" if config.EVOLUTION_URL_PUBLICA else "el manager de Evolution API"
    return (
        "Cómo reconectar:\n"
        f"  1. Abrí {manager} e ingresá con la clave de Evolution.\n"
        f"  2. Entrá a la instancia «{config.EVOLUTION_INSTANCIA}» y tocá «Get QR Code».\n"
        "  3. En el celular: WhatsApp › Dispositivos vinculados › Vincular un dispositivo, y escaneá el QR.\n"
        "\nSi el problema es que no se puede hablar con Evolution API, revisá el contenedor en el servidor:\n"
        "  sudo docker ps --filter name=evolution\n"
    )


def _mail(s: Session, asunto: str, cuerpo: str) -> bool:
    """Manda a los destinatarios configurados. Devuelve True si el relay lo aceptó."""
    para = destinatarios(s)
    if not para or not correo.configurado():
        return False
    try:
        correo.enviar(para, asunto, cuerpo + "\n\n--\nInfo Mercado · aviso automático. Los destinatarios se cambian en Configuración.\n")
    except Exception as e:  # noqa: BLE001 — se registra y se reintenta en el próximo control
        log.warning("monitor: no se pudo mandar «%s»: %s", asunto, e)
        guardar(s, "mail_ultimo_error", f"{_hora(_ahora())} · {e}")
        return False
    guardar(s, "mail_ultimo_error", None)
    log.info("monitor: mail «%s» enviado a %s", asunto, ", ".join(para))
    return True


def mail_de_prueba(s: Session) -> None:
    """Lanza la excepción del relay para mostrarla en la interfaz."""
    para = destinatarios(s)
    est = estado(s)
    correo.enviar(para, "[Info Mercado] Mail de prueba",
                  "Si leés esto, los avisos de Info Mercado llegan bien.\n\n"
                  f"Estado actual de WhatsApp: {est['estado']} — {est['detalle'] or 'sin controles todavía'}\n"
                  f"Informe periódico: cada {informe_dias(s)} días.\n")


# --------------------------------------------------------------------------- control

def controlar(s: Session, ahora: datetime | None = None) -> dict:
    """Un control: consulta, actualiza el estado y manda los mails que correspondan."""
    ahora = ahora or _ahora()
    ok, detalle = consultar_evolution()
    previo = leer(s, "wa_estado", "desconocido")
    avisado = leer(s, "wa_aviso_caida") == "1"
    guardar(s, "wa_ultimo_control", ahora.isoformat(timespec="seconds"))
    guardar(s, "wa_detalle", detalle)

    if ok:
        desde = _fecha(leer(s, "wa_caido_desde"))
        if avisado:
            dur = ahora - desde if desde else None
            texto = f"La conexión de WhatsApp volvió a las {_hora(ahora)}."
            if dur:
                texto += f"\nEstuvo caída desde las {_hora(desde)} ({_duracion(dur)})."
            texto += ("\n\nLos mensajes que los corredores mandaron durante la caída pueden no haber entrado."
                      "\nSi falta alguno, se puede importar el chat exportado desde WhatsApp.")
            if _mail(s, "[Info Mercado] WhatsApp reconectado", texto):
                guardar(s, "wa_aviso_caida", "0")
            # Si el mail falla, se reintenta en el próximo control (sigue "avisado").
        guardar(s, "wa_estado", "conectado")
        guardar(s, "wa_fallos", 0)
        if not avisado or leer(s, "wa_aviso_caida") == "0":
            guardar(s, "wa_caido_desde", None)
    else:
        fallos = int(leer(s, "wa_fallos", "0")) + 1
        guardar(s, "wa_fallos", fallos)
        if not leer(s, "wa_caido_desde"):
            guardar(s, "wa_caido_desde", ahora.isoformat(timespec="seconds"))
        if fallos >= config.MONITOR_FALLOS_PARA_AVISAR:
            guardar(s, "wa_estado", "caido")
            if not avisado:
                desde = _fecha(leer(s, "wa_caido_desde"))
                cuerpo = (f"Info Mercado perdió la conexión con WhatsApp.\n\n"
                          f"Desde: {_hora(desde)}\nMotivo: {detalle}\n\n"
                          "Mientras siga así NO están entrando los mensajes de los corredores.\n\n"
                          + _como_reconectar()
                          + "\nCuando vuelva la conexión te llega otro mail.")
                if _mail(s, "[Info Mercado] WhatsApp desconectado", cuerpo):
                    guardar(s, "wa_aviso_caida", "1")
        elif previo == "desconocido":
            guardar(s, "wa_estado", "desconocido")

    _informe_periodico(s, ahora)
    s.commit()
    if leer(s, "wa_estado") != previo:
        log.info("monitor: WhatsApp %s → %s (%s)", previo, leer(s, "wa_estado"), detalle)
    return estado(s)


def _informe_periodico(s: Session, ahora: datetime) -> None:
    ultimo = _fecha(leer(s, "wa_ultimo_informe"))
    if ultimo is None:
        # Primer control: arranca a contar desde ahora, sin mandar nada.
        guardar(s, "wa_ultimo_informe", ahora.isoformat(timespec="seconds"))
        return
    dias = informe_dias(s)
    if ahora - ultimo < timedelta(days=dias):
        return
    conectado = leer(s, "wa_estado") == "conectado"
    cuerpo = (f"Control periódico (cada {dias} días) de la conexión de WhatsApp.\n\n"
              f"Estado: {'CONECTADO' if conectado else 'DESCONECTADO'}\n"
              f"Detalle: {leer(s, 'wa_detalle')}\n")
    if not conectado:
        cuerpo += f"Caído desde: {_hora(_fecha(leer(s, 'wa_caido_desde')))}\n\n" + _como_reconectar()
    asunto = f"[Info Mercado] Control de WhatsApp: {'conectado' if conectado else 'DESCONECTADO'}"
    if _mail(s, asunto, cuerpo):
        guardar(s, "wa_ultimo_informe", ahora.isoformat(timespec="seconds"))


def _duracion(d: timedelta) -> str:
    minutos = int(d.total_seconds() // 60)
    if minutos < 60:
        return f"{minutos} min"
    horas, minutos = divmod(minutos, 60)
    if horas < 48:
        return f"{horas} h {minutos} min"
    return f"{horas // 24} días {horas % 24} h"


# --------------------------------------------------------------------------- bucle

def _un_control() -> None:
    with SessionLocal() as s:
        controlar(s)


async def bucle() -> None:
    log.info("monitor: controlando WhatsApp cada %s s (instancia %s)", config.MONITOR_INTERVALO_SEG, config.EVOLUTION_INSTANCIA)
    await asyncio.sleep(15)  # dar tiempo a que Evolution arranque si se levantaron juntos
    while True:
        try:
            await asyncio.to_thread(_un_control)
        except Exception:  # noqa: BLE001 — el bucle no puede morir por un error puntual
            log.exception("monitor: error en el control")
        await asyncio.sleep(config.MONITOR_INTERVALO_SEG)
