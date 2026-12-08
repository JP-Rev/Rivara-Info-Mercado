"""API + interfaz web de Info Mercado."""

from __future__ import annotations

import csv
import io
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import config
from .db import Base, engine, get_session
from .evolution import extraer_mensajes
from .ingesta import guardar_mensaje, reprocesar
from .models import Cotizacion, Fuente, Mensaje
from .whatsapp_export import leer_export

Base.metadata.create_all(engine)

app = FastAPI(title="Rivara Info Mercado")
_basic = HTTPBasic(auto_error=False)
STATIC = Path(__file__).parent / "static"


def autenticar(cred: HTTPBasicCredentials | None = Depends(_basic)):
    if not config.APP_PASSWORD:
        return
    ok = cred is not None and secrets.compare_digest(cred.username, config.APP_USER) and secrets.compare_digest(
        cred.password, config.APP_PASSWORD
    )
    if not ok:
        raise HTTPException(401, "No autorizado", headers={"WWW-Authenticate": "Basic"})


# --------------------------------------------------------------------------- webhook


@app.post("/webhook/evolution")
@app.post("/webhook/evolution/{evento}")
async def webhook_evolution(request: Request, token: str = "", evento: str | None = None, s: Session = Depends(get_session)):
    if not config.WEBHOOK_TOKEN or not secrets.compare_digest(token, config.WEBHOOK_TOKEN):
        raise HTTPException(403, "token inválido")
    payload = await request.json()
    if evento and "event" not in payload:
        payload["event"] = evento
    resultado = []
    for m in extraer_mensajes(payload):
        fuente = s.scalar(select(Fuente).where(Fuente.jid == m["chat_jid"]))
        if fuente is None:
            fuente = Fuente(
                jid=m["chat_jid"],
                nombre=None if m["es_grupo"] else m["remitente"],
                corredor=None if m["es_grupo"] else m["remitente"],
                activo=config.AUTO_ACTIVAR_FUENTES,
            )
            s.add(fuente)
            s.commit()
        if not fuente.activo:
            resultado.append({"wa_id": m["wa_id"], "estado": "ignorado (fuente inactiva)"})
            continue
        msg, n = guardar_mensaje(
            s,
            texto=m["texto"],
            fecha=m["fecha"],
            corredor=fuente.corredor or fuente.nombre or m["remitente"],
            origen="evolution",
            remitente=m["remitente"],
            chat_jid=m["chat_jid"],
            wa_id=m["wa_id"],
        )
        s.commit()
        resultado.append({"wa_id": m["wa_id"], "estado": "duplicado" if msg is None else "ok", "cotizaciones": n})
    return {"procesados": resultado}


@app.get("/api/health")
def health(s: Session = Depends(get_session)):
    """Sin autenticación: lo usa el healthcheck de Docker. Verifica que la base abra."""
    try:
        s.execute(select(1))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"base inaccesible: {e}") from e
    return {"ok": True}


# --------------------------------------------------------------------------- API (con auth)



def _filtrar(q, grano, destino, corredor, moneda, desde, hasta, texto):
    if grano:
        q = q.where(Cotizacion.grano == grano)
    if destino:
        q = q.where(Cotizacion.destino.ilike(f"%{destino}%"))
    if corredor:
        q = q.where(Cotizacion.corredor == corredor)
    if moneda:
        q = q.where(Cotizacion.moneda == moneda)
    if desde:
        q = q.where(Cotizacion.fecha >= datetime.combine(desde, datetime.min.time()))
    if hasta:
        q = q.where(Cotizacion.fecha < datetime.combine(hasta + timedelta(days=1), datetime.min.time()))
    if texto:
        like = f"%{texto}%"
        q = q.where(or_(Cotizacion.linea_original.ilike(like), Cotizacion.entrega.ilike(like), Cotizacion.calidad.ilike(like)))
    return q


