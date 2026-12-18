"""API + interfaz web de Info Mercado."""

from __future__ import annotations

import asyncio
import csv
import contextlib
import io
import logging
import secrets
from urllib.parse import urlsplit
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.orm import Session, object_session

from . import auth, compradores, config, correo, dolar, estadisticas, mercado, monitor, nombres, tarifas
from .db import Base, engine, get_session, migrar
from .evolution import extraer_mensajes
from .ingesta import generar_cotizaciones, guardar_mensaje, reprocesar
from .models import Cotizacion, Fuente, Mensaje
from .parser.diccionarios import GRANOS
from .whatsapp_export import leer_export

migrar()

log = logging.getLogger("uvicorn.error")
@contextlib.asynccontextmanager
async def ciclo_de_vida(_app):
    # El control de WhatsApp corre dentro de la app (un solo proceso uvicorn).
    tarea = asyncio.create_task(monitor.bucle()) if config.EVOLUTION_API_KEY else None
    if tarea is None:
        log.warning("monitor: EVOLUTION_API_KEY vacío, el control de WhatsApp queda apagado")
    tarea_dolar = asyncio.create_task(dolar.bucle()) if config.DOLAR_ACTIVO else None
    yield
    for t in (tarea, tarea_dolar):
        if t:
            t.cancel()


app = FastAPI(title="Rivara Info Mercado", lifespan=ciclo_de_vida)
STATIC = Path(__file__).parent / "static"
_NO_CACHE = {"Cache-Control": "no-cache"}

# Quién puede qué: cualquier usuario del portal con la app asignada consulta;
# importar, reprocesar, activar fuentes y configurar es de los admin del portal.
usuario_requerido = Depends(auth.requiere_usuario)
admin_requerido = Depends(auth.requiere_admin)  # administrador del portal
puede_fuentes = Depends(auth.requiere_permiso("fuentes"))
puede_cotizaciones = Depends(auth.requiere_permiso("cotizaciones"))
puede_tarifario = Depends(auth.requiere_permiso("tarifario"))
puede_compradores = Depends(auth.requiere_permiso("compradores"))
puede_configuracion = Depends(auth.requiere_permiso("configuracion"))


@app.middleware("http")
async def mismo_origen(request: Request, call_next):
    """Defensa CSRF: una escritura con cookie tiene que venir de esta misma app.

    SameSite=Lax no alcanza: para el navegador, otra app del mismo servidor en
    otro puerto (p. ej. :1003) es «el mismo sitio».
    """
    if request.method not in ("GET", "HEAD", "OPTIONS") and auth.COOKIE in request.cookies:
        origen = request.headers.get("origin")
        if origen and urlsplit(origen).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Origen no permitido."}, status_code=403)
    return await call_next(request)


# --------------------------------------------------------------------------- webhook

_grupos_consultados: set[str] = set()

@app.post("/webhook/evolution")
@app.post("/webhook/evolution/{evento}")
async def webhook_evolution(request: Request, token: str = "", evento: str | None = None, s: Session = Depends(get_session)):
    if not config.WEBHOOK_TOKEN or not secrets.compare_digest(token, config.WEBHOOK_TOKEN):
        raise HTTPException(403, "token inválido")
    payload = await request.json()
    monitor.registrar_webhook()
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
        if not nombres.nombre_util(fuente.nombre, fuente.jid):
            # Fuente sin "Nombre en WhatsApp": el grupo (o comunidad) se consulta a
            # Evolution una vez por arranque; el contacto toma el nombre del mensaje.
            if m["es_grupo"]:
                if config.EVOLUTION_API_KEY and fuente.jid not in _grupos_consultados:
                    _grupos_consultados.add(fuente.jid)
                    try:
                        fuente.nombre = await asyncio.to_thread(nombres.nombre_grupo, fuente.jid) or fuente.nombre
                    except nombres.EvolutionError as e:
                        log.info("webhook: no se pudo leer el nombre del grupo: %s", e)
            else:
                fuente.nombre = nombres.nombre_util(m["remitente"], fuente.jid) or fuente.nombre
        s.commit()
        if not fuente.activo:
            log.info("webhook: chat %s inactivo, mensaje descartado (activalo en Fuentes)", fuente.id)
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
        log.info("webhook: chat %s → %s, %d cotizaciones", fuente.id, "duplicado" if msg is None else "guardado", n)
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



def _filtrar(q, grano, destino, corredor, moneda, desde, hasta, texto, modalidad=None):
    if modalidad in ("precio", "a_fijar"):
        q = q.where(Cotizacion.modalidad == modalidad)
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
        q = q.where(or_(Cotizacion.linea_original.ilike(like), Cotizacion.entrega.ilike(like), Cotizacion.calidad.ilike(like),
                        Cotizacion.referencia.ilike(like), Cotizacion.fijacion.ilike(like)))
    return q


def _consulta(grano, destino, corredor, moneda, desde, hasta, texto, ultimas, modalidad=None):
    q = _filtrar(select(Cotizacion), grano, destino, corredor, moneda, desde, hasta, texto, modalidad)
    if ultimas:
        # Solo la cotización más reciente por corredor + grano + destino + entrega + calidad + moneda.
        rn = (
            func.row_number()
            .over(
                partition_by=(Cotizacion.corredor, Cotizacion.grano, Cotizacion.destino, Cotizacion.entrega,
                              Cotizacion.calidad, Cotizacion.moneda, Cotizacion.cosecha, Cotizacion.modalidad,
                              Cotizacion.referencia, Cotizacion.fijacion),
                order_by=(Cotizacion.fecha.desc(), Cotizacion.id.desc()),
            )
            .label("rn")
        )
        sub = _filtrar(select(Cotizacion.id, rn), grano, destino, corredor, moneda, desde, hasta, texto, modalidad).subquery()
        q = select(Cotizacion).where(Cotizacion.id.in_(select(sub.c.id).where(sub.c.rn == 1)))
    return q


def _redondeo(v: float, moneda: str) -> float:
    return round(v, 0 if moneda == "ARS" else 2)


