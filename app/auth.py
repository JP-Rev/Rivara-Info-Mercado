"""Sesión: la del portal Rivara (cookie `rivara_he`). Info Mercado no tiene login propio.

- El portal firma un JWT HS256 con `JWT_SECRET` y lo deja en la cookie
  `rivara_he`. Las cookies no se aíslan por puerto, así que llega también a
  :1014. Acá se valida con el MISMO `JWT_SECRET` (va en el .env, nunca en el repo).
- Quién entra lo decide el portal: con `PORTAL_INTERNO_URL` configurado, se le
  pregunta al portal (`/api/auth/me`, con la misma cookie) si el usuario está
  activo y tiene Info Mercado asignada. La respuesta se guarda `PORTAL_CACHE_SEG`
  segundos para no consultarlo en cada pedido. Ahí también sale si es admin.
- Sin `PORTAL_INTERNO_URL` alcanza con un token válido y el admin sale del
  `role` del token (ADMIN u OPERADOR).
- Esta app nunca escribe `rivara_he`. "Cerrar sesión" la borra (es la misma
  cookie del host), así que cierra el portal y todas las apps: la UI lo avisa.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from datetime import datetime
from urllib.parse import urlsplit

import jwt
from fastapi import Depends, HTTPException, Request

from . import config

log = logging.getLogger("uvicorn.error")

COOKIE = "rivara_he"


# Áreas que se pueden gestionar sin ser administrador del portal. Los admin del
# portal pueden todo y son los únicos que asignan permisos.
AREAS = {
    "fuentes": "Fuentes y corredores (incluye importar chat y reprocesar)",
    "cotizaciones": "Corregir cotizaciones y mensajes",
    "tarifario": "Tarifario (descuento, tarifas y aviso)",
    "compradores": "Compradores de granos (alta, edición y baja)",
    "configuracion": "Configuración (mercado diario, destinos, dólar y avisos por mail)",
}


@dataclass(frozen=True)
class UsuarioPortal:
    id: str  # en el portal es TEXT (UUID), no un número
    email: str
    nombre: str
    es_admin: bool  # administrador del portal
    permisos: frozenset = field(default_factory=frozenset)

    def puede(self, area: str) -> bool:
        return self.es_admin or area in self.permisos

    def publico(self) -> dict:
        return {"id": self.id, "email": self.email, "nombre": self.nombre, "usuario": self.email,
                "es_admin": self.es_admin, "permisos": sorted(a for a in AREAS if self.puede(a))}


class PortalNoResponde(Exception):
    pass


def _token_valido(token: str) -> dict | None:
    if not token or not config.JWT_SECRET:
        return None
    try:
        # `sub` es el id del usuario en el portal (un UUID). Por las dudas no se le
        # exige tipo: PyJWT >= 2.10 rechaza un `sub` numérico si lo verifica.
        return jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"],
                          options={"require": ["sub", "exp"], "verify_sub": False})
    except jwt.PyJWTError:
        return None


# --------------------------------------------------------------------------- consulta al portal

_cache: dict[str, tuple[float, UsuarioPortal | None]] = {}
_cache_lock = threading.Lock()


def _es_esta_app(a: dict) -> bool:
    if config.PORTAL_APP_ID and str(a.get("id")) == config.PORTAL_APP_ID:
        return True
    if str(a.get("puerto") or "") == str(config.PORTAL_APP_PUERTO):
        return True
    url = a.get("url") or ""
    try:
        return bool(url) and urlsplit(url if "//" in url else "//" + url).port == config.PORTAL_APP_PUERTO
    except ValueError:
        return False


def _consultar_portal(token: str) -> UsuarioPortal | None:
    """None = el portal dice que no (sesión inválida o sin la app asignada)."""
    req = urllib.request.Request(f"{config.PORTAL_INTERNO_URL}/api/auth/me",
                                 headers={"Cookie": f"{COOKIE}={token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            datos = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return None
        raise PortalNoResponde(f"HTTP {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PortalNoResponde(str(e)) from e
    u = datos.get("usuario") or {}
    if not u.get("activo", True) or not any(_es_esta_app(a) for a in datos.get("apps") or []):
        return None
    return UsuarioPortal(id=str(u.get("id") or ""), email=u.get("email") or "", nombre=u.get("nombre") or "",
                         es_admin=bool(u.get("esAdmin")))


def _usuario_por_portal(token: str) -> UsuarioPortal | None:
    clave = hashlib.sha256(token.encode()).hexdigest()
    ahora = time.monotonic()
    with _cache_lock:
        hit = _cache.get(clave)
        if hit and hit[0] > ahora:
            return hit[1]
    try:
        u = _consultar_portal(token)
    except PortalNoResponde as e:
        log.warning("auth: no se pudo consultar el portal (%s): %s", config.PORTAL_INTERNO_URL, e)
        raise HTTPException(503, "No se pudo consultar el portal para validar la sesión. Probá en un rato.") from e
    with _cache_lock:
        if len(_cache) > 500:
            _cache.clear()
        # Un "no" se guarda poco: si el admin le asigna la app, que entre enseguida.
        _cache[clave] = (ahora + (config.PORTAL_CACHE_SEG if u else 5), u)
    return u


def limpiar_cache() -> None:
    with _cache_lock:
        _cache.clear()


# --------------------------------------------------------------------------- dependencias


def usuario_de_request(request: Request) -> UsuarioPortal | None:
    token = request.cookies.get(COOKIE) or ""
    payload = _token_valido(token)
    if payload is None:
        return None
    if config.PORTAL_INTERNO_URL:
        return _usuario_por_portal(token)
    return UsuarioPortal(id=str(payload["sub"]), email=payload.get("email") or "",
                         nombre=payload.get("name") or "", es_admin=payload.get("role") == "ADMIN")


# Último acceso: se escribe a lo sumo cada 5 minutos por usuario.
_anotado: dict[str, float] = {}


def _con_permisos(u: UsuarioPortal) -> UsuarioPortal:
    """Suma los permisos de la app y anota que entró (para la pantalla Permisos)."""
    from .db import SessionLocal
    from .models import PermisoUsuario

    with SessionLocal() as s:
        p = s.get(PermisoUsuario, u.id)
        ahora = time.monotonic()
        if p is None or ahora - _anotado.get(u.id, 0) > 300 or (p.email, p.nombre) != (u.email, u.nombre):
            if p is None:
                p = PermisoUsuario(usuario_id=u.id, permisos="")
                s.add(p)
            p.email, p.nombre, p.ultimo_acceso = u.email or None, u.nombre or None, datetime.now()
            s.commit()
            _anotado[u.id] = ahora
        permisos = frozenset(a for a in (p.permisos or "").split(",") if a in AREAS)
    return replace(u, permisos=permisos)


def requiere_usuario(request: Request) -> UsuarioPortal:
    u = usuario_de_request(request)
    if u is None:
        raise HTTPException(401, "Entrá desde el portal.")
    return _con_permisos(u)


def requiere_admin(u: UsuarioPortal = Depends(requiere_usuario)) -> UsuarioPortal:
    """Administrador del portal: el único que asigna permisos."""
    if not u.es_admin:
        raise HTTPException(403, "Requiere ser administrador del portal.")
    return u


def requiere_permiso(area: str):
    assert area in AREAS, area

    def dependencia(u: UsuarioPortal = Depends(requiere_usuario)) -> UsuarioPortal:
        if not u.puede(area):
            raise HTTPException(403, f"No tenés permiso para gestionar: {AREAS[area]}.")
        return u
    return dependencia


def url_portal(request: Request) -> str:
    """Adonde mandar al navegador: PORTAL_URL o el mismo host por el que entró, en :1003."""
    if config.PORTAL_URL:
        return config.PORTAL_URL
    host = (request.headers.get("host") or "").rsplit(":", 1)[0] or request.url.hostname or "localhost"
    return f"{request.url.scheme}://{host}:{config.PORTAL_PUERTO}/"
