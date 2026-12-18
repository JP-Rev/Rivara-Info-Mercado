"""Compradores de granos: agenda con ubicación, contactos, granos y observaciones.

Se carga a mano desde la app (la planilla original se importó una sola vez).
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Comprador

# Nombre canónico de cada grano según cómo se lo escribe.
_GRANOS = {"soja": "Soja", "trigo": "Trigo", "maiz": "Maíz", "girasol": "Girasol", "cebada": "Cebada",
           "sorgo": "Sorgo", "colza": "Colza", "avena": "Avena"}
ORDEN_GRANOS = ["Soja", "Trigo", "Maíz", "Girasol", "Cebada", "Sorgo", "Colza", "Avena"]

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