def _remitente_grupo(m: Mensaje, corredor: str | None) -> str | None:
    """En un grupo, el nombre de quien escribió (si no es el mismo corredor)."""
    if m.chat_jid and m.chat_jid.endswith("@g.us") and m.remitente and m.remitente != corredor:
        return m.remitente
    return None


def _fila(c: Cotizacion, incluir_mensaje: bool = True, conv: dolar.Conversor | None = None) -> dict:
    d = {
        "id": c.id,
        "fecha": c.fecha.isoformat(sep=" ", timespec="minutes"),
        "corredor": c.corredor,
        "grano": c.grano,
        "destino": c.destino,
        "precio": float(c.precio) if c.precio is not None else None,
        "precio_hasta": float(c.precio_hasta) if c.precio_hasta is not None else None,
        "moneda": c.moneda,
        "plazo_pago": c.plazo_pago,
        "entrega": c.entrega,
        "cosecha": c.cosecha,
        "calidad": c.calidad,
        "observaciones": c.observaciones,
        "linea_original": c.linea_original,
        "mensaje_id": c.mensaje_id,
        "remitente": _remitente_grupo(c.mensaje, c.corredor),
        "editada": c.mensaje.editado,
        "modalidad": c.modalidad,
        "prima": float(c.prima) if c.prima is not None else None,
        "prima_unidad": c.prima_unidad,
        "referencia": c.referencia,
        "fijacion": c.fijacion,
    }
    # Equivalente en la otra moneda con el dólar BNA divisa venta de su fecha.
    d.update(tipo_cambio=None, tipo_cambio_fecha=None, equivalente=None,
             equivalente_hasta=None, equivalente_moneda=None)
    if d["precio"] is not None and c.moneda in ("USD", "ARS"):
        tc = (conv or dolar.Conversor(object_session(c))).para(c.fecha)
        if tc:
            fecha_tc, valor = tc
            otra = "ARS" if c.moneda == "USD" else "USD"
            pasar = (lambda v: v * valor) if c.moneda == "USD" else (lambda v: v / valor)
            d.update(tipo_cambio=valor, tipo_cambio_fecha=fecha_tc.isoformat(), equivalente_moneda=otra,
                     equivalente=_redondeo(pasar(d["precio"]), otra),
                     equivalente_hasta=_redondeo(pasar(d["precio_hasta"]), otra) if d["precio_hasta"] else None)
    if incluir_mensaje:
        d["mensaje_original"] = c.mensaje.texto
    return d


@app.get("/api/cotizaciones", dependencies=[usuario_requerido])
def listar_cotizaciones(
    grano: str | None = None, destino: str | None = None, corredor: str | None = None,
    moneda: str | None = None, desde: date | None = None, hasta: date | None = None,
    q: str | None = None, ultimas: bool = False, modalidad: str | None = None,
    limit: int = 200, offset: int = 0, s: Session = Depends(get_session),
):
    consulta = _consulta(grano, destino, corredor, moneda, desde, hasta, q, ultimas, modalidad)
    total = s.scalar(select(func.count()).select_from(consulta.subquery()))
    filas = s.scalars(
        consulta.order_by(Cotizacion.fecha.desc(), Cotizacion.id).limit(min(limit, 1000)).offset(offset)
    ).all()
    conv = dolar.Conversor(s)
    return {"total": total, "items": [_fila(c, conv=conv) for c in filas]}


def _celda_csv(campo: str, valor):
    """Una celda por línea: Excel agranda la fila entera si el texto trae saltos."""
    if valor is None:
        return ""
    if campo in ("precio", "precio_hasta", "prima", "dolar_bna", "precio_ars", "precio_usd"):
        return str(valor).replace(".", ",")
    if isinstance(valor, str):
        lineas = [l.strip() for l in valor.splitlines() if l.strip()]
        return " | ".join(lineas)
    return valor


@app.get("/api/cotizaciones.csv", dependencies=[usuario_requerido])
def exportar_csv(
    grano: str | None = None, destino: str | None = None, corredor: str | None = None,
    moneda: str | None = None, desde: date | None = None, hasta: date | None = None,
    q: str | None = None, ultimas: bool = False, modalidad: str | None = None, s: Session = Depends(get_session),
):
    consulta = _consulta(grano, destino, corredor, moneda, desde, hasta, q, ultimas, modalidad).order_by(Cotizacion.fecha.desc())
    buf = io.StringIO()
    buf.write("﻿")  # BOM para que Excel abra bien los acentos
    w = csv.writer(buf, delimiter=";")
    cols = ["fecha", "corredor", "grano", "destino", "modalidad", "precio", "precio_hasta", "moneda",
            "dolar_bna", "precio_ars", "precio_usd", "prima", "prima_unidad", "referencia", "fijacion", "plazo_pago",
            "entrega", "cosecha", "calidad", "observaciones", "linea_original", "mensaje_original"]
    w.writerow(cols)
    conv = dolar.Conversor(s)
    for c in s.scalars(consulta.limit(100_000)):
        d = _fila(c, conv=conv)
        d["dolar_bna"] = d["tipo_cambio"]
        d["precio_ars"] = d["precio"] if d["moneda"] == "ARS" else d["equivalente"]
        d["precio_usd"] = d["precio"] if d["moneda"] == "USD" else d["equivalente"]
        w.writerow([_celda_csv(k, d[k]) for k in cols])
    nombre = f"cotizaciones_{date.today():%Y%m%d}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


@app.get("/api/mercado-diario", dependencies=[usuario_requerido])
def ver_mercado_diario(grano: str | None = None, fecha: date | None = None, solo_disponible: bool = True,
                       gluten_desde: int | None = None, gluten_hasta: int | None = None, sin_gluten: bool = True,
                       condiciones: str | None = None, s: Session = Depends(get_session)):
    """Solo trigo. gluten_desde / gluten_hasta: rango para los precios con gluten indicado.
    condiciones: las que se incluyen, separadas por coma (gluten, camara, art12, otras); vacío = todas."""
    incluir = {c.strip() for c in condiciones.split(",") if c.strip()} if condiciones else None
    return mercado.calcular(s, grano, fecha, solo_disponible, gluten_desde, gluten_hasta, sin_gluten, incluir)


