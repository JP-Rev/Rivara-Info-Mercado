"""Dólar BNA divisa (venta): lectura, guardado y bucle de actualización.

Se lee de la página pública del Banco Nación (solapa Divisas, fila "Dolar
U.S.A"), igual que Rivara-CotizacionBNA. Cada fecha publicada queda en la
tabla `dolar`; cada cotización se convierte con el dólar de su fecha (o el
último publicado antes). Lo anterior al primer valor guardado queda sin
convertir hasta que se cargue el histórico.

Horario: desde DOLAR_HORA_DESDE (14 h) se consulta cada DOLAR_INTERVALO_MIN
(30 min) hasta que el BNA publique la fecha del día; ahí para hasta el día
hábil siguiente. Sábados y domingos el BNA no publica: no se consulta.
"""
from __future__ import annotations

import asyncio
import bisect
import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
from urllib.request import Request, urlopen

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .db import SessionLocal
from .models import Dolar
from .monitor import _ahora, guardar, leer

log = logging.getLogger("uvicorn.error")

_RE_FECHA = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_RE_SOLAPA = r"<div[^>]*\bid\s*=\s*[\"']{}[\"']"
_SOLAPAS = "billetes|divisas|titulos|cheques|monedas"


class DolarError(RuntimeError):
    pass


