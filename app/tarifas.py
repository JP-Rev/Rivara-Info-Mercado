"""Tarifa de referencia en PDF (la que se publica en enero y en abril) y recordatorio por mail.

El PDF trae "km valor" en columnas (1 a 1.500 km), la fecha ("31 ENERO 2026") y el
valor de estadía. Se carga como una tarifa más ("Catac Enero 26"), sin descuento:
el descuento se aplica desde la app (ajuste mercado_tarifa_descuento_pct).

Las tarifas que vienen de PDF se recuerdan en el ajuste "tarifas_pdf": al volver a
subir la planilla de seguimiento no se borran ni se pisan.
"""
from __future__ import annotations

import io
import json
import logging
import re
from datetime import date, datetime

from sqlalchemy import delete
from sqlalchemy.orm import Session

from . import correo
from .models import Tarifa
from .monitor import _ahora, guardar, leer, normalizar_destinatarios

log = logging.getLogger(__name__)

MAX_PDF = 20 * 1024 * 1024
MESES = ["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO", "AGOSTO",
         "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"]
FECHAS_AVISO_DEFECTO = "10/01, 10/04"
HORA_AVISO = 9  # a partir de las 09:00 del día del aviso

# "1.001   94.805,79": km (con punto de miles desde 1.000) y pesos con coma decimal.
_RE_PAR = re.compile(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})?)\s+(\d{1,3}(?:\.\d{3})*,\d{2})(?!\d)")
_RE_FECHA = re.compile(r"(\d{1,2})\s+(" + "|".join(MESES) + r"|SETIEMBRE)\s+(\d{4})")
_RE_ESTADIA = re.compile(r"estad[íi]a\s*:?\s*\$?\s*(\d{1,3}(?:\.\d{3})*(?:,\d{2})?)", re.I)


class TarifaError(ValueError):
    pass


def _pesos(txt: str) -> float:
    return float(txt.replace(".", "").replace(",", "."))


def leer_pdf(datos: bytes) -> dict:
    """Saca km → pesos, la fecha y la estadía del PDF de la tarifa de referencia."""
    from pypdf import PdfReader

    if len(datos) > MAX_PDF:
        raise TarifaError("El PDF supera los 20 MB.")
    try:
        lector = PdfReader(io.BytesIO(datos))
        texto = "\n".join(p.extract_text() or "" for p in lector.pages[:30])
    except Exception as e:  # noqa: BLE001 — cualquier cosa que no sea un PDF legible
        raise TarifaError(f"No se pudo leer el PDF: {e}") from None
    valores: dict[int, float] = {}
    for km, pesos in _RE_PAR.findall(texto):
        valores[int(km.replace(".", ""))] = _pesos(pesos)
    if len(valores) < 100:
        raise TarifaError("No se encontró la tabla de km y pesos: ¿es el PDF de la tarifa de referencia?")
    maximo = max(valores)
    faltan = [k for k in range(1, maximo + 1) if k not in valores]
    if faltan:
        raise TarifaError(f"Faltan valores en la tabla (km {', '.join(map(str, faltan[:5]))}"
                          f"{'…' if len(faltan) > 5 else ''}). No se cargó nada.")
    orden = [valores[k] for k in range(1, maximo + 1)]
    caidas = [k + 2 for k, (a, b) in enumerate(zip(orden, orden[1:])) if b < a * 0.98]
    if caidas:
        raise TarifaError(f"La tabla no se leyó bien (el valor baja en el km {caidas[0]}). No se cargó nada.")
    m = _RE_FECHA.search(texto.upper())
    fecha = None
    if m:
        mes = 9 if m.group(2) == "SETIEMBRE" else MESES.index(m.group(2)) + 1
        try:
            fecha = date(int(m.group(3)), mes, int(m.group(1)))
        except ValueError:
            fecha = None
    e = _RE_ESTADIA.search(texto)
    return {"valores": valores, "fecha": fecha, "estadia": _pesos(e.group(1)) if e else None}


def nombre_para(fecha: date | None) -> str:
    if not fecha:
        return f"Tarifa {_ahora():%d/%m/%Y}"
    return f"Catac {MESES[fecha.month - 1].capitalize()} {fecha:%y}"