@app.get("/api/estadisticas", dependencies=[usuario_requerido])
def ver_estadisticas(grano: str | None = None, moneda: str = "USD", periodo: str = "1a",
                     destinos: str | None = None, metrica: str = "neto", localidades: str | None = None,
                     s: Session = Depends(get_session)):
    """Evolución por destino (mediana), neto por localidad y dólar.
    `destinos` y `localidades` separados por «|»; `metrica`: neto | precio | neto_productor."""
    lista = [d.strip() for d in destinos.split("|")] if destinos else None
    locs = [d.strip() for d in localidades.split("|")] if localidades else None
    return estadisticas.calcular(s, grano, moneda, periodo, lista, metrica=metrica, locs=locs)


@app.get("/api/opciones", dependencies=[usuario_requerido])
def opciones(s: Session = Depends(get_session)):
    def distintos(col):
        return [v for v in s.scalars(select(col).distinct().order_by(col)) if v]

    # Corredor de una fuente desactivada (y de ninguna activa): no se ofrece en
    # los filtros. Sus mensajes siguen guardados; al reactivarla vuelve a aparecer.
    fuentes = s.execute(select(Fuente.corredor, Fuente.activo).where(Fuente.corredor.is_not(None))).all()
    activos = {c for c, a in fuentes if a}
    ocultos = {c for c, a in fuentes if not a} - activos
    return {
        "granos": distintos(Cotizacion.grano),
        "corredores": [v for v in s.scalars(
            select(Mensaje.corredor).where(Mensaje.eliminado.is_(False)).distinct().order_by(Mensaje.corredor))
            if v and v not in ocultos],
        "destinos": distintos(Cotizacion.destino),
        "granos_catalogo": list(GRANOS),
    }


@app.get("/api/resumen", dependencies=[usuario_requerido])
def resumen(s: Session = Depends(get_session)):
    """Cifras de la banda superior."""
    ultimo = s.scalar(select(func.max(Mensaje.fecha)).where(Mensaje.tipo == "cotizacion", Mensaje.eliminado.is_(False)))
    return {
        "cotizaciones": s.scalar(select(func.count(Cotizacion.id))),
        "corredores": s.scalar(select(func.count(func.distinct(Cotizacion.corredor)))),
        "fuentes_activas": s.scalar(select(func.count(Fuente.id)).where(Fuente.activo.is_(True))),
        "ultimo_mensaje": ultimo.isoformat(sep=" ", timespec="minutes") if ultimo else None,
    }


def _mensaje(m: Mensaje) -> dict:
    return {"id": m.id, "fecha": m.fecha.isoformat(sep=" ", timespec="minutes"), "corredor": m.corredor,
            "remitente": m.remitente, "remitente_grupo": _remitente_grupo(m, m.corredor), "tipo": m.tipo, "texto": m.texto, "origen": m.origen, "revisado": m.revisado,
            "eliminado": m.eliminado, "editado": m.editado}


@app.get("/api/mensajes", dependencies=[usuario_requerido])
def listar_mensajes(tipo: str | None = None, corredor: str | None = None, desde: date | None = None,
                    hasta: date | None = None, q: str | None = None, pendientes: bool = False,
                    eliminados: bool = False, limit: int = 100, offset: int = 0,
                    s: Session = Depends(get_session)):
    """Con `eliminados=true` lista la papelera en vez de los mensajes vigentes."""
    consulta = select(Mensaje).where(Mensaje.eliminado.is_(eliminados))
    if tipo:
        consulta = consulta.where(Mensaje.tipo == tipo)
    if corredor:
        consulta = consulta.where(Mensaje.corredor == corredor)
    if desde:
        consulta = consulta.where(Mensaje.fecha >= datetime.combine(desde, datetime.min.time()))
    if hasta:
        consulta = consulta.where(Mensaje.fecha < datetime.combine(hasta + timedelta(days=1), datetime.min.time()))
    if q:
        consulta = consulta.where(Mensaje.texto.ilike(f"%{q}%"))
    if pendientes:
        consulta = consulta.where(Mensaje.revisado.is_(False))
    total = s.scalar(select(func.count()).select_from(consulta.subquery()))
    msgs = s.scalars(consulta.order_by(Mensaje.fecha.desc()).limit(min(limit, 500)).offset(offset)).all()
    return {"total": total, "items": [_mensaje(m) for m in msgs]}


# --------------------------------------------------------------------------- alertas
# Mensajes sin precios llegados por WhatsApp que nadie revisó. La interfaz los
# consulta cada 30 s desde cualquier pantalla. Descartar es para todos: el
# mensaje queda revisado (es una bandeja compartida, no una por usuario).

_PENDIENTE = (Mensaje.tipo == "informativo") & Mensaje.revisado.is_(False) & Mensaje.eliminado.is_(False)


@app.get("/api/alertas", dependencies=[usuario_requerido])
def alertas(s: Session = Depends(get_session)):
    total = s.scalar(select(func.count(Mensaje.id)).where(_PENDIENTE))
    ultimos = s.scalars(select(Mensaje).where(_PENDIENTE).order_by(Mensaje.fecha.desc()).limit(5)).all()
    wa = monitor.estado(s)
    return {"pendientes": total, "items": [_mensaje(m) for m in ultimos],
            "emergentes": _alertas_emergentes(s),
            "whatsapp": {k: wa[k] for k in ("activo", "estado", "detalle", "caido_desde", "silencio_desde")},
            "dolar": dolar.estado(s)}


@app.post("/api/mensajes/{mensaje_id}/revisado", dependencies=[usuario_requerido])
def marcar_revisado(mensaje_id: int, s: Session = Depends(get_session)):
    m = s.get(Mensaje, mensaje_id)
    if not m:
        raise HTTPException(404)
    m.revisado = True
    s.commit()
    return {"ok": True}


