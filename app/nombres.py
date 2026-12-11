"""Nombres de grupos y contactos desde Evolution API.

El mensaje de un grupo no trae el nombre del grupo (solo su identificador
"1203…@g.us"), y el de un contacto trae el nombre que esa persona eligió en
su WhatsApp (a veces un "."). Acá se consultan:

- GET  /group/fetchAllGroups/{instancia}?getParticipants=false → nombre (subject) de cada grupo
- GET  /group/findGroupInfos/{instancia}?groupJid=…           → un grupo (al aparecer uno nuevo)
- POST /chat/findContacts/{instancia}                         → contactos que conoce la instancia

y se guarda el resultado en Fuente.nombre ("Nombre en WhatsApp").
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import quote
from urllib.request import Request, urlopen

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import Fuente

log = logging.getLogger("uvicorn.error")


class EvolutionError(RuntimeError):
    pass


def _api(metodo: str, ruta: str, cuerpo: dict | None = None, timeout: int = 20):
    if not config.EVOLUTION_API_KEY:
        raise EvolutionError("Falta EVOLUTION_API_KEY en el .env de la app.")
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    req = Request(f"{config.EVOLUTION_URL}{ruta}", data=datos, method=metodo,
                  headers={"apikey": config.EVOLUTION_API_KEY, "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except Exception as e:  # noqa: BLE001 — el motivo se muestra al admin
        raise EvolutionError(f"{metodo} {ruta.split('?')[0]}: {e}") from None


def _lista(res) -> list[dict]:
    """Evolution a veces devuelve la lista directa y a veces envuelta."""
    if isinstance(res, list):
        return [x for x in res if isinstance(x, dict)]
    if isinstance(res, dict):
        for k in ("groups", "contacts", "data", "response"):
            if isinstance(res.get(k), list):
                return _lista(res[k])
    return []


def nombre_util(nombre, jid: str = "") -> str | None:
    """Descarta lo que no sirve como nombre: ".", "~", el número mismo."""
    n = re.sub(r"\s+", " ", str(nombre or "")).strip()
    if len(n) < 2 or not re.search(r"[A-Za-zÀ-ÿ]", n):
        return None
    if n.lstrip("+").replace(" ", "") == jid.split("@")[0]:
        return None
    return n[:200]


def _instancia() -> str:
    return quote(config.EVOLUTION_INSTANCIA)


def grupos() -> dict[str, str]:
    res = _api("GET", f"/group/fetchAllGroups/{_instancia()}?getParticipants=false", timeout=60)
    out = {}
    for g in _lista(res):
        jid, nombre = g.get("id") or g.get("jid"), g.get("subject") or g.get("name")
        if jid and nombre_util(nombre, jid):
            out[jid] = nombre_util(nombre, jid)
    return out


def nombre_grupo(jid: str) -> str | None:
    """Nombre de un grupo. En las comunidades findGroupInfos a veces no trae el
    nombre del grupo de avisos: entonces se busca en la lista de todos los grupos."""
    try:
        res = _api("GET", f"/group/findGroupInfos/{_instancia()}?groupJid={quote(jid)}", timeout=10)
        g = res if isinstance(res, dict) else {}
        nombre = nombre_util(g.get("subject") or g.get("name"), jid)
    except EvolutionError as e:
        log.info("nombres: findGroupInfos %s: %s", jid, e)
        nombre = None
    return nombre or grupos().get(jid)


def contactos() -> dict[str, str]:
    res = _api("POST", f"/chat/findContacts/{_instancia()}", {"where": {}}, timeout=60)
    out = {}
    for c in _lista(res):
        jid = c.get("remoteJid") or c.get("id") or ""
        # name = agenda del teléfono (si WhatsApp la sincronizó); pushName = el que eligió la persona
        for campo in ("name", "verifiedName", "pushName", "notify"):
            n = nombre_util(c.get(campo), jid)
            if n:
                out[jid] = n
                break
    return out


def actualizar_fuentes(s: Session) -> dict:
    """Completa "Nombre en WhatsApp" de cada fuente. No toca el nombre del corredor."""
    res = {"grupos": 0, "contactos": 0, "sin_nombre": [], "errores": []}
    try:
        gs = grupos()
    except EvolutionError as e:
        gs = {}
        res["errores"].append(f"Grupos: {e}")
    try:
        cs = contactos()
    except EvolutionError as e:
        cs = {}
        res["errores"].append(f"Contactos: {e}")
    for f in s.scalars(select(Fuente)):
        nombre = gs.get(f.jid) if f.jid.endswith("@g.us") else cs.get(f.jid)
        if nombre and nombre != f.nombre:
            f.nombre = nombre
            res["grupos" if f.jid.endswith("@g.us") else "contactos"] += 1
        elif not nombre_util(f.nombre, f.jid):
            res["sin_nombre"].append(f.corredor or f.jid)
    s.commit()
    log.info("nombres: %d grupos y %d contactos actualizados, %d errores",
             res["grupos"], res["contactos"], len(res["errores"]))
    return res
