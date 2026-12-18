from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class Fuente(Base):
    """Un chat de WhatsApp (privado o grupo) del que se reciben mensajes."""

    __tablename__ = "fuentes"

    id: Mapped[int] = mapped_column(primary_key=True)
    jid: Mapped[str] = mapped_column(String(120), unique=True)
    nombre: Mapped[str | None] = mapped_column(String(200))  # pushName / nombre del grupo
    corredor: Mapped[str | None] = mapped_column(String(200))  # cómo se muestra en la tabla
    activo: Mapped[bool] = mapped_column(Boolean, default=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Mensaje(Base):
    """Mensaje original, tal cual llegó. El texto nunca se modifica: es la fuente de verdad."""

    __tablename__ = "mensajes"

    id: Mapped[int] = mapped_column(primary_key=True)
    huella: Mapped[str] = mapped_column(String(64), unique=True)  # evita duplicados
    origen: Mapped[str] = mapped_column(String(20))  # evolution | importacion
    wa_id: Mapped[str | None] = mapped_column(String(120))
    chat_jid: Mapped[str | None] = mapped_column(String(120))
    remitente: Mapped[str | None] = mapped_column(String(200))
    corredor: Mapped[str | None] = mapped_column(String(200), index=True)
    fecha: Mapped[datetime] = mapped_column(DateTime, index=True)
    texto: Mapped[str] = mapped_column(Text)
    tipo: Mapped[str] = mapped_column(String(20), default="informativo", index=True)  # cotizacion | informativo
    version_parser: Mapped[int] = mapped_column(Integer, default=0)
    # False = mensaje sin precios que llegó por WhatsApp y nadie revisó todavía:
    # dispara la alerta en la interfaz. Lo importado nace revisado.
    revisado: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1", index=True)
    # Eliminado por un usuario: no se muestra ni genera cotizaciones, pero se
    # conserva (con su huella) para poder restaurarlo y para que reimportar el
    # chat o un reenvío del webhook no lo vuelva a meter.
    eliminado: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0", index=True)
    # Sus cotizaciones se corrigieron a mano: reprocesar no las toca.
    editado: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    cotizaciones: Mapped[list["Cotizacion"]] = relationship(
        back_populates="mensaje", cascade="all, delete-orphan", passive_deletes=True
    )


class Cotizacion(Base):
    """Una fila de precio extraída de un mensaje."""

    __tablename__ = "cotizaciones"

    id: Mapped[int] = mapped_column(primary_key=True)
    mensaje_id: Mapped[int] = mapped_column(ForeignKey("mensajes.id", ondelete="CASCADE"), index=True)
    fecha: Mapped[datetime] = mapped_column(DateTime)
    corredor: Mapped[str | None] = mapped_column(String(200))
    grano: Mapped[str | None] = mapped_column(String(40))
    destino: Mapped[str | None] = mapped_column(String(200))
    # Vacíos en los negocios a fijar: el precio sale después de la referencia.
    precio: Mapped[float | None] = mapped_column(Numeric(14, 2))
    precio_hasta: Mapped[float | None] = mapped_column(Numeric(14, 2))
    moneda: Mapped[str | None] = mapped_column(String(3))
    plazo_pago: Mapped[str | None] = mapped_column(String(100))
    entrega: Mapped[str | None] = mapped_column(String(200))
    cosecha: Mapped[str | None] = mapped_column(String(10))
    calidad: Mapped[str | None] = mapped_column(String(100))
    observaciones: Mapped[str | None] = mapped_column(Text)
    linea_original: Mapped[str] = mapped_column(Text)
    modalidad: Mapped[str] = mapped_column(String(10), default="precio", server_default="precio", index=True)
    prima: Mapped[float | None] = mapped_column(Numeric(10, 2))      # a fijar: +15 / -2,5
    prima_unidad: Mapped[str | None] = mapped_column(String(4))      # USD | %
    referencia: Mapped[str | None] = mapped_column(String(100))      # Pizarra Rosario, Mercado comprador…
    fijacion: Mapped[str | None] = mapped_column(String(100))        # Del 20/4/27 al 20/5/27, Hasta Dic 26

    mensaje: Mapped[Mensaje] = relationship(back_populates="cotizaciones")

    __table_args__ = (
        Index("ix_cot_grano_fecha", "grano", "fecha"),
        Index("ix_cot_destino", "destino"),
        Index("ix_cot_fecha", "fecha"),
    )


class Usuario(Base):
    """Cuenta propia de Info Mercado (no usa la sesión del portal)."""

    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(primary_key=True)
    usuario: Mapped[str] = mapped_column(String(120), unique=True)  # en minúsculas; puede ser un correo
    nombre: Mapped[str | None] = mapped_column(String(200))
    clave_hash: Mapped[str] = mapped_column(String(300))
    es_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    ultimo_ingreso: Mapped[datetime | None] = mapped_column(DateTime)


class Sesion(Base):
    """Sesión iniciada. En la cookie viaja un token al azar; acá solo se guarda su SHA-256."""

    __tablename__ = "sesiones"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("usuarios.id", ondelete="CASCADE"), index=True)
    expira: Mapped[datetime] = mapped_column(DateTime, index=True)
    creada_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    usuario: Mapped[Usuario] = relationship()