def _consulta(grano, destino, corredor, moneda, desde, hasta, texto, ultimas):
    q = _filtrar(select(Cotizacion), grano, destino, corredor, moneda, desde, hasta, texto)
    if ultimas:
        # Solo la cotización más reciente por corredor + grano + destino + entrega + calidad + moneda.
        rn = (
            func.row_number()
            .over(
                partition_by=(Cotizacion.corredor, Cotizacion.grano, Cotizacion.destino, Cotizacion.entrega,
                              Cotizacion.calidad, Cotizacion.moneda, Cotizacion.cosecha),
                order_by=(Cotizacion.fecha.desc(), Cotizacion.id.desc()),
            )
            .label("rn")
        )
        sub = _filtrar(select(Cotizacion.id, rn), grano, destino, corredor, moneda, desde, hasta, texto).subquery()
        q = select(Cotizacion).where(Cotizacion.id.in_(select(sub.c.id).where(sub.c.rn == 1)))
    return q


def _fila(c: Cotizacion, incluir_mensaje: bool = True) -> dict:
    d = {
        "id": c.id,
        "fecha": c.fecha.isoformat(sep=" ", timespec="minutes"),
        "corredor": c.corredor,
        "grano": c.grano,
        "destino": c.destino,
        "precio": float(c.precio),
        "precio_hasta": float(c.precio_hasta) if c.precio_hasta is not None else None,
        "moneda": c.moneda,
        "plazo_pago": c.plazo_pago,
        "entrega": c.entrega,
        "cosecha": c.cosecha,
        "calidad": c.calidad,
        "observaciones": c.observaciones,
        "linea_original": c.linea_original,
        "mensaje_id": c.mensaje_id,
    }
    if incluir_mensaje:
        d["mensaje_original"] = c.mensaje.texto
    return d


@app.get("/api/cotizaciones", dependencies=[Depends(autenticar)])
def listar_cotizaciones(
    grano: str | None = None, destino: str | None = None, corredor: str | None = None,
    moneda: str | None = None, desde: date | None = None, hasta: date | None = None,
    q: str | None = None, ultimas: bool = False, limit: int = 200, offset: int = 0,
    s: Session = Depends(get_session),
):
    consulta = _consulta(grano, destino, corredor, moneda, desde, hasta, q, ultimas)
    total = s.scalar(select(func.count()).select_from(consulta.subquery()))
    filas = s.scalars(
        consulta.order_by(Cotizacion.fecha.desc(), Cotizacion.id).limit(min(limit, 1000)).offset(offset)
    ).all()
    return {"total": total, "items": [_fila(c) for c in filas]}


@app.get("/api/cotizaciones.csv", dependencies=[Depends(autenticar)])
def exportar_csv(
    grano: str | None = None, destino: str | None = None, corredor: str | None = None,
    moneda: str | None = None, desde: date | None = None, hasta: date | None = None,
    q: str | None = None, ultimas: bool = False, s: Session = Depends(get_session),
):
    consulta = _consulta(grano, destino, corredor, moneda, desde, hasta, q, ultimas).order_by(Cotizacion.fecha.desc())
    buf = io.StringIO()
    buf.write("﻿")  # BOM para que Excel abra bien los acentos
    w = csv.writer(buf, delimiter=";")
    cols = ["fecha", "corredor", "grano", "destino", "precio", "precio_hasta", "moneda", "plazo_pago",
            "entrega", "cosecha", "calidad", "observaciones", "linea_original", "mensaje_original"]
    w.writerow(cols)
    for c in s.scalars(consulta.limit(100_000)):
        d = _fila(c)
        w.writerow([str(d[k]).replace(".", ",") if k in ("precio", "precio_hasta") and d[k] is not None else d[k] for k in cols])
    nombre = f"cotizaciones_{date.today():%Y%m%d}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


@app.get("/api/opciones", dependencies=[Depends(autenticar)])
def opciones(s: Session = Depends(get_session)):
    def distintos(col):
        return [v for v in s.scalars(select(col).distinct().order_by(col)) if v]

    return {
        "granos": distintos(Cotizacion.grano),
        "corredores": distintos(Cotizacion.corredor),
        "destinos": distintos(Cotizacion.destino),
    }


