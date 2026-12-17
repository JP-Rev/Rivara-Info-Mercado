"""Configuración por variables de entorno (ver .env.example)."""

import os


def _bool(nombre: str, defecto: bool = False) -> bool:
    return os.getenv(nombre, str(defecto)).strip().lower() in ("1", "true", "si", "sí", "yes")


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./datos/infomercado.db")

# Token que Evolution API debe mandar en la URL del webhook (?token=...). Obligatorio.
WEBHOOK_TOKEN = os.getenv("WEBHOOK_TOKEN", "")

# Sesión del portal (cookie rivara_he, JWT HS256). JWT_SECRET tiene que ser el
# MISMO valor que en el .env del portal. Sin él nadie puede entrar a la interfaz.
JWT_SECRET = os.getenv("JWT_SECRET", "").strip()
# Adonde se manda al navegador sin sesión y el "Volver al portal". Vacío = el
# mismo host por el que entró, en PORTAL_PUERTO.
PORTAL_URL = os.getenv("PORTAL_URL", "").strip()
PORTAL_PUERTO = int(os.getenv("PORTAL_PUERTO", "1003"))
# Desde el contenedor, para preguntarle al portal si el usuario tiene asignada
# esta app (y si es admin). Vacío = alcanza con un token válido del portal.
PORTAL_INTERNO_URL = os.getenv("PORTAL_INTERNO_URL", "").strip().rstrip("/")
# Cómo se reconoce esta app en la lista de apps del portal: por id, o si no por puerto.
PORTAL_APP_ID = os.getenv("PORTAL_APP_ID", "").strip()
PORTAL_APP_PUERTO = int(os.getenv("PORTAL_APP_PUERTO", "1014"))
PORTAL_CACHE_SEG = max(0, int(os.getenv("PORTAL_CACHE_SEG", "60")))

# Si es true, toda fuente (chat) nueva que escriba queda activa automáticamente.
# Por defecto false: los mensajes de chats no activados se descartan sin guardarse.
AUTO_ACTIVAR_FUENTES = _bool("AUTO_ACTIVAR_FUENTES", False)

# Zona horaria para convertir el timestamp de WhatsApp a hora local.
TZ = os.getenv("TZ_MENSAJES", "America/Argentina/Buenos_Aires")

# --- Control de la conexión con WhatsApp (Evolution API) -------------------
# La app consulta cada tanto el estado de la instancia y avisa por mail si se
# cae la sesión. Sin EVOLUTION_API_KEY el control queda apagado.
EVOLUTION_URL = os.getenv("EVOLUTION_URL", "http://evolution-api:8080").rstrip("/")
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY", "")
EVOLUTION_INSTANCIA = os.getenv("EVOLUTION_INSTANCIA", "rivara")
# Dirección del manager de Evolution que se pone en el mail (la que se abre
# desde la red de la oficina, no la interna de Docker).
EVOLUTION_URL_PUBLICA = os.getenv("EVOLUTION_URL_PUBLICA", "").rstrip("/")
# Un control por hora, las 24 h. Se puede acotar a una franja (hora de Argentina).
MONITOR_INTERVALO_SEG = max(60, int(os.getenv("MONITOR_INTERVALO_SEG", "3600")))
MONITOR_HORA_DESDE = int(os.getenv("MONITOR_HORA_DESDE", "0"))    # 00:00
MONITOR_HORA_HASTA = int(os.getenv("MONITOR_HORA_HASTA", "24"))  # 24:00 = todo el día
# Si un control falla, se repite cada 10 minutos y se avisa al tercer fallo
# seguido (~20 min caído): WhatsApp corta y Evolution se reconecta solo varias
# veces por día; esos cortes cortos no mandan mail y uno real no espera una hora.
MONITOR_REINTENTO_SEG = max(30, int(os.getenv("MONITOR_REINTENTO_SEG", "600")))
MONITOR_FALLOS_PARA_AVISAR = max(1, int(os.getenv("MONITOR_FALLOS_PARA_AVISAR", "3")))
# Sesión "colgada": Evolution dice conectado pero no entra ningún mensaje.
# De lunes a viernes, si pasan MONITOR_SILENCIO_HORAS sin mensajes (contando
# desde MONITOR_SILENCIO_DESDE, para no sumar la noche ni el fin de semana),
# se avisa por mail. 0 lo apaga.
MONITOR_SILENCIO_HORAS = float(os.getenv("MONITOR_SILENCIO_HORAS", "3"))
MONITOR_SILENCIO_DESDE = int(os.getenv("MONITOR_SILENCIO_DESDE", "8"))  # 08:00

# --- Dólar BNA divisa (venta), para convertir USD <-> pesos ------------------
# Se consulta desde DOLAR_HORA_DESDE cada DOLAR_INTERVALO_MIN hasta que el BNA
# publique la fecha del día. DOLAR_ACTIVO=false lo apaga (por ejemplo en tests).
DOLAR_ACTIVO = _bool("DOLAR_ACTIVO", True)
DOLAR_URL = os.getenv("DOLAR_URL", "https://www.bna.com.ar/Personas")
DOLAR_HORA_DESDE = int(os.getenv("DOLAR_HORA_DESDE", "14"))
DOLAR_INTERVALO_MIN = max(5, int(os.getenv("DOLAR_INTERVALO_MIN", "30")))

# --- Correo: sale por el relay "notificador" de Rivara-Infraestructura ------
# Sin usuario ni clave: el relay tiene la única copia de la credencial.
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "25"))
MAIL_FROM = os.getenv("MAIL_FROM", "")