class _LectorTablas(HTMLParser):
    """Tablas del fragmento como listas de filas de textos de celda."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tablas: list[list[list[str]]] = []
        self._tabla = self._fila = self._celda = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._tabla = []
        elif tag == "tr" and self._tabla is not None:
            self._fila = []
        elif tag in ("td", "th") and self._fila is not None:
            self._celda = []

    def _cerrar_celda(self):
        if self._celda is not None:
            self._fila.append(" ".join("".join(self._celda).split()))
            self._celda = None

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._fila is not None:
            self._cerrar_celda()
        elif tag == "tr" and self._fila is not None:
            self._cerrar_celda()
            self._tabla.append(self._fila)
            self._fila = None
        elif tag == "table" and self._tabla is not None:
            self.tablas.append(self._tabla)
            self._tabla = None

    def handle_data(self, data):
        if self._celda is not None:
            self._celda.append(data)


def _numero(texto: str) -> Decimal:
    v = unescape(texto).replace("$", "").replace(" ", "").strip()
    if "," in v:
        v = v.replace(".", "").replace(",", ".")
    try:
        return Decimal(v)
    except InvalidOperation:
        raise DolarError(f"valor con formato inesperado: {texto!r}") from None


def leer_pagina(html: str) -> tuple[date, Decimal, Decimal]:
    """(fecha publicada, compra, venta) del dólar en la solapa Divisas."""
    m = re.search(_RE_SOLAPA.format("divisas"), html, re.I)
    if not m:
        raise DolarError("no está la solapa Divisas en la página del BNA (¿cambió el sitio?)")
    fragmento = html[m.end():]
    fin = re.search(_RE_SOLAPA.format(f"(?:{_SOLAPAS})"), fragmento, re.I)
    if fin:
        fragmento = fragmento[:fin.start()]
    lector = _LectorTablas()
    lector.feed(fragmento)
    if not lector.tablas:
        raise DolarError("la solapa Divisas no tiene tabla")
    tabla = lector.tablas[0]

    fechas = [f.group(0) for fila in tabla for celda in fila if (f := _RE_FECHA.search(celda))]
    if not fechas:
        raise DolarError("no se pudo leer la fecha publicada")
    try:
        fecha = datetime.strptime(fechas[0], "%d/%m/%Y").date()
    except ValueError:
        raise DolarError(f"fecha publicada inválida: {fechas[0]}") from None

    for fila in tabla:
        if fila and unescape(fila[0]).lower().replace("ó", "o").startswith("dolar u.s.a"):
            if len(fila) < 3:
                raise DolarError(f"la fila del dólar no tiene compra y venta: {fila!r}")
            compra, venta = _numero(fila[1]), _numero(fila[2])
            break
    else:
        raise DolarError("no está la fila «Dolar U.S.A» en Divisas")

    if compra <= 0 or venta <= 0 or venta < compra:
        raise DolarError(f"valores no válidos: compra {compra}, venta {venta}")
    return fecha, compra, venta


def descargar() -> str:
    req = Request(config.DOLAR_URL, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-AR,es;q=0.9",
    })
    with urlopen(req, timeout=30) as r:  # noqa: S310 — URL fija de config
        return r.read().decode(r.headers.get_content_charset() or "utf-8", errors="replace")


def actualizar(s: Session, ahora: datetime | None = None, html: str | None = None) -> dict:
    """Consulta el BNA y guarda la fecha publicada. Nunca lanza: deja el error en ajustes."""
    ahora = ahora or _ahora()
    guardar(s, "dolar_ultimo_control", ahora.isoformat(timespec="seconds"))
    try:
        fecha, compra, venta = leer_pagina(html if html is not None else descargar())
        if fecha > ahora.date():
            raise DolarError(f"el BNA publica una fecha futura ({fecha:%d/%m/%Y})")
    except Exception as e:  # noqa: BLE001
        detalle = str(e) if isinstance(e, DolarError) else f"no se pudo consultar el BNA: {e}"
        guardar(s, "dolar_ultimo_error", detalle)
        s.commit()
        log.warning("dolar: %s", detalle)
        return estado(s, ahora)
    fila = s.get(Dolar, fecha)
    if fila is None:
        fila = Dolar(fecha=fecha)
        s.add(fila)
    if fila.venta is None or Decimal(str(fila.venta)) != venta or fila.fuente != "bna":
        fila.compra, fila.venta, fila.fuente, fila.leido_en = compra, venta, "bna", ahora
        log.info("dolar: BNA divisa %s venta %s", fecha.strftime("%d/%m/%Y"), venta)
    guardar(s, "dolar_ultimo_error", "")
    s.commit()
    return estado(s, ahora)


def estado(s: Session, ahora: datetime | None = None) -> dict:
    ahora = ahora or _ahora()
    u = s.scalars(select(Dolar).order_by(Dolar.fecha.desc()).limit(1)).first()
    return {
        "fecha": u.fecha.isoformat() if u else None,
        "venta": float(u.venta) if u else None,
        "compra": float(u.compra) if u and u.compra is not None else None,
        "leido_en": u.leido_en.isoformat(timespec="minutes") if u and u.leido_en else None,
        "es_de_hoy": bool(u and u.fecha == ahora.date()),
        "ultimo_control": leer(s, "dolar_ultimo_control"),
        "error": leer(s, "dolar_ultimo_error") or None,
    }


class Conversor:
    """Dólar de la fecha de cada cotización: el publicado ese día o el último anterior."""

    def __init__(self, s: Session):
        filas = s.execute(select(Dolar.fecha, Dolar.venta).order_by(Dolar.fecha)).all()
        self._fechas = [f for f, _ in filas]
        self._valores = [float(v) for _, v in filas]

    def para(self, cuando: datetime | date | None) -> tuple[date, float] | None:
        if cuando is None or not self._fechas:
            return None
        d = cuando.date() if isinstance(cuando, datetime) else cuando
        i = bisect.bisect_right(self._fechas, d) - 1
        return (self._fechas[i], self._valores[i]) if i >= 0 else None


# ---- horario ----

def _proximo_dia_habil(t: datetime) -> datetime:
    d = t.date() + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return datetime.combine(d, datetime.min.time()).replace(hour=config.DOLAR_HORA_DESDE)


def siguiente_espera(t: datetime, publicada: date | None) -> float:
    """Segundos hasta la próxima consulta."""
    inicio = t.replace(hour=config.DOLAR_HORA_DESDE, minute=0, second=0, microsecond=0)
    if t.weekday() >= 5 or publicada == t.date():
        return (_proximo_dia_habil(t) - t).total_seconds()
    if t < inicio:
        return (inicio - t).total_seconds()
    return config.DOLAR_INTERVALO_MIN * 60.0


def toca_consultar(t: datetime, publicada: date | None) -> bool:
    return t.weekday() < 5 and t.hour >= config.DOLAR_HORA_DESDE and publicada != t.date()


def _una_vuelta(primera: bool) -> float:
    with SessionLocal() as s:
        ahora = _ahora()
        est = estado(s, ahora)
        publicada = date.fromisoformat(est["fecha"]) if est["fecha"] else None
        # Al arrancar se consulta siempre una vez, para tener un valor a la vista.
        if primera or toca_consultar(ahora, publicada):
            est = actualizar(s, ahora)
            publicada = date.fromisoformat(est["fecha"]) if est["fecha"] else None
        return siguiente_espera(_ahora(), publicada)


async def bucle() -> None:
    log.info("dolar: BNA divisa venta, desde las %02d:00 cada %s min hasta que publique el día",
             config.DOLAR_HORA_DESDE, config.DOLAR_INTERVALO_MIN)
    primera = True
    while True:
        espera = config.DOLAR_INTERVALO_MIN * 60.0
        try:
            espera = await asyncio.to_thread(_una_vuelta, primera)
            primera = False
        except Exception:  # noqa: BLE001 — el bucle no puede morir por un error puntual
            log.exception("dolar: error en la actualización")
        await asyncio.sleep(max(60, espera))