def nombres_pdf(s: Session) -> set[str]:
    try:
        return set(json.loads(leer(s, "tarifas_pdf") or "[]"))
    except ValueError:
        return set()


def estadias(s: Session) -> dict[str, float]:
    try:
        return json.loads(leer(s, "tarifas_estadia") or "{}")
    except ValueError:
        return {}


def descartadas(s: Session) -> set[str]:
    """Tarifas borradas a mano: al volver a subir la planilla no se recargan."""
    try:
        return set(json.loads(leer(s, "tarifas_descartadas") or "[]"))
    except ValueError:
        return set()


def _guardar_lista(s: Session, clave: str, valores: set[str]) -> None:
    guardar(s, clave, json.dumps(sorted(valores), ensure_ascii=False))


def borrar(s: Session, nombres: list[str]) -> list[str]:
    """Borra tarifas (nunca la que usa Mercado diario). Devuelve las que borró."""
    en_uso = leer(s, "mercado_tarifa")
    existentes = {n for n, in s.query(Tarifa.nombre).distinct()}
    if en_uso in nombres:
        raise TarifaError(f"«{en_uso}» es la tarifa que usa Mercado diario: elegí otra antes de borrarla.")
    borrar_ = sorted(set(nombres) & existentes)
    if not borrar_:
        return []
    s.execute(delete(Tarifa).where(Tarifa.nombre.in_(borrar_)))
    _guardar_lista(s, "tarifas_descartadas", descartadas(s) | set(borrar_))
    _guardar_lista(s, "tarifas_pdf", nombres_pdf(s) - set(borrar_))
    est = {k: v for k, v in estadias(s).items() if k not in borrar_}
    guardar(s, "tarifas_estadia", json.dumps(est, ensure_ascii=False))
    s.commit()
    log.info("tarifas: borradas %s", ", ".join(borrar_))
    return borrar_


def importar_pdf(s: Session, datos: bytes, usar: bool = True, nombre: str | None = None) -> dict:
    leido = leer_pdf(datos)
    nombre = (nombre or "").strip()[:80] or nombre_para(leido["fecha"])
    reemplaza = bool(s.query(Tarifa).filter(Tarifa.nombre == nombre).count())
    s.execute(delete(Tarifa).where(Tarifa.nombre == nombre))
    s.add_all(Tarifa(nombre=nombre, km=km, pesos=v) for km, v in leido["valores"].items())
    guardar(s, "tarifas_pdf", json.dumps(sorted(nombres_pdf(s) | {nombre}), ensure_ascii=False))
    _guardar_lista(s, "tarifas_descartadas", descartadas(s) - {nombre})  # cargarla de nuevo la recupera
    if leido["estadia"] is not None:
        est = estadias(s)
        est[nombre] = leido["estadia"]
        guardar(s, "tarifas_estadia", json.dumps(est, ensure_ascii=False))
    ahora = _ahora()
    guardar(s, "tarifas_ultima_carga", ahora.isoformat(timespec="seconds"))
    if usar:
        guardar(s, "mercado_tarifa", nombre)
    s.commit()
    return {"tarifa": nombre, "reemplazo": reemplaza, "km_max": max(leido["valores"]),
            "fecha": leido["fecha"].isoformat() if leido["fecha"] else None, "estadia": leido["estadia"],
            "en_uso": usar, "primero": leido["valores"][1], "ultimo": leido["valores"][max(leido["valores"])]}


# --------------------------------------------------------------------------- recordatorio

def destinatarios(s: Session) -> list[str]:
    return [d for d in (leer(s, "tarifas_aviso_destinatarios") or "").split(",") if d]


def fechas_aviso(s: Session) -> list[tuple[int, int]]:
    """[(día, mes)] de "10/01, 10/04"."""
    return _parsear_fechas(leer(s, "tarifas_aviso_fechas", FECHAS_AVISO_DEFECTO) or "")


def _parsear_fechas(texto: str) -> list[tuple[int, int]]:
    res = []
    for parte in re.split(r"[,;\s]+", texto.strip()):
        if not parte:
            continue
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", parte)
        if not m:
            raise TarifaError(f"«{parte}» no es una fecha dd/mm.")
        dia, mes = int(m.group(1)), int(m.group(2))
        try:
            date(2024, mes, dia)  # año bisiesto: acepta 29/02
        except ValueError:
            raise TarifaError(f"«{parte}» no es una fecha válida.") from None
        if (dia, mes) not in res:
            res.append((dia, mes))
    if len(res) > 12:
        raise TarifaError("Hasta 12 fechas.")
    return sorted(res, key=lambda x: (x[1], x[0]))


