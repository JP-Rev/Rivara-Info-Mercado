"""Mercado diario: la comparación por destino de la planilla "Seguimiento del Mercado".

Por cada destino toma el mejor precio del día (en pesos; los de dólares se pasan
con el dólar BNA del día) y lo compara con el día anterior con datos. Con los km
desde el origen y el tarifario calcula flete, neto en origen, comisión y neto
para el productor, y cuánto se pierde contra la mejor opción.

Los km, el tipo de mercado de cada destino y el tarifario son datos del negocio:
se cargan subiendo el xlsx desde Configuración y quedan en la base, nunca en el
repositorio.
"""
from __future__ import annotations

import io
import re
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .models import Cotizacion, DestinoReferencia, Dolar, Mensaje, Tarifa
from .monitor import _ahora, guardar, leer
from .parser.parser import _MAPA_GRANO, sin_acentos, tokenizar

TIPOS = {"interno": "Mercado interno", "exportacion": "Exportación", "sin_referencia": "Sin referencia"}
_MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
_RE_MES = re.compile(r"\b(" + "|".join(_MESES) + r")\b")
MAX_ARCHIVO = 60 * 1024 * 1024


class ReferenciaError(ValueError):
    pass


# --------------------------------------------------------------------------- ajustes

def ajustes(s: Session) -> dict:
    try:
        comision = float(leer(s, "mercado_comision_pct", "2").replace(",", "."))
    except ValueError:
        comision = 2.0
    tc = leer(s, "mercado_tc", "compra")
    return {
        "descuento_pct": descuento_pct(s),
        "comision_pct": comision,
        "tc": tc if tc in ("compra", "venta") else "compra",
        "origen": leer(s, "mercado_origen", "Alberti"),
        "tarifa": leer(s, "mercado_tarifa"),
        "importado": leer(s, "mercado_importado"),
        "tarifas": [n for n, in s.execute(select(Tarifa.nombre).group_by(Tarifa.nombre).order_by(Tarifa.nombre))],
        "destinos": s.scalar(select(func.count()).select_from(DestinoReferencia)) or 0,
        "manuales": s.scalar(select(func.count()).select_from(DestinoReferencia).where(DestinoReferencia.manual)) or 0,
    }


def descuento_pct(s: Session) -> float:
    """Descuento sobre el tarifario (ej. 5 → se paga el 95 % de la tarifa)."""
    try:
        return float((leer(s, "mercado_tarifa_descuento_pct", "0") or "0").replace(",", "."))
    except ValueError:
        return 0.0


def cambiar_ajustes(s: Session, comision_pct=None, tc=None, origen=None, tarifa=None,
                    descuento_pct=None) -> None:
    if descuento_pct is not None:
        if not 0 <= descuento_pct <= 50:
            raise ReferenciaError("El descuento del tarifario va de 0 a 50 %.")
        guardar(s, "mercado_tarifa_descuento_pct", round(descuento_pct, 2))
    if comision_pct is not None:
        if not 0 <= comision_pct <= 20:
            raise ReferenciaError("La comisión va de 0 a 20 %.")
        guardar(s, "mercado_comision_pct", comision_pct)
    if tc is not None:
        if tc not in ("compra", "venta"):
            raise ReferenciaError("El dólar es 'compra' o 'venta'.")
        guardar(s, "mercado_tc", tc)
    if origen is not None:
        guardar(s, "mercado_origen", origen.strip()[:60] or "Origen")
    if tarifa is not None:
        if not s.scalar(select(func.count()).select_from(Tarifa).where(Tarifa.nombre == tarifa)):
            raise ReferenciaError("Esa tarifa no está cargada.")
        guardar(s, "mercado_tarifa", tarifa)


# --------------------------------------------------------------------------- destinos cargados a mano

def referencias_por_clave(s: Session, grano: str | None) -> dict[str, DestinoReferencia]:
    """La referencia de cada destino: primero la cargada a mano, después la del
    grano, después la que vale para todos y, si no, la de otro grano."""
    refs: dict[str, DestinoReferencia] = {}
    todas = s.scalars(select(DestinoReferencia))
    for r in sorted(todas, key=lambda r: (not r.manual, r.grano != grano, r.grano is not None, r.id)):
        refs.setdefault(r.clave, r)
    return refs


