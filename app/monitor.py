"""Control de la conexión de WhatsApp en Evolution API, con avisos por mail.

- Consulta el estado de la instancia una vez por hora, todo el día (MONITOR_HORA_DESDE/HASTA lo acotan).
- Si falla, repite cada 10 minutos; con MONITOR_FALLOS_PARA_AVISAR fallos
  seguidos manda "WhatsApp desconectado". Cuando vuelve, manda "WhatsApp reconectado".
- Si dice conectado pero no entra ningún mensaje en MONITOR_SILENCIO_HORAS
  (días hábiles), manda "no entran mensajes": la sesión quedó colgada y se
  arregla reiniciando el contenedor de Evolution.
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

# Hora (Argentina) del último webhook de Evolution. En memoria: al reiniciar la
# app arranca a contar de nuevo, así un reinicio no dispara un aviso falso.
_ultimo_webhook: datetime | None = None


def registrar_webhook(t: datetime | None = None) -> None:
    global _ultimo_webhook
    _ultimo_webhook = t or _ahora()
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
        "ultimo_mensaje": _ultimo_webhook.isoformat(timespec="seconds") if _ultimo_webhook else None,
        "silencio_desde": leer(s, "wa_silencio_desde") if leer(s, "wa_aviso_silencio") == "1" else None,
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

    if ok:
        _controlar_silencio(s, ahora)

    _informe_periodico(s, ahora)
    s.commit()
    if leer(s, "wa_estado") != previo:
        log.info("monitor: WhatsApp %s → %s (%s)", previo, leer(s, "wa_estado"), detalle)
    return estado(s)


def silencio(ahora: datetime) -> timedelta | None:
    """Tiempo sin mensajes que cuenta para el aviso (None si no corresponde controlar).

    Solo de lunes a viernes, y sin contar antes de MONITOR_SILENCIO_DESDE: el
    lunes a las 11 con 3 h de umbral avisa si no entró nada desde las 8.
    """
    global _ultimo_webhook
    if config.MONITOR_SILENCIO_HORAS <= 0 or ahora.weekday() >= 5:
        return None
    if _ultimo_webhook is None:  # recién arrancó la app: empieza a contar ahora
        _ultimo_webhook = ahora
    inicio = ahora.replace(hour=config.MONITOR_SILENCIO_DESDE, minute=0, second=0, microsecond=0)
    if ahora < inicio:
        return None
    return ahora - max(_ultimo_webhook, inicio)


def _controlar_silencio(s: Session, ahora: datetime) -> None:
    avisado = leer(s, "wa_aviso_silencio") == "1"
    sin = silencio(ahora)
    if sin is not None and sin >= timedelta(hours=config.MONITOR_SILENCIO_HORAS):
        if avisado:
            return
        desde = ahora - sin
        guardar(s, "wa_silencio_desde", desde.isoformat(timespec="seconds"))
        ultimo = f"El último entró el {_hora(_ultimo_webhook)}." if _ultimo_webhook and _ultimo_webhook < desde else ""
        cuerpo = (f"Evolution API dice que WhatsApp está conectado, pero desde las {_hora(desde)} "
                  f"({_duracion(sin)}) no entró ningún mensaje. {ultimo}\n\n"
                  "Suele pasar después de un corte de WhatsApp: la sesión queda «colgada».\n\n"
                  "Cómo arreglarlo (no hace falta escanear el QR):\n"
                  "  sudo docker restart evolution-api\n\n"
                  "Para verificar, en el log tiene que aparecer «CONNECTED TO WHATSAPP»:\n"
                  "  sudo docker logs --since 2m evolution-api 2>&1 | tail -20\n\n"
                  "Si es feriado o los corredores no mandaron nada, ignorá este aviso.\n"
                  "Cuando vuelvan a entrar mensajes te llega otro mail.")
        if _mail(s, "[Info Mercado] WhatsApp conectado pero no entran mensajes", cuerpo):
            guardar(s, "wa_aviso_silencio", "1")
        log.warning("monitor: %s sin mensajes de WhatsApp", _duracion(sin))
    elif avisado and _ultimo_webhook and _ultimo_webhook > _fecha(leer(s, "wa_silencio_desde")):
        if _mail(s, "[Info Mercado] Volvieron a entrar mensajes",
                 f"Volvieron a entrar mensajes de WhatsApp ({_hora(_ultimo_webhook)}).\n"
                 f"No entraba nada desde las {_hora(_fecha(leer(s, 'wa_silencio_desde')))}.\n\n"
                 "Los mensajes de ese período pueden faltar: si falta alguno, se puede importar el chat exportado."):
            guardar(s, "wa_aviso_silencio", "0")
            guardar(s, "wa_silencio_desde", None)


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

def en_horario(t: datetime) -> bool:
    """De MONITOR_HORA_DESDE a MONITOR_HORA_HASTA inclusive (por defecto 00:00 a 24:00: siempre)."""
    minutos = t.hour * 60 + t.minute
    return config.MONITOR_HORA_DESDE * 60 <= minutos <= config.MONITOR_HORA_HASTA * 60


def _hasta_el_horario(t: datetime) -> float:
    inicio = t.replace(hour=config.MONITOR_HORA_DESDE, minute=0, second=0, microsecond=0)
    if inicio <= t:
        inicio += timedelta(days=1)
    return (inicio - t).total_seconds()


def siguiente_espera(t: datetime, est: str, fallos: int) -> float:
    """Segundos hasta el próximo control."""
    if not en_horario(t):
        return _hasta_el_horario(t)
    if fallos and est != "caido":
        espera = config.MONITOR_REINTENTO_SEG  # confirmar el fallo antes de avisar
    else:
        espera = config.MONITOR_INTERVALO_SEG
    proximo = t + timedelta(seconds=espera)
    return espera if en_horario(proximo) else _hasta_el_horario(t)


def _un_control() -> float:
    with SessionLocal() as s:
        ahora = _ahora()
        if en_horario(ahora):
            controlar(s, ahora)
        try:
            from . import tarifas
            tarifas.revisar(s, ahora)
        except Exception:  # noqa: BLE001 — el recordatorio no puede frenar el control de WhatsApp
            log.exception("tarifas: error al revisar el recordatorio")
        return siguiente_espera(_ahora(), leer(s, "wa_estado", "desconocido"), int(leer(s, "wa_fallos", "0")))


async def bucle() -> None:
    log.info("monitor: controlando WhatsApp cada %s min de %02d:00 a %02d:00 (instancia %s)",
             config.MONITOR_INTERVALO_SEG // 60, config.MONITOR_HORA_DESDE, config.MONITOR_HORA_HASTA,
             config.EVOLUTION_INSTANCIA)
    await asyncio.sleep(15)  # dar tiempo a que Evolution arranque si se levantaron juntos
    while True:
        espera = config.MONITOR_INTERVALO_SEG
        try:
            espera = await asyncio.to_thread(_un_control)
        except Exception:  # noqa: BLE001 — el bucle no puede morir por un error puntual
            log.exception("monitor: error en el control")
        await asyncio.sleep(max(30, espera))