@app.post("/api/alertas/descartar-todas", dependencies=[usuario_requerido])
def descartar_todas(s: Session = Depends(get_session)):
    n = s.execute(update(Mensaje).where(_PENDIENTE).values(revisado=True)).rowcount
    s.commit()
    return {"descartadas": n}


@app.get("/api/mensajes/{mensaje_id}", dependencies=[usuario_requerido])
def ver_mensaje(mensaje_id: int, s: Session = Depends(get_session)):
    m = s.get(Mensaje, mensaje_id)
    if not m:
        raise HTTPException(404)
    return {
        "id": m.id, "fecha": m.fecha.isoformat(sep=" ", timespec="minutes"), "corredor": m.corredor,
        "texto": m.texto, "tipo": m.tipo, "eliminado": m.eliminado, "editado": m.editado,
        "cotizaciones": [_fila(c, False, dolar.Conversor(s)) for c in m.cotizaciones],
    }


# --------------------------------------------------------------------------- correcciones (admin)
# Eliminar un mensaje no lo borra: queda en la papelera (se puede restaurar) y
# conserva su huella para que reimportar el chat no lo traiga de vuelta.
# Editar, borrar o agregar una cotización marca el mensaje como "editado":
# reprocesar ya no lo pisa. "Volver al parser" deshace las correcciones.

def _mensaje_o_404(s: Session, mensaje_id: int) -> Mensaje:
    m = s.get(Mensaje, mensaje_id)
    if not m:
        raise HTTPException(404, "El mensaje no existe.")
    return m


def _cotizacion_o_404(s: Session, cotizacion_id: int) -> Cotizacion:
    c = s.get(Cotizacion, cotizacion_id)
    if not c:
        raise HTTPException(404, "La cotización no existe.")
    if c.mensaje.eliminado:
        raise HTTPException(409, "El mensaje de esta cotización está eliminado.")
    return c


def _actualizar_tipo(m: Mensaje) -> None:
    m.tipo = "cotizacion" if m.cotizaciones else "informativo"
    m.revisado = True  # si alguien lo corrigió, ya lo revisó


@app.delete("/api/mensajes/{mensaje_id}", dependencies=[puede_cotizaciones])
def eliminar_mensaje(mensaje_id: int, s: Session = Depends(get_session)):
    m = _mensaje_o_404(s, mensaje_id)
    m.eliminado = True
    m.revisado = True
    n = len(m.cotizaciones)
    m.cotizaciones.clear()
    s.commit()
    return {"ok": True, "cotizaciones_borradas": n}


@app.post("/api/mensajes/{mensaje_id}/restaurar", dependencies=[puede_cotizaciones])
def restaurar_mensaje(mensaje_id: int, s: Session = Depends(get_session)):
    """Saca el mensaje de la papelera y vuelve a leer sus precios con el parser."""
    m = _mensaje_o_404(s, mensaje_id)
    m.eliminado = False
    m.editado = False
    n = generar_cotizaciones(m)
    m.revisado = True
    s.commit()
    return {"ok": True, "cotizaciones": n}


@app.post("/api/mensajes/{mensaje_id}/reparsear", dependencies=[puede_cotizaciones])
def reparsear_mensaje(mensaje_id: int, s: Session = Depends(get_session)):
    """Descarta las correcciones a mano y vuelve a lo que lee el parser."""
    m = _mensaje_o_404(s, mensaje_id)
    if m.eliminado:
        raise HTTPException(409, "El mensaje está eliminado: restauralo primero.")
    m.editado = False
    n = generar_cotizaciones(m)
    m.revisado = True
    s.commit()
    return {"ok": True, "cotizaciones": n}


MONEDAS = ("USD", "ARS")


class CotizacionDatos(BaseModel):
    modalidad: str | None = None
    prima: float | None = None
    prima_unidad: str | None = None
    referencia: str | None = None
    fijacion: str | None = None
    grano: str | None = None
    destino: str | None = None
    precio: float | None = None
    precio_hasta: float | None = None
    moneda: str | None = None
    plazo_pago: str | None = None
    entrega: str | None = None
    cosecha: str | None = None
    calidad: str | None = None
    observaciones: str | None = None


_LARGOS = {"grano": 40, "destino": 200, "plazo_pago": 100, "entrega": 200, "cosecha": 10, "calidad": 100,
           "referencia": 100, "fijacion": 100}


def _aplicar(c: Cotizacion, datos: CotizacionDatos) -> None:
    """Aplica y valida. Con precio: precio y moneda obligatorios. A fijar: sin
    precio; hace falta al menos la referencia, el período o la prima."""
    cambios = datos.model_dump(exclude_unset=True)
    for campo, valor in cambios.items():
        if isinstance(valor, str):
            valor = valor.strip() or None
            if valor and campo in _LARGOS and len(valor) > _LARGOS[campo]:
                raise HTTPException(422, f"«{campo}» admite hasta {_LARGOS[campo]} caracteres.")
        if campo == "modalidad" and valor not in ("precio", "a_fijar"):
            raise HTTPException(422, "El tipo tiene que ser «precio» o «a_fijar».")
        if campo == "moneda" and valor is not None:
            valor = valor.upper()
            if valor not in MONEDAS:
                raise HTTPException(422, "La moneda tiene que ser USD o ARS.")
        if campo == "prima_unidad" and valor is not None:
            valor = valor.upper()
            if valor not in ("USD", "%"):
                raise HTTPException(422, "La prima va en USD o en %.")
        if campo in ("precio", "precio_hasta") and valor is not None and valor <= 0:
            raise HTTPException(422, "El precio tiene que ser mayor que cero.")
        setattr(c, campo, valor)

    c.modalidad = c.modalidad or "precio"
    if c.modalidad == "precio":
        if c.precio is None or not c.moneda:
            raise HTTPException(422, "Faltan el precio y la moneda.")
        if c.precio_hasta is not None and c.precio_hasta < c.precio:
            raise HTTPException(422, "El precio «hasta» no puede ser menor que el precio.")
        c.prima = c.prima_unidad = c.referencia = c.fijacion = None
    else:
        c.precio = c.precio_hasta = c.moneda = None
        if c.prima is None:
            c.prima_unidad = None
        elif not c.prima_unidad:
            c.prima_unidad = "USD"
        if not (c.referencia or c.fijacion or c.prima is not None):
            raise HTTPException(422, "Un negocio a fijar necesita al menos la referencia, el período de fijación o la prima.")