def ajustes_aviso(s: Session) -> dict:
    hoy = _ahora().date()
    proximas = []
    for dia, mes in fechas_aviso(s):
        for anio in (hoy.year, hoy.year + 1):
            try:
                d = date(anio, mes, dia)
            except ValueError:
                continue
            if d >= hoy:
                proximas.append(d)
                break
    return {"destinatarios": destinatarios(s), "fechas": ", ".join(f"{d:02d}/{m:02d}" for d, m in fechas_aviso(s)),
            "proximo": min(proximas).isoformat() if proximas else None,
            "ultimo_aviso": leer(s, "tarifas_aviso_ultimo"), "ultima_carga": leer(s, "tarifas_ultima_carga"),
            "correo_configurado": correo.configurado()}


def cambiar_aviso(s: Session, destinatarios_txt: str | None = None, fechas: str | None = None) -> None:
    if destinatarios_txt is not None:
        try:
            lista = normalizar_destinatarios(destinatarios_txt)
        except ValueError as e:
            raise TarifaError(str(e)) from None
        guardar(s, "tarifas_aviso_destinatarios", ",".join(lista))
    if fechas is not None:
        lista = _parsear_fechas(fechas)
        guardar(s, "tarifas_aviso_fechas", ", ".join(f"{d:02d}/{m:02d}" for d, m in lista))


def _cuerpo(fecha_aviso: date) -> str:
    return (
        "Hola,\n\n"
        f"Hoy {fecha_aviso:%d/%m} toca revisar la tarifa de referencia de fletes (se actualiza en enero y en abril).\n\n"
        "Para cargarla en Info Mercado:\n"
        "  1. Descargá el PDF de la tarifa de referencia nueva (sin descuento).\n"
        "  2. Entrá a Info Mercado → Tarifario → «Cargar tarifa (PDF)» y subilo.\n"
        "  3. Revisá el descuento (%) en la misma pantalla.\n\n"
        "Cuando la cargues, la app la usa para el flete de Mercado diario y el cotizador.\n"
    )


def _enviar(s: Session, asunto: str, cuerpo: str) -> None:
    para = destinatarios(s)
    if not para:
        raise TarifaError("Cargá al menos un destinatario para el recordatorio.")
    if not correo.configurado():
        raise TarifaError("El correo no está configurado (SMTP_HOST).")
    correo.enviar(para, asunto, cuerpo + "\n--\nInfo Mercado · recordatorio automático. "
                                          "Los destinatarios y las fechas se cambian en Tarifario.\n")


def mail_de_prueba(s: Session) -> None:
    _enviar(s, "[Info Mercado] Prueba del recordatorio de tarifas", _cuerpo(_ahora().date()))


def revisar(s: Session, ahora: datetime | None = None) -> bool:
    """Manda el recordatorio si hoy (o hace pocos días, si la app estuvo apagada) toca uno
    que todavía no se mandó. Devuelve True si mandó."""
    ahora = ahora or _ahora()
    hoy = ahora.date()
    pendiente = None
    for dia, mes in fechas_aviso(s):
        try:
            d = date(hoy.year, mes, dia)
        except ValueError:
            continue
        if d <= hoy and (hoy - d).days <= 7 and (d < hoy or ahora.hour >= HORA_AVISO):
            pendiente = d
    if not pendiente or leer(s, "tarifas_aviso_ultimo") == pendiente.isoformat():
        return False
    if not destinatarios(s) or not correo.configurado():
        return False
    try:
        _enviar(s, f"[Info Mercado] Actualizar la tarifa de fletes ({pendiente:%d/%m})", _cuerpo(pendiente))
    except Exception as e:  # noqa: BLE001 — se reintenta en el próximo control
        log.warning("tarifas: no se pudo mandar el recordatorio: %s", e)
        return False
    guardar(s, "tarifas_aviso_ultimo", pendiente.isoformat())
    s.commit()
    log.info("tarifas: recordatorio del %s enviado a %s", pendiente, ", ".join(destinatarios(s)))
    return True