def _manual_publico(r: DestinoReferencia) -> dict:
    return {"id": r.id, "nombre": r.nombre, "clave": r.clave, "km": r.km, "tipo": r.tipo, "criterio": r.criterio}


def destinos_manuales(s: Session) -> list[dict]:
    filas = s.scalars(select(DestinoReferencia).where(DestinoReferencia.manual))
    return [_manual_publico(r) for r in sorted(filas, key=lambda r: r.clave)]


def guardar_destino_manual(s: Session, nombre: str, km: int, tipo: str, criterio: str | None = None,
                           rid: int | None = None) -> dict:
    nombre = re.sub(r"\s+", " ", nombre or "").strip()
    if not nombre:
        raise ReferenciaError("Falta el destino.")
    if not 0 <= km <= 3000:
        raise ReferenciaError("Los km van de 0 a 3000.")
    if tipo not in ("interno", "exportacion"):
        raise ReferenciaError("El tipo es 'interno' o 'exportacion'.")
    clave = clave_destino(nombre)[:120]
    otro = s.scalar(select(DestinoReferencia).where(DestinoReferencia.manual, DestinoReferencia.clave == clave,
                                                    DestinoReferencia.id != (rid or -1)))
    if otro:
        raise ReferenciaError(f"«{nombre}» ya está cargado como «{otro.nombre}».")
    if rid is None:
        r = DestinoReferencia(manual=True, grano=None)
        s.add(r)
    else:
        r = s.get(DestinoReferencia, rid)
        if r is None or not r.manual:
            raise LookupError
    r.nombre, r.clave, r.km, r.tipo = nombre[:120], clave, int(km), tipo
    r.criterio = (criterio or "").strip() or None
    s.commit()
    return _manual_publico(r)


def borrar_destino_manual(s: Session, rid: int) -> bool:
    r = s.get(DestinoReferencia, rid)
    if r is None or not r.manual:
        return False
    s.delete(r)
    s.commit()
    return True


# --------------------------------------------------------------------------- nombres

def clave_destino(nombre: str | None) -> str:
    """Nombre → clave para cruzar la planilla con las cotizaciones.

    "C CASARES", "Carlos Casares" y "casares" dan lo mismo (usa los alias del
    parser); "ARECO 1"/"ARECO 2" y "CHIVILCOY 2" (dos compradores en la misma
    plaza) caen en la plaza.
    """
    n = sin_acentos(nombre or "").lower()
    n = re.sub(r"[^a-z0-9/ ]", " ", n)
    n = re.sub(r"\s+", " ", n).strip()
    n = re.sub(r"\s+(?:\d|i{1,3})$", "", n)
    lugares = {t.valor for t in tokenizar(n) if t.tipo == "lugar"}
    if len(lugares) == 1:
        return sin_acentos(lugares.pop()).lower()
    return n


def _grano(nombre: str | None) -> str | None:
    if not nombre:
        return None
    n = sin_acentos(str(nombre)).lower().strip()
    return _MAPA_GRANO.get(n, str(nombre).strip().capitalize())


def _tipo(txt) -> str:
    return "exportacion" if "export" in sin_acentos(str(txt or "")).lower() else "interno"


# --------------------------------------------------------------------------- importar planilla

def _fila_encabezado(filas: list[tuple], requeridos: set[str]) -> tuple[int, dict[str, int]] | None:
    for i, fila in enumerate(filas):
        cols = {sin_acentos(str(v)).lower().strip(): j for j, v in enumerate(fila) if isinstance(v, str)}
        if requeridos <= set(cols):
            return i, cols
    return None


def _num(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(".", "").replace(",", "."))
    except ValueError:
        return None


def _leer_ref(ws) -> list[dict]:
    filas = list(ws.iter_rows(max_row=2000, max_col=12, values_only=True))
    enc = _fila_encabezado(filas, {"destino", "tipo", "km", "cereal"})
    if not enc:
        raise ReferenciaError('La hoja "Ref" no tiene la tabla Destino / Tipo / KM / Cereal.')
    i, cols = enc
    res = []
    for fila in filas[i + 1:]:
        nombre = fila[cols["destino"]] if cols["destino"] < len(fila) else None
        cereal = fila[cols["cereal"]] if cols["cereal"] < len(fila) else None
        if not nombre or not str(nombre).strip():
            continue
        km = _num(fila[cols["km"]])
        comprador = fila[cols["comprador"]] if "comprador" in cols else None
        res.append({
            "grano": _grano(cereal), "nombre": str(nombre).strip()[:120], "clave": clave_destino(str(nombre))[:120],
            "tipo": _tipo(fila[cols["tipo"]]), "km": int(round(km)) if km is not None else None,
            "comprador": str(comprador).strip()[:120] if comprador else None,
        })
    if not res:
        raise ReferenciaError('La hoja "Ref" no tiene destinos.')
    return res