@app.patch("/api/cotizaciones/{cotizacion_id}", dependencies=[puede_cotizaciones])
def editar_cotizacion(cotizacion_id: int, datos: CotizacionDatos, s: Session = Depends(get_session)):
    c = _cotizacion_o_404(s, cotizacion_id)
    _aplicar(c, datos)
    c.mensaje.editado = True
    s.commit()
    return _fila(c)


@app.delete("/api/cotizaciones/{cotizacion_id}", dependencies=[puede_cotizaciones])
def eliminar_cotizacion(cotizacion_id: int, s: Session = Depends(get_session)):
    c = _cotizacion_o_404(s, cotizacion_id)
    m = c.mensaje
    m.cotizaciones.remove(c)
    m.editado = True
    _actualizar_tipo(m)
    s.commit()
    return {"ok": True, "quedan": len(m.cotizaciones)}


@app.post("/api/mensajes/{mensaje_id}/cotizaciones", dependencies=[puede_cotizaciones])
def agregar_cotizacion(mensaje_id: int, datos: CotizacionDatos, s: Session = Depends(get_session)):
    """Carga a mano un precio que el parser no tomó."""
    m = _mensaje_o_404(s, mensaje_id)
    if m.eliminado:
        raise HTTPException(409, "El mensaje está eliminado: restauralo primero.")
    c = Cotizacion(fecha=m.fecha, corredor=m.corredor, linea_original="(cargada a mano)", modalidad="precio")
    _aplicar(c, datos)
    m.cotizaciones.append(c)
    m.editado = True
    _actualizar_tipo(m)
    s.commit()
    return _fila(c)


# --------------------------------------------------------------------------- configuración (admin)

class ConfiguracionCambio(BaseModel):
    destinatarios: str | list[str] | None = None
    informe_dias: int | None = None
    alertas_emergentes: bool | None = None


def _alertas_emergentes(s: Session) -> bool:
    """Si se muestran los avisos flotantes de "mensaje sin precios" (el contador del menú queda igual)."""
    return monitor.leer(s, "alertas_emergentes", "1") != "0"


def _configuracion(s: Session) -> dict:
    return {
        "destinatarios": monitor.destinatarios(s),
        "informe_dias": monitor.informe_dias(s),
        "alertas_emergentes": _alertas_emergentes(s),
        "correo_configurado": correo.configurado(),
        "mail_desde": config.MAIL_FROM,
        "intervalo_seg": config.MONITOR_INTERVALO_SEG,
        "horario": "todo el día" if (config.MONITOR_HORA_DESDE, config.MONITOR_HORA_HASTA) == (0, 24)
        else f"{config.MONITOR_HORA_DESDE:02d}:00 a {config.MONITOR_HORA_HASTA:02d}:00",
        "instancia": config.EVOLUTION_INSTANCIA,
        "whatsapp": monitor.estado(s),
        "dolar": dolar.estado(s),
        "dolar_horario": f"desde las {config.DOLAR_HORA_DESDE:02d}:00 cada {config.DOLAR_INTERVALO_MIN} min, días hábiles",
    }


class MercadoCambio(BaseModel):
    comision_pct: float | None = None
    tc: str | None = None
    origen: str | None = None
    tarifa: str | None = None
    descuento_pct: float | None = None


@app.get("/api/tarifario", dependencies=[usuario_requerido])
def ver_tarifario(tarifa: str | None = None, s: Session = Depends(get_session)):
    t = mercado.tarifario(s, tarifa)
    t["estadia"] = tarifas.estadias(s).get(t["tarifa"])
    t["de_pdf"] = t["tarifa"] in tarifas.nombres_pdf(s)
    return t


# --------------------------------------------------------------------------- compradores de granos


class CompradorDatos(BaseModel):
    empresa: str
    ubicacion: str | None = None
    contacto1: str | None = None
    contacto2: str | None = None
    granos: list[str] = []
    observaciones: str | None = None


@app.get("/api/compradores", dependencies=[usuario_requerido])
def listar_compradores(s: Session = Depends(get_session)):
    return {"compradores": compradores.listar(s), "granos": compradores.ORDEN_GRANOS}


@app.post("/api/compradores", dependencies=[puede_compradores])
def crear_comprador(d: CompradorDatos, s: Session = Depends(get_session)):
    try:
        return compradores.crear(s, d.model_dump())
    except compradores.CompradorError as e:
        raise HTTPException(422, str(e)) from None


@app.put("/api/compradores/{cid}", dependencies=[puede_compradores])
def cambiar_comprador(cid: int, d: CompradorDatos, s: Session = Depends(get_session)):
    try:
        r = compradores.cambiar(s, cid, d.model_dump())
    except compradores.CompradorError as e:
        raise HTTPException(422, str(e)) from None
    if r is None:
        raise HTTPException(404, "No existe ese comprador.")
    return r


@app.delete("/api/compradores/{cid}", dependencies=[puede_compradores])
def borrar_comprador(cid: int, s: Session = Depends(get_session)):
    if not compradores.borrar(s, cid):
        raise HTTPException(404, "No existe ese comprador.")
    return {"ok": True}


@app.post("/api/tarifario/pdf", dependencies=[puede_tarifario])
async def cargar_tarifa_pdf(archivo: UploadFile = File(...), usar: bool = Form(True), nombre: str | None = Form(None),
                            s: Session = Depends(get_session)):
    """Sube el PDF de la tarifa de referencia (sin descuento) y la carga como una tarifa más."""
    datos = await archivo.read(tarifas.MAX_PDF + 1)
    if not datos.startswith(b"%PDF"):
        raise HTTPException(422, "El archivo no es un PDF.")
    try:
        return tarifas.importar_pdf(s, datos, usar=usar, nombre=nombre)
    except tarifas.TarifaError as e:
        raise HTTPException(422, str(e)) from None


