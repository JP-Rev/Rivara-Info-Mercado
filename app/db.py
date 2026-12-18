"""Conexión a la base SQLite.

En el servidor la base vive en /storage/infomercado/infomercado.db (montado como
/data en el contenedor). Ver docs/contrato-despliegue-apps.md §7 de
Rivara-Infraestructura: se monta el DIRECTORIO, nunca el archivo .db.
"""

import os

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import DATABASE_URL

if not DATABASE_URL.startswith("sqlite:"):
    raise RuntimeError("DATABASE_URL tiene que ser SQLite (sqlite:////data/infomercado.db)")

_ruta = DATABASE_URL.removeprefix("sqlite:///")
if _ruta and DATABASE_URL != "sqlite://":
    os.makedirs(os.path.dirname(os.path.abspath(_ruta)), exist_ok=True)

_extra = {"connect_args": {"check_same_thread": False, "timeout": 5}}
if DATABASE_URL == "sqlite://":  # en memoria (tests): una sola conexión compartida
    _extra["poolclass"] = StaticPool
engine = create_engine(DATABASE_URL, **_extra)


@event.listens_for(engine, "connect")
def _pragmas(conexion, _registro):
    # WAL: lecturas concurrentes con la escritura del webhook. busy_timeout: una
    # escritura concurrente espera en vez de fallar con SQLITE_BUSY.
    cur = conexion.cursor()
    cur.execute("PRAGMA journal_mode = WAL")
    cur.execute("PRAGMA busy_timeout = 5000")
    cur.execute("PRAGMA foreign_keys = ON")
    cur.execute("PRAGMA synchronous = NORMAL")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_session():
    with SessionLocal() as s:
        yield s


def migrar() -> None:
    """Crea tablas nuevas y agrega columnas nuevas a las existentes.

    create_all no agrega columnas a una tabla que ya existe. Las migraciones
    son solo aditivas (ADD COLUMN con valor por defecto): no tocan datos.
    """
    from sqlalchemy import inspect, text

    Base.metadata.create_all(engine)
    columnas = {c["name"] for c in inspect(engine).get_columns("mensajes")}
    with engine.begin() as con:
        if "revisado" not in columnas:
            # Lo que ya estaba se da por revisado: si no, el historial importado
            # dispararía miles de alertas.
            con.execute(text("ALTER TABLE mensajes ADD COLUMN revisado BOOLEAN NOT NULL DEFAULT 1"))
            con.execute(text("CREATE INDEX IF NOT EXISTS ix_mensajes_revisado ON mensajes (revisado)"))
        # Papelera y correcciones a mano: nada eliminado ni editado al migrar.
        if "eliminado" not in columnas:
            con.execute(text("ALTER TABLE mensajes ADD COLUMN eliminado BOOLEAN NOT NULL DEFAULT 0"))
            con.execute(text("CREATE INDEX IF NOT EXISTS ix_mensajes_eliminado ON mensajes (eliminado)"))
        if "editado" not in columnas:
            con.execute(text("ALTER TABLE mensajes ADD COLUMN editado BOOLEAN NOT NULL DEFAULT 0"))

    columnas_ref = {c["name"] for c in inspect(engine).get_columns("destinos_referencia")}
    with engine.begin() as con:
        if "manual" not in columnas_ref:
            con.execute(text("ALTER TABLE destinos_referencia ADD COLUMN manual BOOLEAN NOT NULL DEFAULT 0"))
        if "criterio" not in columnas_ref:
            con.execute(text("ALTER TABLE destinos_referencia ADD COLUMN criterio TEXT"))

    _migrar_cotizaciones_a_fijar()


def _migrar_cotizaciones_a_fijar() -> None:
    """Negocios a fijar: precio y moneda pasan a admitir vacío, y se suman
    modalidad, prima, referencia y fijación.

    SQLite no deja quitar un NOT NULL con ALTER: se arma la tabla nueva, se
    copian las filas y se borra la vieja, todo en una transacción (si algo
    falla, queda como estaba).
    """
    from sqlalchemy import inspect, text

    from .models import Cotizacion

    cols = {c["name"]: c for c in inspect(engine).get_columns("cotizaciones")}
    if not cols["precio"]["nullable"] or "modalidad" not in cols:
        with engine.begin() as con:
            con.execute(text("ALTER TABLE cotizaciones RENAME TO cotizaciones_vieja"))
            indices = con.execute(text(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='cotizaciones_vieja'"
                " AND name NOT LIKE 'sqlite_autoindex%'")).scalars().all()
            for nombre in indices:
                con.execute(text(f'DROP INDEX "{nombre}"'))
            Cotizacion.__table__.create(con)
            comunes = ", ".join(c for c in cols if c in Cotizacion.__table__.c)
            con.execute(text(f"INSERT INTO cotizaciones ({comunes}) SELECT {comunes} FROM cotizaciones_vieja"))
            antes = con.execute(text("SELECT count(*) FROM cotizaciones_vieja")).scalar()
            despues = con.execute(text("SELECT count(*) FROM cotizaciones")).scalar()
            if antes != despues:
                raise RuntimeError(f"migración de cotizaciones: {antes} filas antes y {despues} después")
            con.execute(text("DROP TABLE cotizaciones_vieja"))
