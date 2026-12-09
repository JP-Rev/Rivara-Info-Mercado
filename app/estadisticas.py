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
             destinos: list[str] | None = None, hoy: date | None = None) -> dict:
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
        "resumen": {
            "cotizaciones": n_total, "corredores": corredores,
            "serie": series[0]["destino"] if series else None,
            "ultimo": ultimo, "previo": previo,
            "variacion": round((ultimo["v"] / previo["v"] - 1) * 100, 1) if ultimo and previo else None,
        },
    }