class BorrarTarifas(BaseModel):
    tarifas: list[str] | None = None
    todas_menos_en_uso: bool = False


@app.post("/api/tarifario/borrar", dependencies=[puede_tarifario])
def borrar_tarifas(pedido: BorrarTarifas, s: Session = Depends(get_session)):
    nombres = pedido.tarifas or []
    if pedido.todas_menos_en_uso:
        en_uso = mercado.ajustes(s)["tarifa"]
        nombres = [n for n in mercado.ajustes(s)["tarifas"] if n != en_uso]
    try:
        borradas = tarifas.borrar(s, nombres)
    except tarifas.TarifaError as e:
        raise HTTPException(422, str(e)) from None
    return {"borradas": borradas, "tarifario": mercado.tarifario(s)}


class AvisoTarifas(BaseModel):
    destinatarios: str | None = None
    fechas: str | None = None


@app.get("/api/tarifario/aviso", dependencies=[puede_tarifario])
def ver_aviso_tarifas(s: Session = Depends(get_session)):
    return tarifas.ajustes_aviso(s)


@app.put("/api/tarifario/aviso", dependencies=[puede_tarifario])
def cambiar_aviso_tarifas(cambio: AvisoTarifas, s: Session = Depends(get_session)):
    try:
        tarifas.cambiar_aviso(s, cambio.destinatarios, cambio.fechas)
    except tarifas.TarifaError as e:
        raise HTTPException(422, str(e)) from None
    s.commit()
    return tarifas.ajustes_aviso(s)


@app.post("/api/tarifario/aviso/prueba", dependencies=[puede_tarifario])
def probar_aviso_tarifas(s: Session = Depends(get_session)):
    try:
        tarifas.mail_de_prueba(s)
    except tarifas.TarifaError as e:
        raise HTTPException(422, str(e)) from None
    except Exception as e:  # noqa: BLE001 — el error del relay se muestra tal cual
        raise HTTPException(502, f"El relay no aceptó el mail: {e}") from None
    return {"ok": True, "destinatarios": tarifas.destinatarios(s)}


@app.get("/api/tarifario/cotizar", dependencies=[usuario_requerido])
def cotizar_tarifa(km: float, tarifa: str | None = None, toneladas: float | None = None,
                   s: Session = Depends(get_session)):
    try:
        return mercado.cotizar_flete(s, km, tarifa, toneladas)
    except mercado.ReferenciaError as e:
        raise HTTPException(422, str(e)) from None


@app.get("/api/mercado-diario/referencias", dependencies=[puede_configuracion])
def ver_referencias_mercado(s: Session = Depends(get_session)):
    return mercado.ajustes(s)


@app.put("/api/mercado-diario/referencias")
def cambiar_referencias_mercado(cambio: MercadoCambio, u: auth.UsuarioPortal = usuario_requerido,
                                s: Session = Depends(get_session)):
    # El descuento y la tarifa en uso se cambian también desde el Tarifario.
    campos = {k for k, v in cambio.model_dump().items() if v is not None}
    if not (u.puede("configuracion") or (campos <= {"descuento_pct", "tarifa"} and u.puede("tarifario"))):
        raise HTTPException(403, "No tenés permiso para cambiar esto.")
    try:
        mercado.cambiar_ajustes(s, **cambio.model_dump())
    except mercado.ReferenciaError as e:
        raise HTTPException(422, str(e)) from None
    s.commit()
    return mercado.ajustes(s)


@app.post("/api/mercado-diario/referencias", dependencies=[puede_configuracion])
async def importar_referencias_mercado(archivo: UploadFile = File(...), s: Session = Depends(get_session)):
    """Sube la planilla de seguimiento (.xlsx): se leen las hojas "Ref" y "Tarifario"."""
    datos = await archivo.read(mercado.MAX_ARCHIVO + 1)
    try:
        res = mercado.importar_xlsx(s, datos, archivo.filename or "")
    except mercado.ReferenciaError as e:
        raise HTTPException(422, str(e)) from None
    return {**res, "ajustes": mercado.ajustes(s)}


class DestinoManual(BaseModel):
    nombre: str
    km: int
    tipo: str = "exportacion"
    criterio: str | None = None


@app.get("/api/mercado-diario/destinos", dependencies=[puede_configuracion])
def ver_destinos_manuales(s: Session = Depends(get_session)):
    return mercado.destinos_manuales(s)


@app.post("/api/mercado-diario/destinos", dependencies=[puede_configuracion])
@app.put("/api/mercado-diario/destinos/{rid}", dependencies=[puede_configuracion])
def guardar_destino_manual(d: DestinoManual, rid: int | None = None, s: Session = Depends(get_session)):
    try:
        return mercado.guardar_destino_manual(s, d.nombre, d.km, d.tipo, d.criterio, rid)
    except mercado.ReferenciaError as e:
        raise HTTPException(422, str(e)) from None
    except LookupError:
        raise HTTPException(404, "No existe ese destino.") from None


@app.delete("/api/mercado-diario/destinos/{rid}", dependencies=[puede_configuracion])
def borrar_destino_manual(rid: int, s: Session = Depends(get_session)):
    if not mercado.borrar_destino_manual(s, rid):
        raise HTTPException(404, "No existe ese destino.")
    return {"ok": True}


@app.post("/api/dolar/actualizar", dependencies=[puede_configuracion])
def actualizar_dolar(s: Session = Depends(get_session)):
    """Consulta el BNA ahora, fuera del horario."""
    return dolar.actualizar(s)


@app.get("/api/configuracion", dependencies=[puede_configuracion])
def ver_configuracion(s: Session = Depends(get_session)):
    return _configuracion(s)