@app.get("/api/mensajes", dependencies=[Depends(autenticar)])
def listar_mensajes(tipo: str | None = None, corredor: str | None = None, limit: int = 100, offset: int = 0,
                    s: Session = Depends(get_session)):
    q = select(Mensaje)
    if tipo:
        q = q.where(Mensaje.tipo == tipo)
    if corredor:
        q = q.where(Mensaje.corredor == corredor)
    total = s.scalar(select(func.count()).select_from(q.subquery()))
    msgs = s.scalars(q.order_by(Mensaje.fecha.desc()).limit(min(limit, 500)).offset(offset)).all()
    return {
        "total": total,
        "items": [
            {"id": m.id, "fecha": m.fecha.isoformat(sep=" ", timespec="minutes"), "corredor": m.corredor,
             "remitente": m.remitente, "tipo": m.tipo, "texto": m.texto, "origen": m.origen}
            for m in msgs
        ],
    }


@app.get("/api/mensajes/{mensaje_id}", dependencies=[Depends(autenticar)])
def ver_mensaje(mensaje_id: int, s: Session = Depends(get_session)):
    m = s.get(Mensaje, mensaje_id)
    if not m:
        raise HTTPException(404)
    return {
        "id": m.id, "fecha": m.fecha.isoformat(sep=" ", timespec="minutes"), "corredor": m.corredor,
        "texto": m.texto, "tipo": m.tipo, "cotizaciones": [_fila(c, False) for c in m.cotizaciones],
    }


class FuenteCambio(BaseModel):
    activo: bool | None = None
    corredor: str | None = None


@app.get("/api/fuentes", dependencies=[Depends(autenticar)])
def listar_fuentes(s: Session = Depends(get_session)):
    return [
        {"id": f.id, "jid": f.jid, "nombre": f.nombre, "corredor": f.corredor, "activo": f.activo,
         "creado_en": f.creado_en.isoformat(sep=" ", timespec="minutes") if f.creado_en else None}
        for f in s.scalars(select(Fuente).order_by(Fuente.activo.desc(), Fuente.creado_en.desc()))
    ]


@app.patch("/api/fuentes/{fuente_id}", dependencies=[Depends(autenticar)])
def cambiar_fuente(fuente_id: int, cambio: FuenteCambio, s: Session = Depends(get_session)):
    f = s.get(Fuente, fuente_id)
    if not f:
        raise HTTPException(404)
    if cambio.activo is not None:
        f.activo = cambio.activo
    if cambio.corredor is not None:
        f.corredor = cambio.corredor.strip() or None
    s.commit()
    return {"ok": True}


@app.post("/api/reprocesar", dependencies=[Depends(autenticar)])
def api_reprocesar(s: Session = Depends(get_session)):
    return reprocesar(s)


@app.post("/api/importar", dependencies=[Depends(autenticar)])
async def importar(
    archivo: UploadFile = File(...),
    corredor: str = Form(""),
    excluir: str = Form(""),
    s: Session = Depends(get_session),
):
    """Importa un chat exportado de WhatsApp (.txt).

    - corredor: nombre a mostrar; si queda vacío se usa el nombre de cada remitente.
    - excluir: remitentes a ignorar separados por coma (p. ej. tus propios mensajes).
    """
    contenido = (await archivo.read()).decode("utf-8-sig", errors="replace")
    excluidos = {e.strip().lower() for e in excluir.split(",") if e.strip()}
    nuevos = dup = filas = 0
    for m in leer_export(contenido):
        if not m.remitente or m.remitente.lower() in excluidos:
            continue
        msg, n = guardar_mensaje(
            s, texto=m.texto, fecha=m.fecha, corredor=corredor.strip() or m.remitente,
            origen="importacion", remitente=m.remitente,
        )
        if msg is None:
            dup += 1
        else:
            nuevos += 1
            filas += n
        if (nuevos + dup) % 2000 == 0:
            s.commit()
    s.commit()
    return {"mensajes_nuevos": nuevos, "duplicados": dup, "cotizaciones": filas}


@app.get("/", dependencies=[Depends(autenticar)])
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


# CSS de la base visual y el logo (sin datos: no piden autenticación).
app.mount("/static", StaticFiles(directory=STATIC), name="static")
