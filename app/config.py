"""Configuración por variables de entorno (ver .env.example)."""

import os


def _bool(nombre: str, defecto: bool = False) -> bool:
    return os.getenv(nombre, str(defecto)).strip().lower() in ("1", "true", "si", "sí", "yes")


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./datos/infomercado.db")

# Token que Evolution API debe mandar en la URL del webhook (?token=...). Obligatorio.
WEBHOOK_TOKEN = os.getenv("WEBHOOK_TOKEN", "")

# Usuario/clave para la interfaz web y la API (HTTP Basic). Si APP_PASSWORD está vacío
# no se pide autenticación (solo recomendable en desarrollo local).
APP_USER = os.getenv("APP_USER", "admin")
APP_PASSWORD = os.getenv("APP_PASSWORD", "")

# Si es true, toda fuente (chat) nueva que escriba queda activa automáticamente.
# Por defecto false: los mensajes de chats no activados se descartan sin guardarse.
AUTO_ACTIVAR_FUENTES = _bool("AUTO_ACTIVAR_FUENTES", False)

# Zona horaria para convertir el timestamp de WhatsApp a hora local.
TZ = os.getenv("TZ_MENSAJES", "America/Argentina/Buenos_Aires")