@app.put("/api/configuracion", dependencies=[puede_configuracion])
def cambiar_configuracion(cambio: ConfiguracionCambio, s: Session = Depends(get_session)):
    if cambio.destinatarios is not None:
        try:
            lista = monitor.normalizar_destinatarios(cambio.destinatarios)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        monitor.guardar(s, "avisos_destinatarios", ",".join(lista))
    if cambio.informe_dias is not None:
        if not 1 <= cambio.informe_dias <= 365:
            raise HTTPException(422, "El informe periódico va de 1 a 365 días.")
        monitor.guardar(s, "informe_dias", cambio.informe_dias)
    if cambio.alertas_emergentes is not None:
        monitor.guardar(s, "alertas_emergentes", "1" if cambio.alertas_emergentes else "0")
    s.commit()
    return _configuracion(s)


@app.post("/api/configuracion/probar-mail", dependencies=[puede_configuracion])
def probar_mail(s: Session = Depends(get_session)):
    if not monitor.destinatarios(s):
        raise HTTPException(422, "Primero guardá al menos un destinatario.")
    try:
        monitor.mail_de_prueba(s)
    except correo.CorreoNoConfigurado as e:
        raise HTTPException(503, str(e)) from None
    except Exception as e:  # noqa: BLE001 — el motivo le sirve al admin
        raise HTTPException(502, f"El relay no aceptó el mail: {e}") from None
    return {"ok": True, "destinatarios": monitor.destinatarios(s)}


@app.post("/api/configuracion/controlar", dependencies=[puede_configuracion])
def controlar_ahora(s: Session = Depends(get_session)):
    if not config.EVOLUTION_API_KEY:
        raise HTTPException(503, "Falta EVOLUTION_API_KEY en el .env de la app: el control está apagado.")
    return monitor.controlar(s)


# --------------------------------------------------------------------------- corredores sin fuente
# Nombres de corredor que no son de ninguna fuente de WhatsApp: vienen de chats
# importados (con "Corredor" vacío, cada remitente queda como corredor, p. ej.
# "+54 9 11 6038-3763"). Se pueden renombrar/unificar o mandar a la papelera.


def _corredores_de_fuentes(s: Session) -> set[str]:
    return {c for c in s.scalars(select(Fuente.corredor)) if c}


@app.get("/api/corredores", dependencies=[puede_fuentes])
def listar_corredores_sin_fuente(s: Session = Depends(get_session)):
    de_fuentes = _corredores_de_fuentes(s)
    vivos = func.sum(case((Mensaje.eliminado.is_(False), 1), else_=0))
    filas = s.execute(
        select(Mensaje.corredor, func.group_concat(Mensaje.origen.distinct()), vivos, func.count(),
               func.min(Mensaje.fecha), func.max(Mensaje.fecha))
        .where(Mensaje.corredor.is_not(None)).group_by(Mensaje.corredor).order_by(Mensaje.corredor)
    ).all()
    cot = dict(s.execute(
        select(Cotizacion.corredor, func.count()).join(Mensaje)
        .where(Mensaje.eliminado.is_(False)).group_by(Cotizacion.corredor)).all())
    return [
        {"corredor": c, "origen": origen, "mensajes": vivos_n or 0, "eliminados": total - (vivos_n or 0),
         "cotizaciones": cot.get(c, 0), "desde": desde.date().isoformat() if desde else None,
         "hasta": hasta.date().isoformat() if hasta else None}
        for c, origen, vivos_n, total, desde, hasta in filas if c not in de_fuentes
    ]


class CorredorRenombrar(BaseModel):
    de: str
    a: str


def _corredor_sin_fuente(s: Session, nombre: str) -> str:
    nombre = nombre.strip()
    if nombre in _corredores_de_fuentes(s):
        raise HTTPException(422, "Ese corredor es de una fuente de WhatsApp: cambialo desde su fila en Fuentes.")
    if not s.scalar(select(func.count()).select_from(Mensaje).where(Mensaje.corredor == nombre)):
        raise HTTPException(404, "No hay mensajes con ese corredor.")
    return nombre


@app.post("/api/corredores/renombrar", dependencies=[puede_fuentes])
def renombrar_corredor(datos: CorredorRenombrar, s: Session = Depends(get_session)):
    """Cambia el nombre en sus mensajes y cotizaciones. Si el nombre nuevo ya existe, quedan unificados."""
    de = _corredor_sin_fuente(s, datos.de)
    a = datos.a.strip()[:200]
    if not a:
        raise HTTPException(422, "Escribí el nombre nuevo.")
    ids = select(Mensaje.id).where(Mensaje.corredor == de)
    cot = s.execute(update(Cotizacion).where(Cotizacion.mensaje_id.in_(ids)).values(corredor=a)).rowcount
    msj = s.execute(update(Mensaje).where(Mensaje.corredor == de).values(corredor=a)).rowcount
    s.commit()
    return {"ok": True, "mensajes": msj, "cotizaciones": cot}


class CorredorNombre(BaseModel):
    corredor: str


@app.post("/api/corredores/eliminar", dependencies=[puede_fuentes])
def eliminar_corredor(datos: CorredorNombre, s: Session = Depends(get_session)):
    """Manda todos sus mensajes a la papelera (se puede deshacer con restaurar)."""
    nombre = _corredor_sin_fuente(s, datos.corredor)
    ids = select(Mensaje.id).where(Mensaje.corredor == nombre, Mensaje.eliminado.is_(False))
    cot = s.execute(Cotizacion.__table__.delete().where(Cotizacion.mensaje_id.in_(ids))).rowcount
    msj = s.execute(update(Mensaje).where(Mensaje.corredor == nombre, Mensaje.eliminado.is_(False))
                    .values(eliminado=True, revisado=True)).rowcount
    s.commit()
    return {"ok": True, "mensajes": msj, "cotizaciones_borradas": cot}