def _leer_tarifario(ws) -> tuple[dict[str, dict[int, float]], dict[int, str]]:
    filas = list(ws.iter_rows(max_row=3000, max_col=60, values_only=True))
    enc = None
    for i, fila in enumerate(filas[:40]):
        for j, v in enumerate(fila):
            if isinstance(v, str) and v.strip().lower() == "km":
                enc = (i, j)
                break
        if enc:
            break
    if not enc:
        raise ReferenciaError('La hoja "Tarifario" no tiene la columna "Km".')
    i, jkm = enc
    nombres: dict[int, str] = {}
    usados: set[str] = set()
    for j in range(jkm + 1, max(len(f) for f in filas)):
        nombre = None
        for k in range(i - 1, max(-1, i - 4), -1):  # el nombre está arriba de "$"
            v = filas[k][j] if j < len(filas[k]) else None
            if isinstance(v, str) and v.strip() and not v.strip().startswith("="):
                nombre = v.strip()
            elif isinstance(v, datetime) and not nombre:
                nombre = f"Actualización {v:%m/%Y}"
        nombre = (nombre or f"Columna {j + 1}")[:80]
        base, n = nombre, 2
        while nombre in usados:
            nombre, n = f"{base} ({n})", n + 1
        usados.add(nombre)
        nombres[j] = nombre
    tarifas: dict[str, dict[int, float]] = defaultdict(dict)
    for fila in filas[i + 1:]:
        km = _num(fila[jkm]) if jkm < len(fila) else None
        if km is None:
            continue
        for j, nombre in nombres.items():
            v = _num(fila[j]) if j < len(fila) else None
            if v is not None and v > 0:
                tarifas[nombre][int(km)] = v
    tarifas = {n: t for n, t in tarifas.items() if len(t) >= 10}
    if not tarifas:
        raise ReferenciaError('La hoja "Tarifario" no tiene valores.')
    return tarifas, nombres


_RE_BUSCARV_TARIFA = re.compile(r"Tarifario!\$?([A-Z]+)\$?\d+:\$?[A-Z]+\$?\d+\s*,\s*(\d+)", re.IGNORECASE)


def _columna(letras: str) -> int:
    n = 0
    for c in letras.upper():
        n = n * 26 + ord(c) - 64
    return n - 1


