# Rivara Info Mercado

Captura los mensajes de precios que mandan los corredores de cereales por WhatsApp
(vía **Evolution API**), los guarda **tal cual llegaron** y extrae una tabla ordenada con:

| Campo | Ejemplo |
|---|---|
| Grano | Trigo |
| Destino | Bahía Blanca |
| Precio / moneda | 215 USD · $ 550.000 |
| Plazo de pago | 7 días · Pago 09/12 · Contado |
| Entrega | Disponible · Dic/Ene · Hasta 10/12 |
| + cosecha, calidad/tipo (Cámara, Art. 12, G24, EUDR…), observaciones | |

Cada fila conserva la **línea** de la que salió y el **mensaje original completo**
(se ve haciendo clic en la fila y sale en el CSV).

La información de **fundamentos de mercado** (CBOT/Chicago, MATBA, dólar, USDA, clima,
análisis) **no genera filas**: esas líneas se descartan. Los mensajes sin precios quedan
guardados como `informativo` y solo se ven en la pestaña "Mensajes sin precios" para control.

## Cómo funciona

```
WhatsApp ──► Evolution API ──(webhook MESSAGES_UPSERT)──► app (FastAPI) ──► PostgreSQL
                                                             │
                                                  parser por reglas (sin IA)
                                                             │
                                          mensajes (original) ──1:N──► cotizaciones
```

- `app/parser/` — parser por reglas. `diccionarios.py` tiene destinos, granos, meses y las
  palabras que identifican fundamentos. **Para agregar un destino nuevo** se edita ese archivo.
- `app/main.py` — webhook, API y la interfaz web (`app/static/index.html`).
- **Fuentes**: cada chat (privado o grupo) que escribe aparece en la pestaña *Fuentes*.
  Solo se guardan mensajes de fuentes **activas** (así no se almacenan chats personales).
- **Reprocesar**: como el original se guarda siempre, cuando se mejora el parser se pueden
  regenerar todas las cotizaciones (botón en *Fuentes* o `python -m app.importar_chat --reprocesar`).

Probado con 4 chats reales (~50.000 mensajes): 41.800 mensajes con precios → ~150.000 cotizaciones.

## Despliegue en el servidor Ubuntu (Docker Compose)

### 1. Clonar y configurar

```bash
git clone https://github.com/JP-Rev/Rivara-Info-Mercado.git
```

```bash
cd Rivara-Info-Mercado && cp .env.example .env
```

Generá una clave por cada valor `CAMBIAR` del `.env` (una distinta para cada uno):

```bash
openssl rand -hex 24
```

```bash
nano .env
```

> ⚠️ `.env` tiene contraseñas: ya está en `.gitignore`, no lo subas al repo.

### 2a. Si **ya tenés** Evolution API corriendo

Levantá solo la app y su base:

```bash
docker compose up -d --build
```

Configurá el webhook de tu instancia apuntando a la app (reemplazá los valores en mayúsculas;
`URL_EVOLUTION` es donde responde tu Evolution, `INSTANCIA` el nombre de la instancia):

```bash
curl -X POST "URL_EVOLUTION/webhook/set/INSTANCIA" \
  -H "apikey: TU_API_KEY_EVOLUTION" -H "Content-Type: application/json" \
  -d '{"webhook":{"enabled":true,"url":"http://IP_SERVIDOR:8000/webhook/evolution?token=TU_WEBHOOK_TOKEN","byEvents":false,"base64":false,"events":["MESSAGES_UPSERT"]}}'
```

Si Evolution corre en el mismo servidor pero en otro compose, usá la IP del host
(o conectá ambos compose a una red Docker común y usá `http://app:8000/...`).

### 2b. Si **no tenés** Evolution API: levantar todo junto

```bash
docker compose --profile evolution up -d --build
```

Esto levanta Postgres, Redis, Evolution API (puerto 8080) y la app (puerto 8000), con el
webhook global ya configurado por la red interna de Docker.

Crear la instancia de WhatsApp y obtener el QR:

```bash
curl -X POST "http://localhost:8080/instance/create" \
  -H "apikey: TU_EVOLUTION_API_KEY" -H "Content-Type: application/json" \
  -d '{"instanceName":"rivara","integration":"WHATSAPP-BAILEYS","qrcode":true}'
```

Escaneá el QR desde el manager web: `http://IP_SERVIDOR:8080/manager` (login con la
`EVOLUTION_API_KEY`) → instancia `rivara` → conectar. En el teléfono: WhatsApp →
Dispositivos vinculados → Vincular dispositivo.

> Recomendación: usar un **número dedicado** a recibir info de mercado (un chip aparte),
> no tu WhatsApp personal.

### 3. Verificar

```bash
docker compose ps
```

```bash
curl -s http://localhost:8000/health
```

Debe responder `{"ok":true}`. Después pedile a un corredor que mande algo (o mandate un
mensaje desde otro número), entrá a `http://IP_SERVIDOR:8000` (usuario/clave del `.env`),
pestaña **Fuentes**, activá el chat y poné el nombre del corredor. Los mensajes siguientes
ya aparecen en **Cotizaciones**.

Si no llega nada, revisá los logs:

```bash
docker compose logs --tail=100 app
```

### 4. Importar el historial

Desde WhatsApp: abrir el chat → ⋮ → Más → **Exportar chat** → **Sin archivos**.
Subí el `.txt` en la pestaña **Importar** indicando el nombre del corredor y, en *Excluir*,
tu propio nombre tal como aparece en el chat (para no importar tus respuestas).
Importar dos veces el mismo archivo no duplica mensajes.

Por consola (el archivo tiene que estar dentro del contenedor):

```bash
docker compose cp chat.txt app:/tmp/chat.txt
```

```bash
docker compose exec app python -m app.importar_chat /tmp/chat.txt --corredor "Ricardo Ellif" --excluir "Tu Nombre"
```

## Backups

La base vive en el volumen `pgdata`. Backup:

```bash
docker compose exec -T db pg_dump -U mercado mercado | gzip > backup_mercado_$(date +%F).sql.gz
```

Verificar que no quedó vacío:

```bash
ls -lh backup_mercado_*.sql.gz
```

Restaurar (sobre una base vacía):

```bash
gunzip -c backup_mercado_FECHA.sql.gz | docker compose exec -T db psql -U mercado mercado
```

> ⚠️ `docker compose down -v` **borra los volúmenes** (base de datos y sesión de WhatsApp).
> Para detener sin perder datos usá `docker compose down` (sin `-v`).

## Seguridad

- La interfaz y la API piden usuario/clave (HTTP Basic) si `APP_PASSWORD` está definido.
  Para exponerla fuera de la red local, ponela detrás de un reverse proxy con HTTPS
  (Caddy, Nginx Proxy Manager, Traefik) — Basic auth sin HTTPS viaja en texto plano.
- El webhook exige `?token=WEBHOOK_TOKEN`.
- Evolution API (8080) no debería quedar abierto a internet: limitalo con el firewall
  (`ufw`) o publicá el puerto solo en `127.0.0.1`.

## Desarrollo local

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
```

```bash
pytest -q
```

```bash
WEBHOOK_TOKEN=dev uvicorn app.main:app --reload
```

Sin `DATABASE_URL` usa SQLite en `./datos/mercado.db`.

### Mejorar el parser

1. Encontrá en *Mensajes sin precios* (o en la tabla) un caso mal interpretado.
2. Agregá el caso a `tests/test_parser.py` con el resultado esperado.
3. Ajustá `app/parser/diccionarios.py` (destinos/palabras) o `app/parser/parser.py`.
4. Subí `VERSION_PARSER` en `parser.py`, desplegá y tocá **Reprocesar**.

### Limitaciones conocidas

- El parser es por reglas: cubre los formatos de JV Agra, Diaz Riganti y Ricardo Ellif.
  Un corredor con un formato muy distinto puede necesitar ajustes.
- Si un mensaje no indica el destino (p. ej. "Ideas de precio" genéricas), queda vacío.
- Las ofertas que el corredor tacha (`~texto~`) se consideran retiradas y se ignoran.