@app.post("/api/corredores/restaurar", dependencies=[puede_fuentes])
def restaurar_corredor(datos: CorredorNombre, s: Session = Depends(get_session)):
    """Saca sus mensajes de la papelera y vuelve a leer los precios con el parser."""
    nombre = _corredor_sin_fuente(s, datos.corredor)
    n = cot = 0
    for m in s.scalars(select(Mensaje).where(Mensaje.corredor == nombre, Mensaje.eliminado.is_(True))):
        m.eliminado = False
        m.editado = False
        cot += generar_cotizaciones(m)
        m.revisado = True
        n += 1
        if n % 2000 == 0:
            s.commit()
    s.commit()
    return {"ok": True, "mensajes": n, "cotizaciones": cot}


class FuenteCambio(BaseModel):
    activo: bool | None = None
    corredor: str | None = None


@app.get("/api/fuentes", dependencies=[usuario_requerido])
def listar_fuentes(s: Session = Depends(get_session)):
    return [
        {"id": f.id, "jid": f.jid, "nombre": f.nombre, "corredor": f.corredor, "activo": f.activo,
         "creado_en": f.creado_en.isoformat(sep=" ", timespec="minutes") if f.creado_en else None}
        for f in s.scalars(select(Fuente).order_by(Fuente.activo.desc(), Fuente.creado_en.desc()))
    ]


@app.post("/api/fuentes/nombres", dependencies=[puede_fuentes])
async def traer_nombres(s: Session = Depends(get_session)):
    """Completa "Nombre en WhatsApp" con el nombre de cada grupo y contacto según Evolution."""
    if not config.EVOLUTION_API_KEY:
        raise HTTPException(503, "Falta EVOLUTION_API_KEY en el .env de la app.")
    res = await asyncio.to_thread(nombres.actualizar_fuentes, s)
    if res["errores"] and not (res["grupos"] or res["contactos"]):
        raise HTTPException(502, " · ".join(res["errores"]))
    return res


@app.patch("/api/fuentes/{fuente_id}", dependencies=[puede_fuentes])
def cambiar_fuente(fuente_id: int, cambio: FuenteCambio, s: Session = Depends(get_session)):
    f = s.get(Fuente, fuente_id)
    if not f:
        raise HTTPException(404)
    if cambio.activo is not None:
        f.activo = cambio.activo
    actualizadas = 0
    if cambio.corredor is not None:
        f.corredor = cambio.corredor.strip() or None
        if f.corredor:
            # El nombre corregido vale también para lo que ya llegó de este chat:
            # con AUTO_ACTIVAR_FUENTES las filas entran con el nombre de WhatsApp.
            ids = select(Mensaje.id).where(Mensaje.chat_jid == f.jid)
            s.execute(update(Mensaje).where(Mensaje.chat_jid == f.jid).values(corredor=f.corredor))
            actualizadas = s.execute(
                update(Cotizacion).where(Cotizacion.mensaje_id.in_(ids)).values(corredor=f.corredor)
            ).rowcount
    s.commit()
    return {"ok": True, "cotizaciones_actualizadas": actualizadas}


@app.post("/api/reprocesar", dependencies=[puede_fuentes])
def api_reprocesar(desde: date | None = None, s: Session = Depends(get_session)):
    """Sin `desde` reprocesa todo; con `desde` (AAAA-MM-DD), solo desde ese día."""
    return reprocesar(s, desde=datetime.combine(desde, datetime.min.time()) if desde else None)


@app.post("/api/importar", dependencies=[puede_fuentes])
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


# --------------------------------------------------------------------------- sesión (la del portal)


@app.get("/api/yo")
def yo(request: Request, u: auth.UsuarioPortal = usuario_requerido):
    return {**u.publico(), "portal_url": auth.url_portal(request)}


@app.post("/api/logout")
def logout(request: Request):
    """Borra la cookie del portal: cierra la sesión en el portal y en todas las apps."""
    r = JSONResponse({"ok": True, "portal_url": auth.url_portal(request)})
    r.delete_cookie(auth.COOKIE, path="/", httponly=True, samesite="lax")
    return r


# --------------------------------------------------------------------------- permisos de la app


class PermisosCambio(BaseModel):
    permisos: list[str]


def _permiso_publico(p) -> dict:
    return {"id": p.usuario_id, "email": p.email, "nombre": p.nombre,
            "permisos": [a for a in (p.permisos or "").split(",") if a in auth.AREAS],
            "ultimo_acceso": p.ultimo_acceso.isoformat(sep=" ", timespec="minutes") if p.ultimo_acceso else None}


@app.get("/api/permisos", dependencies=[admin_requerido])
def listar_permisos(s: Session = Depends(get_session)):
    from .models import PermisoUsuario
    filas = s.scalars(select(PermisoUsuario)).all()
    return {"areas": [{"clave": k, "nombre": v} for k, v in auth.AREAS.items()],
            "usuarios": [_permiso_publico(p) for p in sorted(filas, key=lambda p: (p.nombre or p.email or "").lower())]}


@app.put("/api/permisos/{usuario_id}", dependencies=[admin_requerido])
def cambiar_permisos(usuario_id: str, cambio: PermisosCambio, s: Session = Depends(get_session)):
    from .models import PermisoUsuario
    p = s.get(PermisoUsuario, usuario_id)
    if p is None:
        raise HTTPException(404, "Ese usuario todavía no entró a Info Mercado.")
    malos = [a for a in cambio.permisos if a not in auth.AREAS]
    if malos:
        raise HTTPException(422, f"Área desconocida: {', '.join(malos)}.")
    p.permisos = ",".join(a for a in auth.AREAS if a in cambio.permisos)
    s.commit()
    return _permiso_publico(p)


# --------------------------------------------------------------------------- páginas


@app.get("/login")
def pagina_login(request: Request):
    """El login es el del portal: quedó por si alguien tiene /login en favoritos."""
    return RedirectResponse(auth.url_portal(request), status_code=303)


@app.get("/")
def index(request: Request):
    if not auth.usuario_de_request(request):
        return RedirectResponse(auth.url_portal(request), status_code=303)
    return FileResponse(STATIC / "index.html", headers=_NO_CACHE)


# CSS, tipografía y logo (sin datos: no piden sesión).
app.mount("/static", StaticFiles(directory=STATIC), name="static")