def _tarifa_usada(datos: bytes, nombres: dict[int, str]) -> str | None:
    """La tarifa que usan las hojas de mercado diario: sale del BUSCARV a Tarifario."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=False)
    try:
        for hoja in ("TRIGO", "SOJA", "MAIZ"):
            if hoja not in wb.sheetnames:
                continue
            for fila in wb[hoja].iter_rows(max_row=60, max_col=20, values_only=True):
                for v in fila:
                    m = _RE_BUSCARV_TARIFA.search(v) if isinstance(v, str) else None
                    if m:
                        return nombres.get(_columna(m.group(1)) + int(m.group(2)) - 1)
    finally:
        wb.close()
    return None


def importar_xlsx(s: Session, datos: bytes, archivo: str = "") -> dict:
    """Reemplaza destinos y tarifario con las hojas "Ref" y "Tarifario" del xlsx."""
    import openpyxl

    if len(datos) > MAX_ARCHIVO:
        raise ReferenciaError("El archivo supera los 60 MB.")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 — cualquier cosa que no sea un xlsx
        raise ReferenciaError(f"No se pudo leer el xlsx: {e}") from None
    try:
        for hoja in ("Ref", "Tarifario"):
            if hoja not in wb.sheetnames:
                raise ReferenciaError(f'Falta la hoja "{hoja}" en el archivo.')
        destinos = _leer_ref(wb["Ref"])
        tarifas, nombres = _leer_tarifario(wb["Tarifario"])
    finally:
        wb.close()
    usada = _tarifa_usada(datos, nombres)

    from .tarifas import descartadas, nombres_pdf

    de_pdf = nombres_pdf(s)  # las cargadas desde el PDF de referencia no se tocan
    tarifas = {n: v for n, v in tarifas.items() if n not in descartadas(s)}  # las borradas a mano no vuelven
    if not tarifas and not de_pdf:
        raise ReferenciaError("Todas las tarifas de la planilla están borradas en la app.")
    s.execute(delete(DestinoReferencia).where(DestinoReferencia.manual.is_(False)))  # los cargados a mano quedan
    s.execute(delete(Tarifa).where(Tarifa.nombre.not_in(de_pdf)) if de_pdf else delete(Tarifa))
    s.add_all(DestinoReferencia(**d) for d in destinos)
    for nombre, valores in tarifas.items():
        if nombre not in de_pdf:
            s.add_all(Tarifa(nombre=nombre, km=km, pesos=v) for km, v in valores.items())
    actual = leer(s, "mercado_tarifa")
    if actual in de_pdf:  # se eligió una tarifa de PDF: la planilla no la cambia
        elegida = actual
    else:
        elegida = usada if usada in tarifas else (actual if actual in tarifas else (list(tarifas) or sorted(de_pdf))[-1])
    guardar(s, "mercado_tarifa", elegida)
    guardar(s, "mercado_importado", f"{_ahora():%Y-%m-%d %H:%M}" + (f" · {archivo[:80]}" if archivo else ""))
    s.commit()
    return {"destinos": len(destinos), "tarifas": list(tarifas), "tarifa": elegida, "tarifa_de_la_planilla": usada}


# --------------------------------------------------------------------------- cálculo

def _es_disponible(entrega: str | None, d: date) -> bool:
    """Sin mes de entrega, o con el mes en curso: "Dic" en diciembre sí, "Ene" no."""
    meses = _RE_MES.findall(entrega or "")
    return not meses or _MESES[d.month - 1] in meses


# "Gluten 24", "Gluten 24 mín.", "G26", "HB4 Gluten 28": el número de gluten de la calidad.
_RE_GLUTEN = re.compile(r"\b(?:gluten|glut|gl|gtn|g)\.?\s*(\d{2})\b", re.IGNORECASE)


def gluten(calidad: str | None) -> int | None:
    m = _RE_GLUTEN.search(calidad or "")
    return int(m.group(1)) if m and 15 <= int(m.group(1)) <= 45 else None


CONDICIONES = {"gluten": "Con gluten", "camara": "Cámara", "art12": "Art. 12", "otras": "Sin dato"}
_RE_CAMARA = re.compile(r"c[aá]mara|\bcam\b|\bcc\b", re.IGNORECASE)
_RE_ART12 = re.compile(r"\bart(?:[ií]culo)?\.?\s*12\b|\ba12\b", re.IGNORECASE)


def condicion(calidad: str | None) -> str:
    """Condición de calidad del trigo: gluten indicado, Cámara, Art. 12 u otras/sin dato."""
    if gluten(calidad) is not None:
        return "gluten"
    if _RE_CAMARA.search(calidad or ""):
        return "camara"
    if _RE_ART12.search(calidad or ""):
        return "art12"
    return "otras"


def _pasa_gluten(calidad: str | None, filtro: tuple | None) -> bool:
    """filtro = (desde, hasta, condiciones incluidas). El rango solo mira las de gluten indicado."""
    if not filtro:
        return True
    desde, hasta, incluir = filtro
    cond = condicion(calidad)
    if cond not in incluir:
        return False
    if cond != "gluten":
        return True
    g = gluten(calidad)
    return (desde is None or g >= desde) and (hasta is None or g <= hasta)


def _tc(s: Session, d: date, tipo: str) -> tuple[date, float] | None:
    fila = s.scalars(select(Dolar).where(Dolar.fecha <= d).order_by(Dolar.fecha.desc()).limit(1)).first()
    if not fila:
        return None
    valor = fila.compra if tipo == "compra" and fila.compra else fila.venta
    return fila.fecha, float(valor)


class _Flete:
    """Pesos por tonelada para unos km, con el descuento del tarifario aplicado.

    Si los km no están en la tabla toma el tramo anterior; pasado el máximo, el último.
    """

    def __init__(self, s: Session, nombre: str | None, descuento: float | None = None):
        desc = descuento_pct(s) if descuento is None else descuento
        f = 1 - desc / 100
        self.t = {km: float(p) * f for km, p in s.execute(select(Tarifa.km, Tarifa.pesos).where(Tarifa.nombre == nombre))}
        self.maximo = max(self.t) if self.t else None

    def __call__(self, km: int | None) -> float | None:
        if km is None or not self.t:
            return None
        if km <= 0:
            return 0.0
        if km in self.t:
            return self.t[km]
        menores = [k for k in self.t if k <= km]
        return self.t[max(menores)] if menores else self.t[min(self.t)]


def tarifario(s: Session, nombre: str | None = None) -> dict:
    """La tabla de una tarifa (por defecto, la que usa Mercado diario), con y sin descuento."""
    aj = ajustes(s)
    nombre = nombre if nombre in aj["tarifas"] else aj["tarifa"]
    desc = aj["descuento_pct"]
    filas = [{"km": km, "pesos": round(float(p), 2), "neto": round(float(p) * (1 - desc / 100), 2)}
             for km, p in s.execute(select(Tarifa.km, Tarifa.pesos).where(Tarifa.nombre == nombre).order_by(Tarifa.km))]
    return {"tarifas": aj["tarifas"], "tarifa": nombre, "en_uso": aj["tarifa"], "descuento_pct": desc,
            "km_max": filas[-1]["km"] if filas else None, "filas": filas}


def cotizar_flete(s: Session, km: float, nombre: str | None = None, toneladas: float | None = None) -> dict:
    """Flete por tonelada (y total, si se pasan toneladas) para unos km."""
    if km is None or km < 0 or km > 10000:
        raise ReferenciaError("Los km van de 0 a 10.000.")
    if toneladas is not None and not 0 < toneladas <= 100000:
        raise ReferenciaError("Las toneladas tienen que ser más de 0.")
    aj = ajustes(s)
    nombre = nombre if nombre in aj["tarifas"] else aj["tarifa"]
    base = _Flete(s, nombre, descuento=0)
    if not base.t:
        raise ReferenciaError("No hay tarifario cargado: se sube con la planilla en Configuración → Mercado diario.")
    km_tabla = int(km)
    if km_tabla not in base.t:
        menores = [k for k in base.t if k <= km_tabla]
        km_tabla = max(menores) if menores else min(base.t)
    pesos = base(int(km))
    desc = aj["descuento_pct"]
    neto = pesos * (1 - desc / 100)
    res = {"tarifa": nombre, "km": km, "km_tabla": km_tabla if km > 0 else 0, "fuera_de_tabla": km > base.maximo,
           "km_max": base.maximo, "descuento_pct": desc, "pesos": round(pesos, 2),
           "descuento": round(pesos - neto, 2), "neto": round(neto, 2), "toneladas": toneladas}
    if toneladas:
        res["total"] = round(neto * toneladas, 2)
        res["total_sin_descuento"] = round(pesos * toneladas, 2)
    # En dólares, con el BNA divisa que usa Mercado diario (el último publicado)
    tc = _tc(s, _ahora().date(), aj["tc"])
    res["tc"] = {"tipo": aj["tc"], "valor": tc[1], "fecha": tc[0].isoformat()} if tc else None
    if tc:
        res["neto_usd"] = round(neto / tc[1], 2)
        res["pesos_usd"] = round(pesos / tc[1], 2)
        if toneladas:
            res["total_usd"] = round(neto * toneladas / tc[1], 2)
    return res


def _sin_extremos(ofertas: list[dict]) -> list[dict]:
    valores = [o["ars"] for o in ofertas if o["ars"] is not None]
    if len(valores) < 5:
        return ofertas
    m = statistics.median(valores)
    return [o for o in ofertas if o["ars"] is None or m / 2 <= o["ars"] <= m * 2]


def _ofertas_del_dia(s: Session, grano: str, d: date, solo_disponible: bool, tc: float | None,
                     filtro_gluten: tuple | None = None):
    inicio = datetime.combine(d, datetime.min.time())
    filas = s.execute(
        select(Cotizacion, Mensaje.corredor).join(Mensaje)
        .where(Mensaje.eliminado.is_(False), Cotizacion.grano == grano, Cotizacion.modalidad == "precio",
               Cotizacion.precio.is_not(None), Cotizacion.fecha >= inicio, Cotizacion.fecha < inicio + timedelta(days=1))
        .order_by(Cotizacion.fecha)
    ).all()
    ofertas = []
    for c, corredor in filas:
        if solo_disponible and not _es_disponible(c.entrega, d):
            continue
        if not _pasa_gluten(c.calidad, filtro_gluten):
            continue
        precio = float(c.precio)
        ars = precio if c.moneda == "ARS" else (precio * tc if tc else None)
        for nombre in (c.destino or "").split(" / "):
            if not nombre.strip():
                continue
            ofertas.append({
                "destino": nombre.strip(), "clave": clave_destino(nombre), "corredor": c.corredor or corredor,
                "precio": precio, "moneda": c.moneda, "ars": round(ars) if ars is not None else None,
                "calidad": c.calidad, "gluten": gluten(c.calidad), "entrega": c.entrega, "plazo": c.plazo_pago,
                "hora": c.fecha.strftime("%H:%M"), "cotizacion_id": c.id,
            })
    por_destino: dict[str, list[dict]] = defaultdict(list)
    for o in _sin_extremos(ofertas):
        por_destino[o["clave"]].append(o)
    return por_destino


def _mejor(ofertas: list[dict]) -> dict | None:
    con = [o for o in ofertas if o["ars"] is not None]
    return max(con, key=lambda o: o["ars"]) if con else None


def fechas_con_datos(s: Session, grano: str, limite: int = 90) -> list[date]:
    dia = func.date(Cotizacion.fecha)
    res = s.execute(
        select(dia).join(Mensaje)
        .where(Mensaje.eliminado.is_(False), Cotizacion.grano == grano, Cotizacion.modalidad == "precio",
               Cotizacion.precio.is_not(None))
        .group_by(dia).order_by(dia.desc()).limit(limite)
    ).scalars()
    return [date.fromisoformat(x) for x in res if x]


def _calidades(s: Session, grano: str, desde: date) -> list[str | None]:
    return list(s.execute(
        select(Cotizacion.calidad).join(Mensaje)
        .where(Mensaje.eliminado.is_(False), Cotizacion.grano == grano, Cotizacion.modalidad == "precio",
               Cotizacion.fecha >= datetime.combine(desde, datetime.min.time()))
        .group_by(Cotizacion.calidad)
    ).scalars())


def glutenes(s: Session, grano: str, desde: date) -> list[int]:
    """Valores de gluten que aparecen en las cotizaciones del grano desde esa fecha."""
    return sorted({g for g in map(gluten, _calidades(s, grano, desde)) if g is not None})


def condiciones(s: Session, grano: str, desde: date) -> list[str]:
    """Condiciones (gluten, Cámara, Art. 12, sin dato) que aparecen desde esa fecha, en orden fijo."""
    hay = set(map(condicion, _calidades(s, grano, desde)))
    return [c for c in CONDICIONES if c in hay]


def calcular(s: Session, grano: str | None = None, fecha: date | None = None, solo_disponible: bool = True,
             gluten_desde: int | None = None, gluten_hasta: int | None = None, sin_gluten: bool = True,
             incluir: set[str] | None = None) -> dict:
    aj = ajustes(s)
    granos = [g for g, in s.execute(
        select(Cotizacion.grano).join(Mensaje)
        .where(Mensaje.eliminado.is_(False), Cotizacion.grano.is_not(None), Cotizacion.modalidad == "precio")
        .group_by(Cotizacion.grano).order_by(func.count().desc()))]
    if not grano or grano not in granos:
        grano = next((g for g in ("Trigo", "Soja", "Maíz") if g in granos), granos[0] if granos else None)
    if gluten_desde is not None and gluten_hasta is not None and gluten_desde > gluten_hasta:
        gluten_desde, gluten_hasta = gluten_hasta, gluten_desde
    # El gluten solo aplica al trigo.
    incluir = set(CONDICIONES) if not incluir else incluir & set(CONDICIONES)
    if not sin_gluten:
        incluir = {"gluten"}
    filtro = (gluten_desde, gluten_hasta, incluir) if grano == "Trigo" else None
    base = {"grano": grano, "granos": granos, "ajustes": aj, "solo_disponible": solo_disponible,
            "gluten": {"desde": gluten_desde, "hasta": gluten_hasta,
                       "condiciones": [c for c in CONDICIONES if c in incluir]} if filtro else None,
            "fecha": None, "fecha_anterior": None, "fechas": [], "tc": None, "grupos": [], "sin_referencia": []}
    if not grano:
        return base
    fechas = fechas_con_datos(s, grano)
    if not fechas:
        return base
    if fecha is None or fecha not in fechas:
        fecha = next((f for f in fechas if fecha is None or f <= fecha), fechas[-1])
    anterior = next((f for f in fechas if f < fecha), None)

    tc = _tc(s, fecha, aj["tc"])
    tc_ant = _tc(s, anterior, aj["tc"]) if anterior else None
    hoy = _ofertas_del_dia(s, grano, fecha, solo_disponible, tc[1] if tc else None, filtro)
    ayer = (_ofertas_del_dia(s, grano, anterior, solo_disponible, tc_ant[1] if tc_ant else None, filtro)
            if anterior else {})

    # Primero la fila del grano; si la plaza solo está cargada para otro grano,
    # sirven sus km (se marca en la fila).
    refs = referencias_por_clave(s, grano)
    flete = _Flete(s, aj["tarifa"])
    com = aj["comision_pct"] / 100
    valor_tc = tc[1] if tc else None

    filas = []
    for clave in set(hoy) | set(ayer):
        mejor = _mejor(hoy.get(clave, []))
        previo = _mejor(ayer.get(clave, []))
        ref = refs.get(clave)
        nombre = (mejor or previo or {}).get("destino") or clave.title()
        precio = mejor["ars"] if mejor else None
        f = {
            "destino": nombre, "clave": clave, "precio": precio,
            "precio_anterior": previo["ars"] if previo else None,
            "diferencia": precio - previo["ars"] if precio is not None and previo else None,
            "tipo": ref.tipo if ref else "sin_referencia",
            "referencia": ref.nombre if ref else None,
            "referencia_de_otro_grano": bool(ref and ref.grano not in (grano, None)),
            "km": ref.km if ref else None, "criterio": ref.criterio if ref else None, "flete": None, "neto": None, "comision": None,
            "neto_productor": None, "usd_bruto": None, "usd_neto": None, "desc_vs_mejor": None,
            "corredor": mejor["corredor"] if mejor else None,
            "moneda_original": mejor["moneda"] if mejor else None,
            "ofertas": hoy.get(clave, []), "ofertas_anteriores": len(ayer.get(clave, [])),
        }
        if precio is not None:
            fl = flete(f["km"]) if ref else None
            f["comision"] = round(precio * com)
            if fl is not None:
                f["flete"] = round(fl)
                f["neto"] = round(precio - fl)
                f["neto_productor"] = round(precio - fl - precio * com)
            if valor_tc:
                f["usd_bruto"] = round(precio / valor_tc, 2)
                if f["neto"] is not None:
                    f["usd_neto"] = round(f["neto"] / valor_tc, 2)
        filas.append(f)

    netos = [f["neto_productor"] for f in filas if f["neto_productor"] is not None]
    mejor_neto = max(netos) if netos else None
    for f in filas:
        if f["neto_productor"] is not None:
            f["desc_vs_mejor"] = f["neto_productor"] - mejor_neto
            f["es_mejor"] = f["neto_productor"] == mejor_neto

    def orden(f):
        return (f["precio"] is None, -(f["neto_productor"] if f["neto_productor"] is not None else f["precio"] or 0))

    grupos = []
    for tipo in ("interno", "exportacion", "sin_referencia"):
        del_tipo = sorted((f for f in filas if f["tipo"] == tipo), key=orden)
        if del_tipo:
            grupos.append({"tipo": tipo, "titulo": TIPOS[tipo], "filas": del_tipo})

    base.update({
        "fecha": fecha.isoformat(), "fecha_anterior": anterior.isoformat() if anterior else None,
        "fechas": [f.isoformat() for f in fechas],
        "tc": {"tipo": aj["tc"], "valor": valor_tc, "fecha": tc[0].isoformat()} if tc else None,
        "grupos": grupos, "mejor_neto": mejor_neto,
        "sin_referencia": sorted({f["destino"] for f in filas if f["tipo"] == "sin_referencia"}),
        "tarifa": aj["tarifa"], "descuento_pct": aj["descuento_pct"],
        # Para los desplegables de gluten: lo que existe en el período de la pantalla.
        "glutenes": glutenes(s, grano, fechas[-1]) if grano == "Trigo" else [],
        "condiciones": [{"clave": c, "nombre": CONDICIONES[c]} for c in condiciones(s, grano, fechas[-1])]
        if grano == "Trigo" else [],
    })
    return base
