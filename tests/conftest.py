import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DATABASE_URL", "sqlite://")  # en memoria
os.environ.setdefault("WEBHOOK_TOKEN", "secreto-test")
os.environ.setdefault("DOLAR_ACTIVO", "false")  # sin consultas al BNA
os.environ.setdefault("JWT_SECRET", "secreto-jwt-de-prueba-con-largo-suficiente")
os.environ["PORTAL_INTERNO_URL"] = ""  # sin portal: alcanza con el token


def token_portal(sub=1, role="OPERADOR", email="x@rivara.com.ar", name="X", secreto=None, exp_seg=3600):
    """Un JWT como el que firma el portal en la cookie rivara_he."""
    import time
    import jwt
    return jwt.encode({"sub": sub, "email": email, "name": name, "role": role, "exp": int(time.time()) + exp_seg},
                      secreto or os.environ["JWT_SECRET"], algorithm="HS256")


def cliente_portal(app, **kw):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    c.cookies.set("rivara_he", token_portal(**kw))
    return c
