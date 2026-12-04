import os

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import DATABASE_URL

if DATABASE_URL.startswith("sqlite:///./"):
    os.makedirs(os.path.dirname(DATABASE_URL.removeprefix("sqlite:///")) or ".", exist_ok=True)

_extra = {}
if DATABASE_URL.startswith("sqlite"):
    _extra["connect_args"] = {"check_same_thread": False}
    if DATABASE_URL == "sqlite://":  # en memoria (tests): una sola conexión compartida
        _extra["poolclass"] = StaticPool
engine = create_engine(DATABASE_URL, pool_pre_ping=True, **_extra)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_session():
    with SessionLocal() as s:
        yield s