class Ajuste(Base):
    """Configuración que se cambia desde la interfaz (clave → valor en texto).

    También guarda el último estado conocido de la conexión con WhatsApp, para
    que reiniciar el contenedor no repita ni pierda un aviso.
    """

    __tablename__ = "ajustes"

    clave: Mapped[str] = mapped_column(String(60), primary_key=True)
    valor: Mapped[str | None] = mapped_column(Text)


class Dolar(Base):
    """Dólar BNA divisa por fecha publicada. Con él se convierte cada cotización."""

    __tablename__ = "dolar"

    fecha: Mapped[date] = mapped_column(Date, primary_key=True)
    compra: Mapped[float | None] = mapped_column(Numeric(12, 4))
    venta: Mapped[float] = mapped_column(Numeric(12, 4))
    fuente: Mapped[str] = mapped_column(String(20), default="bna", server_default="bna")  # bna | manual
    leido_en: Mapped[datetime | None] = mapped_column(DateTime)


class DestinoReferencia(Base):
    """Destino de la planilla de mercado diario: tipo y km desde el origen, por grano.

    Se carga subiendo el xlsx desde Configuración (hoja "Ref"): son datos del
    negocio y no van al repositorio.
    """

    __tablename__ = "destinos_referencia"

    id: Mapped[int] = mapped_column(primary_key=True)
    grano: Mapped[str | None] = mapped_column(String(40), index=True)  # None = vale para todos
    nombre: Mapped[str] = mapped_column(String(120))          # tal como está en la planilla
    clave: Mapped[str] = mapped_column(String(120), index=True)  # para cruzar con las cotizaciones
    tipo: Mapped[str] = mapped_column(String(20))              # interno | exportacion
    km: Mapped[int | None] = mapped_column(Integer)
    comprador: Mapped[str | None] = mapped_column(String(120))
    # Cargado a mano en Configuración (no viene de la planilla): subir la planilla
    # no lo borra, y si la planilla trae el mismo destino, manda este.
    manual: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    criterio: Mapped[str | None] = mapped_column(Text)  # de dónde sale el km


class Tarifa(Base):
    """Tarifario de flete: pesos por tonelada según los km (hoja "Tarifario")."""

    __tablename__ = "tarifas"

    nombre: Mapped[str] = mapped_column(String(80), primary_key=True)  # "Catac Enero 26 - 5%"
    km: Mapped[int] = mapped_column(Integer, primary_key=True)
    pesos: Mapped[float] = mapped_column(Numeric(14, 2))


class Comprador(Base):
    """Agenda de compradores de granos (y corredores) con sus contactos.

    Los datos se cargan desde la app (planilla o a mano): no van en el repo.
    """

    __tablename__ = "compradores"

    id: Mapped[int] = mapped_column(primary_key=True)
    empresa: Mapped[str] = mapped_column(String(200))
    ubicacion: Mapped[str | None] = mapped_column(String(200))
    contacto1: Mapped[str | None] = mapped_column(Text)
    contacto2: Mapped[str | None] = mapped_column(Text)
    granos: Mapped[str] = mapped_column(String(200), default="")  # "Soja,Trigo,Maíz"
    observaciones: Mapped[str | None] = mapped_column(Text)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class PermisoUsuario(Base):
    """Usuarios del portal que entraron a Info Mercado y qué áreas pueden gestionar.

    Los asigna un administrador del portal desde la app (pantalla Permisos): así se
    le da, por ejemplo, "Fuentes" a alguien sin hacerlo administrador del portal.
    """

    __tablename__ = "permisos_usuarios"

    usuario_id: Mapped[str] = mapped_column(String(80), primary_key=True)  # id del portal (UUID)
    email: Mapped[str | None] = mapped_column(String(200))
    nombre: Mapped[str | None] = mapped_column(String(200))
    permisos: Mapped[str] = mapped_column(String(300), default="")  # "fuentes,tarifario"
    ultimo_acceso: Mapped[datetime | None] = mapped_column(DateTime)
