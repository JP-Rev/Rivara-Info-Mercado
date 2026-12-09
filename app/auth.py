"""Login propio de Info Mercado: usuarios en la base SQLite y sesión por cookie.

- Contraseñas con scrypt (biblioteca estándar, sin dependencias nuevas).
- La cookie lleva un token al azar; en la base solo se guarda su SHA-256, así que
  una copia de la base no sirve para entrar.
- Cerrar sesión, cambiar la clave o desactivar un usuario borra sus sesiones:
  el efecto es inmediato.
- La cookie tiene nombre propio (no `rivara_he`): las cookies no se aíslan por
  puerto, y pisar la del portal le cerraría la sesión a todas las apps.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .db import get_session
from .models import Sesion, Usuario

COOKIE = "rivara_infomercado"
DURACION_RECORDAR = timedelta(days=7)
DURACION_SIN_RECORDAR = timedelta(hours=12)
CLAVE_MINIMA = 10

# scrypt: n=2^14, r=8, p=1 → ~16 MB y unas decenas de ms por intento.
_N, _R, _P = 2**14, 8, 1


def hashear_clave(clave: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=_N, r=_R, p=_P, dklen=32)
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return f"scrypt${_N}${_R}${_P}${b(sal)}${b(h)}"


def verificar_clave(clave: str, guardado: str) -> bool:
    try:
        alg, n, r, p, sal, h = guardado.split("$")
        if alg != "scrypt":
            return False
        calc = hashlib.scrypt(clave.encode(), salt=base64.b64decode(sal), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


# Un hash válido de una clave al azar: se verifica contra él cuando el usuario no
# existe, para que el tiempo de respuesta no delate qué usuarios hay.
_HASH_FALSO = hashear_clave(secrets.token_urlsafe(16))


def validar_clave_nueva(clave: str) -> None:
    if len(clave) < CLAVE_MINIMA:
        raise ValueError(f"La contraseña tiene que tener al menos {CLAVE_MINIMA} caracteres.")


def normalizar_usuario(usuario: str) -> str:
    return usuario.strip().lower()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --------------------------------------------------------------------------- intentos fallidos

_MAX_FALLOS, _VENTANA = 10, 15 * 60
_fallos: dict[str, deque] = defaultdict(deque)


def _bloqueado(clave: str) -> bool:
    cola, ahora = _fallos[clave], time.monotonic()
    while cola and ahora - cola[0] > _VENTANA:
        cola.popleft()
    return len(cola) >= _MAX_FALLOS


def _anotar_fallo(clave: str) -> None:
    _fallos[clave].append(time.monotonic())


# --------------------------------------------------------------------------- sesiones


def autenticar(s: Session, usuario: str, clave: str, ip: str) -> Usuario:
    if _bloqueado(ip):
        raise HTTPException(429, "Demasiados intentos fallidos. Esperá 15 minutos y probá de nuevo.")
    u = s.scalar(select(Usuario).where(Usuario.usuario == normalizar_usuario(usuario)))
    ok = verificar_clave(clave, u.clave_hash if u else _HASH_FALSO)
    if not u or not ok or not u.activo:
        _anotar_fallo(ip)
        raise HTTPException(401, "Usuario o contraseña incorrectos.")
    _fallos.pop(ip, None)
    return u


def crear_sesion(s: Session, u: Usuario, recordar: bool) -> tuple[str, timedelta]:
    token = secrets.token_urlsafe(32)
    duracion = DURACION_RECORDAR if recordar else DURACION_SIN_RECORDAR
    ahora = datetime.now()
    s.execute(delete(Sesion).where(Sesion.expira < ahora))  # limpieza de vencidas
    s.add(Sesion(token_hash=_hash_token(token), usuario_id=u.id, expira=ahora + duracion))
    u.ultimo_ingreso = ahora
    s.commit()
    return token, duracion


def cerrar_sesion(s: Session, token: str | None) -> None:
    if token:
        s.execute(delete(Sesion).where(Sesion.token_hash == _hash_token(token)))
        s.commit()


def cerrar_sesiones_de(s: Session, usuario_id: int, salvo_token: str | None = None) -> None:
    q = delete(Sesion).where(Sesion.usuario_id == usuario_id)
    if salvo_token:
        q = q.where(Sesion.token_hash != _hash_token(salvo_token))
    s.execute(q)


def usuario_de_request(request: Request, s: Session) -> Usuario | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    ses = s.scalar(select(Sesion).where(Sesion.token_hash == _hash_token(token)))
    if not ses or ses.expira < datetime.now() or not ses.usuario.activo:
        return None
    return ses.usuario


def requiere_usuario(request: Request, s: Session = Depends(get_session)) -> Usuario:
    u = usuario_de_request(request, s)
    if u is None:
        raise HTTPException(401, "Iniciá sesión.")
    return u


def requiere_admin(u: Usuario = Depends(requiere_usuario)) -> Usuario:
    if not u.es_admin:
        raise HTTPException(403, "Requiere permisos de administrador.")
    return u
