"""Compradores de granos: agenda con ubicación, contactos, granos y observaciones.

Se carga subiendo la planilla "Listado de Compradores" (xlsx) o a mano. Al
importar, una empresa que ya está se actualiza (se compara sin acentos ni
mayúsculas) y una nueva se agrega: nunca se borra nada por importar.
"""

from __future__ import annotations

import io
import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Comprador

MAX_XLSX = 10 * 1024 * 1024

# Nombre canónico de cada grano según cómo se lo escribe.
_GRANOS = {"soja": "Soja", "trigo": "Trigo", "maiz": "Maíz", "girasol": "Girasol", "cebada": "Cebada",
           "sorgo": "Sorgo", "colza": "Colza", "avena": "Avena"}
ORDEN_GRANOS = ["Soja", "Trigo", "Maíz", "Girasol", "Cebada", "Sorgo", "Colza", "Avena"]

# Encabezados de la planilla → campo. Se busca por comienzo, sin acentos.
_COLUMNAS = [("empresa", "empresa"), ("ubicac", "ubicacion"), ("localidad", "ubicacion"), ("contacto 1", "contacto1"),
             ("contacto 2", "contacto2"), ("contacto", "contacto1"), ("grano", "granos"), ("observ", "observaciones")]


class CompradorError(ValueError):
    pass


def norm(t: str | None) -> str:
    t = unicodedata.normalize("NFKD", t or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", t).strip()


def _limpio(v) -> str | None:
    if v is None:
        return None
    t = str(v).replace("\r\n", "\n").strip()
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    return t or None


def granos_de(texto: str | list[str] | None) -> list[str]:
    """ "Soja/ Trigo / Maiz" → ["Soja", "Trigo", "Maíz"]. Lo que no se reconoce se descarta."""
    partes = texto if isinstance(texto, list) else re.split(r"[/,;+\n]|\by\b", texto or "")
    vistos = []
    for p in partes:
        g = _GRANOS.get(norm(p))
        if g and g not in vistos:
            vistos.append(g)
    return sorted(vistos, key=ORDEN_GRANOS.index)


def publico(c: Comprador) -> dict:
    return {"id": c.id, "empresa": c.empresa, "ubicacion": c.ubicacion, "contacto1": c.contacto1,
            "contacto2": c.contacto2, "granos": [g for g in (c.granos or "").split(",") if g],
            "observaciones": c.observaciones}


def listar(s: Session) -> list[dict]:
    filas = s.scalars(select(Comprador)).all()
    # Orden alfabético sin signos: "(Huelquen) Don Pedro" va con la H.
    return [publico(c) for c in sorted(filas, key=lambda c: re.sub(r"[^\w ]", "", norm(c.empresa)).strip())]


def _aplicar(c: Comprador, d: dict) -> None:
    empresa = _limpio(d.get("empresa"))
    if not empresa:
        raise CompradorError("Falta la empresa.")
    c.empresa = empresa[:200]
    c.ubicacion = (_limpio(d.get("ubicacion")) or "")[:200] or None
    c.contacto1 = _limpio(d.get("contacto1"))
    c.contacto2 = _limpio(d.get("contacto2"))
    c.granos = ",".join(granos_de(d.get("granos")))
    c.observaciones = _limpio(d.get("observaciones"))


def crear(s: Session, d: dict) -> dict:
    c = Comprador()
    _aplicar(c, d)
    s.add(c)
    s.commit()
    return publico(c)


def cambiar(s: Session, cid: int, d: dict) -> dict | None:
    c = s.get(Comprador, cid)
    if c is None:
        return None
    _aplicar(c, d)
    s.commit()
    return publico(c)


def borrar(s: Session, cid: int) -> bool:
    c = s.get(Comprador, cid)
    if c is None:
        return False
    s.delete(c)
    s.commit()
    return True


def leer_xlsx(datos: bytes) -> list[dict]:
    import openpyxl

    if len(datos) > MAX_XLSX:
        raise CompradorError("El archivo supera los 10 MB.")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 — cualquier cosa que no sea un xlsx
        raise CompradorError(f"No se pudo leer el xlsx: {e}") from None
    try:
        for ws in wb.worksheets:
            filas = list(ws.iter_rows(max_row=2000, max_col=30, values_only=True))
            for i, fila in enumerate(filas[:30]):
                cols: dict[str, int] = {}
                for j, v in enumerate(fila):
                    t = norm(str(v)) if v is not None else ""
                    for prefijo, campo in _COLUMNAS:
                        if t.startswith(prefijo) and campo not in cols:
                            cols[campo] = j
                            break
                if "empresa" not in cols:
                    continue
                salida = []
                for f in filas[i + 1:]:
                    d = {campo: (f[j] if j < len(f) else None) for campo, j in cols.items()}
                    if _limpio(d.get("empresa")):
                        salida.append(d)
                return salida
    finally:
        wb.close()
    raise CompradorError('No se encontró la fila de encabezados (una columna "Empresa").')


def importar_xlsx(s: Session, datos: bytes) -> dict:
    filas = leer_xlsx(datos)
    if not filas:
        raise CompradorError("La planilla no tiene compradores.")
    existentes = {norm(c.empresa): c for c in s.scalars(select(Comprador))}
    nuevos = actualizados = 0
    for d in filas:
        c = existentes.get(norm(_limpio(d.get("empresa"))))
        if c is None:
            c = Comprador()
            s.add(c)
            existentes[norm(_limpio(d.get("empresa")))] = c
            nuevos += 1
        else:
            actualizados += 1
        _aplicar(c, d)
    s.commit()
    return {"nuevos": nuevos, "actualizados": actualizados, "total": len(existentes)}
