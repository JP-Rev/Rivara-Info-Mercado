"""Estadísticas del mercado: evolución de precios por destino y actividad.

Los precios de WhatsApp traen ruido (typos, rangos, precios de otra calidad),
así que todo va por MEDIANA por período (día, semana o mes según el rango) y
se descartan los valores que se alejan más de 2x de la mediana del destino.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Cotizacion, Mensaje

PERIODOS = {"1m": 31, "3m": 92, "6m": 183, "1a": 366, "2a": 731, "todo": None}
_AGRUPAR = {"1m": "dia", "3m": "semana", "6m": "semana", "1a": "semana", "2a": "mes", "todo": "mes"}
MAX_SERIES = 3  # la paleta valida 3 colores entre sí; más, se compara de a tres
TODOS = "Todos los destinos"  # la mediana general del grano


def _clave(d: datetime, agrupado: str) -> str:
    if agrupado == "dia":
        return d.date().isoformat()
    if agrupado == "semana":
        return (d.date() - timedelta(days=d.weekday())).isoformat()  # lunes de esa semana
    return d.strftime("%Y-%m-01")


def _valor(precio, hasta) -> float:
    return (float(precio) + float(hasta)) / 2 if hasta else float(precio)


def _sin_extremos(valores: list[float]) -> list[float]:
    if len(valores) < 5:
        return valores
    m = statistics.median(valores)
    return [v for v in valores if m / 2 <= v <= m * 2]


def calcular(s: Session, grano: str | None, moneda: str = "USD", periodo: str = "1a",
             destinos: list[str] | None = None, hoy: date | None = None,
             metrica: str = "neto", locs: list[str] | None = None) -> dict:
    hoy = hoy or date.today()
    if periodo not in PERIODOS:
        periodo = "1a"
    moneda = moneda if moneda in ("USD", "ARS") else "USD"
    dias = PERIODOS[periodo]
    desde = datetime.combine(hoy - timedelta(days=dias), datetime.min.time()) if dias else None
    agrupado = _AGRUPAR[periodo]

    vivas = [Mensaje.eliminado.is_(False)]
    granos = [g for g, in s.execute(
        select(Cotizacion.grano).join(Mensaje).where(*vivas, Cotizacion.grano.is_not(None),
                                                      Cotizacion.modalidad == "precio")
        .group_by(Cotizacion.grano).order_by(func.count().desc()))]
    if not grano or grano not in granos:
        grano = "Soja" if "Soja" in granos else (granos[0] if granos else None)

    base = [*vivas, Cotizacion.grano == grano]
    if desde:
        base.append(Cotizacion.fecha >= desde)

    # Destinos con más precios en esa moneda: las opciones y los de por defecto.
    precios = [*base, Cotizacion.modalidad == "precio", Cotizacion.moneda == moneda,
               Cotizacion.precio.is_not(None), Cotizacion.destino.is_not(None)]
    ranking = s.execute(
        select(Cotizacion.destino, func.count()).join(Mensaje).where(*precios)
        .group_by(Cotizacion.destino).order_by(func.count().desc()).limit(15)).all()
    disponibles = [{"destino": d, "n": n} for d, n in ranking]
    nombres = {d for d, _ in ranking}
    elegidos = list(dict.fromkeys(d for d in (destinos or []) if d))[:MAX_SERIES] or [TODOS]

    filas = s.execute(
        select(Cotizacion.destino, Cotizacion.fecha, Cotizacion.precio, Cotizacion.precio_hasta)
        .join(Mensaje).where(*precios[:-1])).all()  # también los sin destino, para "Todos"
    por_destino: dict[str, list] = defaultdict(list)
    for d, f, p, h in filas:
        v = (f, _valor(p, h))
        por_destino[TODOS].append(v)
        if d in elegidos:
            por_destino[d].append(v)

    series = []
    for d in elegidos:
        datos = por_destino.get(d, [])
        validos = set(_sin_extremos([v for _, v in datos]))
        cubos: dict[str, list[float]] = defaultdict(list)
        for f, v in datos:
            if v in validos:
                cubos[_clave(f, agrupado)].append(v)
        series.append({
            "destino": d,
            "puntos": [{"t": k, "v": round(statistics.median(vs), 2), "n": len(vs)} for k, vs in sorted(cubos.items())],
        })

    # Actividad: cuántos precios llegaron por mes (todas las monedas y destinos).
    por_mes: dict[str, int] = defaultdict(int)
    for f, in s.execute(select(Cotizacion.fecha).join(Mensaje).where(*base)):
        por_mes[f.strftime("%Y-%m")] += 1

    n_total = s.scalar(select(func.count()).select_from(Cotizacion).join(Mensaje).where(*base))
    corredores = s.scalar(select(func.count(func.distinct(Mensaje.corredor))).select_from(Cotizacion)
                          .join(Mensaje).where(*base))
    # Último período con datos de la primera serie contra el anterior con datos.
    # Con 1 o 2 precios la mediana es un dato suelto, no el mercado.
    pts = [p for p in series[0]["puntos"] if p["n"] >= 3] if series else []
    ultimo, previo = (pts[-1] if pts else None), (pts[-2] if len(pts) > 1 else None)

    return {
        "grano": grano, "granos": granos, "moneda": moneda, "periodo": periodo, "agrupado": agrupado,
        "desde": desde.date().isoformat() if desde else None,
        "destinos": elegidos, "todos": TODOS, "destinos_disponibles": disponibles + [
            {"destino": d, "n": 0} for d in elegidos if d not in nombres and d != TODOS],
        "series": series,
        "por_mes": [{"mes": k, "n": v} for k, v in sorted(por_mes.items())],
        "localidades": localidades(s, grano, moneda, desde, hoy, agrupado, metrica, locs) if grano else None,
        "dolar": dolar(s, desde, hoy),
        "resumen": {
            "cotizaciones": n_total, "corredores": corredores,
            "serie": series[0]["destino"] if series else None,
            "ultimo": ultimo, "previo": previo,
            "variacion": round((ultimo["v"] / previo["v"] - 1) * 100, 1) if ultimo and previo else None,
        },
    }


# --------------------------------------------------------------------------- localidades
# Lo mismo que «Mercado diario» pero a lo largo del tiempo: por día, el mejor
# precio de cada localidad (en pesos; los de dólares, con el BNA de ese día),
# menos el flete desde el origen y la comisión. Después, mediana por período.

METRICAS = {"neto": "Neto {origen}", "precio": "Precio en destino", "neto_productor": "Neto productor"}
MAX_LOCALIDADES = 3


def _dolares(s: Session, desde: date | None, hasta: date, tipo: str) -> list[tuple[date, float]]:
    from .models import Dolar
    filas = s.scalars(select(Dolar).where(Dolar.fecha <= hasta).order_by(Dolar.fecha)).all()
    res = [(f.fecha, float(f.compra if tipo == "compra" and f.compra else f.venta)) for f in filas]
    if desde:  # el último anterior al período sirve para convertir sus primeros días
        previos = [x for x in res if x[0] < desde]
        res = previos[-1:] + [x for x in res if x[0] >= desde]
    return res


def localidades(s: Session, grano: str, moneda: str, desde: datetime | None, hoy: date, agrupado: str,
                metrica: str = "neto", elegidas: list[str] | None = None) -> dict:
    from bisect import bisect_right

    from . import mercado
    from .models import DestinoReferencia

    aj = mercado.ajustes(s)
    metrica = metrica if metrica in METRICAS else "neto"
    nombres_metricas = [{"clave": k, "nombre": v.format(origen=aj["origen"])} for k, v in METRICAS.items()]
    refs: dict = {}
    for r in sorted(s.scalars(select(DestinoReferencia)), key=lambda r: (r.grano != grano, r.grano is not None, r.id)):
        refs.setdefault(r.clave, r)
    flete = mercado._Flete(s, aj["tarifa"])
    com = aj["comision_pct"] / 100
    dolares = _dolares(s, desde.date() if desde else None, hoy, aj["tc"])
    fechas_tc = [d for d, _ in dolares]

    def tc(d: date) -> float | None:
        i = bisect_right(fechas_tc, d)
        return dolares[i - 1][1] if i else None

    q = (select(Cotizacion.fecha, Cotizacion.destino, Cotizacion.precio, Cotizacion.moneda, Cotizacion.entrega)
         .join(Mensaje).where(Mensaje.eliminado.is_(False), Cotizacion.grano == grano,
                              Cotizacion.modalidad == "precio", Cotizacion.precio.is_not(None),
                              Cotizacion.destino.is_not(None)))
    if desde:
        q = q.where(Cotizacion.fecha >= desde)

    claves: dict[str, str] = {}  # pocos nombres distintos, repetidos miles de veces

    def clave(nombre: str) -> str:
        if nombre not in claves:
            claves[nombre] = mercado.clave_destino(nombre)
        return claves[nombre]

    # Ofertas de cada día (solo disponible, como en Mercado diario)
    por_dia: dict[date, list[dict]] = defaultdict(list)
    for f, destino, precio, mon, entrega in s.execute(q):
        d = f.date()
        if not mercado._es_disponible(entrega, d):
            continue
        cambio = tc(d)
        ars = float(precio) if mon == "ARS" else (float(precio) * cambio if cambio else None)
        if ars is None:
            continue
        for nombre in destino.split(" / "):
            if nombre.strip():
                por_dia[d].append({"clave": clave(nombre), "destino": nombre.strip(), "ars": ars})

    # Mejor precio por día y localidad → la métrica elegida
    diarios: dict[str, list[tuple[date, float]]] = defaultdict(list)
    nombre_de: dict[str, str] = {}
    for d, ofertas in por_dia.items():
        mejores: dict[str, dict] = {}
        for o in mercado._sin_extremos(ofertas):
            if o["clave"] not in mejores or o["ars"] > mejores[o["clave"]]["ars"]:
                mejores[o["clave"]] = o
        for clave, o in mejores.items():
            v = o["ars"]
            if metrica != "precio":
                ref = refs.get(clave)
                fl = flete(ref.km) if ref else None
                if fl is None:
                    continue
                v = v - fl - (v * com if metrica == "neto_productor" else 0)
            if moneda == "USD":
                cambio = tc(d)
                if not cambio:
                    continue
                v = v / cambio
            diarios[clave].append((d, v))
            nombre_de.setdefault(clave, o["destino"])

    ranking = sorted(diarios, key=lambda c: -len(diarios[c]))
    disponibles = [{"clave": c, "destino": nombre_de[c], "n": len(diarios[c])} for c in ranking[:20]]
    claves_pedidas = [mercado.clave_destino(x) for x in (elegidas or []) if x]
    elegidas_claves = [c for c in dict.fromkeys(claves_pedidas) if c in diarios][:MAX_LOCALIDADES] \
        or ranking[:MAX_LOCALIDADES]

    series = []
    for c in elegidas_claves:
        cubos: dict[str, list[float]] = defaultdict(list)
        for d, v in diarios[c]:
            cubos[_clave(datetime.combine(d, datetime.min.time()), agrupado)].append(v)
        series.append({"destino": nombre_de[c], "clave": c, "puntos": [
            {"t": k, "v": round(statistics.median(vs), 2), "n": len(vs)} for k, vs in sorted(cubos.items())]})

    return {"metrica": metrica, "metricas": nombres_metricas, "origen": aj["origen"], "tarifa": aj["tarifa"],
            "descuento_pct": aj["descuento_pct"], "comision_pct": aj["comision_pct"], "tiene_referencias": bool(refs and flete.t),
            "elegidas": [nombre_de[c] for c in elegidas_claves], "disponibles": disponibles, "series": series}


def dolar(s: Session, desde: datetime | None, hoy: date) -> dict:
    from . import mercado
    tipo = mercado.ajustes(s)["tc"]
    puntos = [(d, v) for d, v in _dolares(s, desde.date() if desde else None, hoy, tipo)
              if not desde or d >= desde.date()]
    pts = [{"t": d.isoformat(), "v": round(v, 2)} for d, v in puntos]
    primero, ultimo = (pts[0] if pts else None), (pts[-1] if pts else None)
    return {"tipo": tipo, "puntos": pts, "primero": primero, "ultimo": ultimo,
            "variacion": round((ultimo["v"] / primero["v"] - 1) * 100, 1) if len(pts) > 1 else None}
