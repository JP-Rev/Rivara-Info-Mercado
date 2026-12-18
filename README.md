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
WhatsApp ──► Evolution API (1015) ──webhook──► Info Mercado (1014) ──► SQLite /storage/infomercado
                                                     │
                                           parser por reglas (sin IA)
                                                     │
                                  mensajes (original) ──1:N──► cotizaciones
```

- `app/parser/` — parser por reglas, sin IA ni API keys. `diccionarios.py` tiene destinos,
  granos, meses y las palabras que identifican fundamentos. **Para agregar un destino
  nuevo** se edita ese archivo.
- `app/main.py` — webhook, API y la interfaz web (`app/static/index.html`, con la base
  visual `rivara-ui.css` copiada sin editar de Rivara-Infraestructura).
- **Fuentes**: cada chat (privado o grupo) que escribe aparece en la pestaña *Fuentes*.
  Solo se guardan mensajes de fuentes **activas** (así no se almacenan chats personales).
- **Reprocesar**: como el original se guarda siempre, cuando se mejora el parser se
  regeneran todas las cotizaciones (botón en *Fuentes*).
- **Negocios a fijar**: las líneas sin precio firme ("A fijar por Piz Ros ( Plus +15 USD )
  del 20/4/27 al 20/5/27") se guardan como cotización con `modalidad = a_fijar`, sin
  precio, con **prima** (USD o %), **referencia** (pizarra, mercado comprador, Matba/A3,
  proporcional) y **período de fijación**. Filtro *Tipo* en Cotizaciones y columnas
  propias en el CSV. Solo se crea la fila si la línea trae al menos uno de esos datos.

Probado con 4 chats reales (~50.000 mensajes): 41.800 mensajes con precios → ~150.000 cotizaciones.

### Stack

Se aparta del stack estándar de la intranet (React + Express + Prisma) en el backend:
es **Python (FastAPI + SQLAlchemy)** porque el núcleo es un parser de texto, y el resto
del contrato se respeta igual: un contenedor, puerto 80 interno, SQLite en
`/storage/infomercado` con WAL, healthcheck contra `127.0.0.1/api/health`, tema claro con
`rivara-ui.css`.

## Despliegue (contrato de Rivara-Infraestructura)

| | |
|---|---|
| Código | `/srv/infomercado` |
| Datos | `/storage/infomercado/infomercado.db` (+ `-wal`, `-shm`) |
| Puerto app | **1014** |
| Evolution API | **1015** (manager web para escanear el QR) — datos en `/storage/evolution` |
| Contenedores | `infomercado`, `evolution-api`, `evolution-db`, `evolution-redis` |

Evolution API v2 no soporta SQLite: trae su propio Postgres, que **solo usa Evolution**
para guardar la sesión de WhatsApp. La app no lo toca. El webhook viaja por la red Docker
`infomercado` (la crea el compose de la app, por eso la app se despliega primero).

### 1. Verificar puertos libres

```bash
docker ps --format 'table {{.Names}}\t{{.Ports}}' | grep -E ':(1014|1015)->' || echo "1014 y 1015 libres"
```

### 2. Desplegar la app

```bash
sudo /srv/deploy-app.sh infomercado https://github.com/JP-Rev/Rivara-Info-Mercado.git
```

La primera vez clona y frena porque falta el `.env` (es lo esperado). Crearlo con claves
generadas:

```bash
cd /srv/infomercado && sudo cp .env.example .env && sudo chmod 600 .env
```

```bash
sudo sed -i "s|^WEBHOOK_TOKEN=CAMBIAR|WEBHOOK_TOKEN=$(openssl rand -hex 24)|" .env
```

El contenedor corre con UID 1000: darle el directorio de datos.

```bash
sudo mkdir -p /storage/infomercado && sudo chown -R 1000:1000 /storage/infomercado
```

Volver a correr el deploy (ahora construye y levanta):

```bash
sudo /srv/deploy-app.sh infomercado
```

Verificar (tiene que decir `healthy` después de ~30 s, y responder `{"ok":true}`):

```bash
docker ps --filter name=infomercado --format '{{.Names}} {{.Status}}'
```

```bash
curl -s http://127.0.0.1:1014/api/health
```

No hay usuarios propios: se entra con el login del portal (ver *Seguridad*).
En el portal, registrar la app (puerto 1014) y asignársela a quien corresponda.

### 3. Desplegar Evolution API

```bash
cd /srv/infomercado/evolution && sudo cp .env.example .env && sudo chmod 600 .env
```

```bash
for v in EVOLUTION_API_KEY EVOLUTION_DB_PASSWORD; do sudo sed -i "s|^$v=CAMBIAR|$v=$(openssl rand -hex 24)|" .env; done
```

El `WEBHOOK_TOKEN` tiene que ser **el mismo** que el de la app:

```bash
T=$(sudo grep '^WEBHOOK_TOKEN=' /srv/infomercado/.env | cut -d= -f2) && sudo sed -i "s|^WEBHOOK_TOKEN=.*|WEBHOOK_TOKEN=$T|" .env && unset T
```

```bash
sudo mkdir -p /storage/evolution/{postgres,redis,instances}
```

```bash
docker compose up -d
```

Verificar que no quedó ningún `CAMBIAR` y que los tres contenedores están arriba:

```bash
sudo grep -c CAMBIAR .env /srv/infomercado/.env
```

```bash
docker compose ps
```

```bash
docker logs evolution-api 2>&1 | tail -20
```

Verificar que Evolution llega a la app por la red compartida (tiene que responder `{"ok":true}`):

```bash
docker exec evolution-api wget -qO- http://infomercado/api/health
```

### 4. Vincular el número de WhatsApp

Crear la instancia (lee la clave del `.env` sin mostrarla; el número va con formato
internacional `549` + área sin 0 + número sin 15):

```bash
K=$(sudo grep '^EVOLUTION_API_KEY=' /srv/infomercado/evolution/.env | cut -d= -f2) && curl -s -X POST http://127.0.0.1:1015/instance/create -H "apikey: $K" -H "Content-Type: application/json" -d '{"instanceName":"rivara","integration":"WHATSAPP-BAILEYS","qrcode":true,"number":"5492346568473"}'; unset K
```

Escanear el QR: abrir `http://192.168.0.200:1015/manager`, entrar con la
`EVOLUTION_API_KEY` (verla con `sudo grep EVOLUTION_API_KEY /srv/infomercado/evolution/.env`),
instancia `rivara` → conectar. En el celular: WhatsApp → Dispositivos vinculados →
Vincular dispositivo.

### 5. Activar los corredores

Entrar a `http://192.168.0.200:1014` con tu usuario.
Cuando un corredor escriba, su chat aparece en **Fuentes**: tildar *Activo* y poner el
nombre. Si no aparece nada:

```bash
docker logs infomercado 2>&1 | tail -30
```

### 6. Importar el historial y sumar el enlace al portal

- **Importar**: WhatsApp → chat → ⋮ → Más → Exportar chat → Sin archivos. Subir el `.txt`
  en la pestaña *Importar* (en *Excluir* poné tu propio nombre como figura en el chat).
- **Portal**: Admin del portal → nueva app → puerto `1014`.
- **Contrato**: agregar en `docs/contrato-despliegue-apps.md` §1 de Rivara-Infraestructura
  las filas 1014 (Info Mercado) y 1015 (Evolution API).

### Actualizar

```bash
sudo /srv/deploy-app.sh infomercado
```

Si cambió el parser, tocar **Reprocesar** en *Fuentes* para regenerar las cotizaciones.

## Mercado diario

Menú **Mercado diario**: replica la comparación diaria de la planilla de
seguimiento ("Mercado Diario TRIGO/SOJA/MAIZ"), armada con las cotizaciones.

- Por destino, el **mejor precio del día** en pesos (los de dólares se pasan con
  el dólar BNA divisa del día) contra el último día anterior con precios.
- Con los km del destino y el tarifario: **flete**, **neto en origen**,
  **comisión** (2 % por defecto), **neto productor**, valores en USD y cuánto se
  pierde contra la mejor opción. Agrupado en Mercado interno / Exportación.
- "Solo disponible" deja afuera las entregas a meses que no son el del día.
- Tocando un destino se ven los precios de cada corredor.

Los km, el tipo de cada destino y el tarifario **son datos del negocio y no
están en el repositorio**: un administrador sube la planilla (`.xlsx`) en
Configuración → *Mercado diario: destinos y fletes*. Se leen las hojas **Ref**
(Destino / Tipo / KM / Cereal) y **Tarifario** (km → $ por tonelada, una columna
por tarifa). La tarifa en uso se toma del BUSCARV de la hoja TRIGO; se puede
cambiar, igual que la comisión, el origen y el dólar (comprador, como la
planilla, o vendedor). Volver a subir la planilla reemplaza lo anterior.

Los nombres se cruzan con los alias del parser ("C CASARES" = "Carlos
Casares"; "ARECO 1"/"CHIVILCOY 2" caen en la plaza). Los destinos de las
cotizaciones que no están en la planilla aparecen como *Sin referencia*.

**Destinos con km cargados a mano** (Configuración, solo administradores): destino,
km, tipo (exportación o consumo interno) y un criterio opcional que explica de dónde
sale el km (por ejemplo, para «Lima/Ramallo» se toma la distancia más lejana).
- Sirven para destinos compuestos o que no están en la planilla.
- Valen para todos los granos y mandan sobre la planilla si trae el mismo destino.
- Subir la planilla no los borra.
- El nombre se cruza igual que el resto, así que hay que escribirlo como aparece en
  Mercado diario.
- En Mercado diario, el km de esos destinos aparece subrayado y muestra el criterio
  al pasar el mouse.

## Estadísticas

Menú *Estadísticas* (todos los usuarios): por grano, moneda y período (último mes a
todo el historial).

- **Evolución del precio**: mediana por día, semana o mes según el rango. La mediana
  hace que un precio mal tipeado no mueva la línea, y además se descartan los valores a
  más de 2x de la mediana. Por defecto es "Todos los destinos"; se pueden comparar
  hasta 3 series (la paleta está validada para 3 colores entre sí). La línea se corta
  donde no hubo precios. Tiene vista de tabla.
- **Último precio y variación** contra el período anterior, solo con períodos de 3
  precios o más.
- **Precios recibidos por mes** y **destinos con más precios** (tocar uno lo suma al
  gráfico).
- En pesos conviene mirar períodos cortos: la inflación hace que comparar años no
  diga nada. Cuando haya histórico del dólar se podrá ver todo convertido.
- Las cotizaciones "a fijar" no entran (no tienen precio).

## Dólar BNA y precios en las dos monedas

La app lee el **dólar BNA divisa (venta)** de la página pública del Banco Nación
(solapa *Divisas*, igual que Rivara-CotizacionBNA) y lo guarda por fecha publicada
en la tabla `dolar`. Desde las **14 h, cada 30 min, días hábiles**, consulta hasta
que el BNA publique la fecha del día; ahí para hasta el día hábil siguiente. Al
arrancar consulta una vez para tener un valor a la vista.

- Cada precio muestra el equivalente en la otra moneda (≈) con el dólar **de su
  fecha** (o el último publicado antes). El CSV suma `dolar_bna`, `precio_ars` y
  `precio_usd`.
- La banda superior muestra el valor, su fecha y la hora en que se leyó.
  *Configuración* muestra el estado y permite consultar el BNA en el momento.
- **Histórico:** solo se guarda desde que la app empezó a leerlo. Las cotizaciones
  anteriores quedan sin convertir hasta cargar el histórico en la tabla `dolar`
  (`fuente = 'manual'`). Pendiente: una forma de importarlo desde la app.

## Aviso por mail si se cae WhatsApp

La app consulta una vez por hora, las 24 h, el estado de la instancia
en Evolution API (`/instance/connectionState`). Si un control falla lo repite
cada 10 minutos, y al tercer fallo seguido (unos 20 minutos caído) manda
**«WhatsApp desconectado»** con los pasos para volver a vincular el teléfono;
cuando vuelve, **«WhatsApp reconectado»**. Además manda un **informe periódico**
(cada 15 días por defecto) con el estado, esté conectado o no: confirma que el
control y el correo siguen funcionando. Mientras está caído, todos los usuarios
ven un cartel rojo arriba.

**Sesión colgada:** a veces, después de un corte de WhatsApp, Evolution sigue
diciendo «conectado» pero no entra ningún mensaje. Si de lunes a viernes pasan
3 h sin mensajes (contando desde las 08:00, así no suma la noche ni el fin de
semana) llega **«WhatsApp conectado pero no entran mensajes»**, con el arreglo:
`sudo docker restart evolution-api` (no hace falta escanear el QR). Cuando
vuelven a entrar, llega **«Volvieron a entrar mensajes»**. Un feriado puede dar
un aviso falso. Ajustes: `MONITOR_SILENCIO_HORAS` (3; 0 lo apaga) y
`MONITOR_SILENCIO_DESDE` (8).

- Destinatarios e intervalo del informe: menú **Configuración** (solo admin),
  con botón «Enviar mail de prueba» y «Comprobar ahora».
- El correo sale por el relay `notificador` de Rivara-Infraestructura
  (`docs/notificaciones.md`): sin credenciales, la app solo se suma a la red
  Docker `correo`. `MAIL_FROM` tiene que ser la cuenta del relay.
- Si el mail no sale, se reintenta en el próximo control y el error queda a la
  vista en Configuración.
- Variables: `EVOLUTION_API_KEY` (la misma de `evolution/.env`),
  `EVOLUTION_INSTANCIA`, `EVOLUTION_URL_PUBLICA`, `SMTP_HOST`, `SMTP_PORT`,
  `MAIL_FROM`; ajustes finos: `MONITOR_INTERVALO_SEG` (3600),
  `MONITOR_HORA_DESDE` (0), `MONITOR_HORA_HASTA` (24) para acotarlo a una franja,
  `MONITOR_REINTENTO_SEG` (600), `MONITOR_FALLOS_PARA_AVISAR` (3).
  Los cortes de pocos minutos (WhatsApp corta y Evolution se reconecta solo)
  son normales y no avisan.

## Backups

`backup-apps.sh` toma solo `/storage/infomercado/infomercado.db` con `sqlite3 .backup`
(copia en caliente), igual que el resto de las apps: no hay que configurar nada.

`/storage/evolution` contiene el Postgres de Evolution; el backup nocturno lo copia como
archivos, lo que no da una copia consistente de un Postgres vivo. No es grave: lo único que
guarda es la sesión de WhatsApp, y si se pierde se vuelve a escanear el QR. Se puede sumar
`evolution` a `APPS_EXCLUIDAS` en `.backups-config`.

> ⚠️ Nunca `cp` del `.db` vivo. Backup a mano:
> `sudo sqlite3 /storage/infomercado/infomercado.db ".backup '/storage/infomercado/backup-$(date +%F).db'"`

## Seguridad

- **Sin login propio: se usa la sesión del portal** (cookie `rivara_he`, JWT
  HS256 validado con el mismo `JWT_SECRET` del portal). Sin sesión, `/` manda al portal.
- Quién entra lo decide el portal: con `PORTAL_INTERNO_URL` (por defecto
  `http://host.docker.internal:1003`) la app le consulta `/api/auth/me` y solo
  deja pasar a usuarios activos con Info Mercado asignada (se reconoce por el
  puerto 1014, o por `PORTAL_APP_ID`). La respuesta se guarda 60 s
  (`PORTAL_CACHE_SEG`): quitar el acceso tarda hasta un minuto. Si el portal no
  responde, la app contesta 503 en vez de dejar pasar.
- Consultar es para cualquier usuario con la app asignada en el portal.
- Gestionar va por área: Fuentes (incluye importar chat y reprocesar), Correcciones de
  cotizaciones y mensajes, Tarifario, Compradores y Configuración.
  - Los administradores del portal pueden todo.
  - A los demás se les dan áreas en la pantalla **Permisos** de la app, que solo ven
    los administradores del portal. No hace falta hacerlos admin del portal.
  - En la lista aparece quien ya entró a la app al menos una vez.
  - Los permisos se guardan en la tabla `permisos_usuarios`.
- «Cerrar sesión» borra la cookie del portal: cierra el portal y todas las apps (la
  app lo avisa antes).
- Las tablas `usuarios` y `sesiones` del login viejo quedan en la base sin uso.
- Sin HTTPS la sesión viaja en texto plano: usar la app solo dentro de la red (§11 del contrato).
- El webhook exige `?token=WEBHOOK_TOKEN`.
- El puerto 1015 (Evolution) es administrativo: no exponerlo fuera de la red local.
- Los `.env` (`/srv/infomercado/.env` y `/srv/infomercado/evolution/.env`) llevan
  `chmod 600` y nunca se suben al repo.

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

Sin `DATABASE_URL` usa SQLite en `./datos/infomercado.db`.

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


## Compradores de granos

Menú **Compradores de granos** (todos los usuarios lo ven; cargar y editar, solo administradores):
agenda de compradores y corredores con ubicación, contactos, granos y observaciones.

- **Filtros** (al entrar se ven todos; no se recuerdan entre visitas):
  - Búsqueda libre en empresa, contacto, ubicación y observaciones, sin acentos ni mayúsculas, por comienzo
    de palabra y desde 3 letras en cualquier parte («mol cañ» → Molino Cañuelas).
  - Selectores de Grano y de Tipo (compradores o corredores: los que tienen «corredor» como ubicación).
  - Ubicación con autocompletar y varias a la vez. «Alberti / Giles / Navarro» cuenta para las tres.
- Los teléfonos se muestran como enlace para llamar y con botón de WhatsApp. Un número de 10 dígitos
  sin el 54 se toma como de Argentina.
- **Carga:** solo a mano, desde la misma pantalla (los administradores): «Agregar» arriba, y el lápiz
  de cada fila para editar o borrar. La planilla original se importó una vez; ya no hay importación.
- Se ve como lista (tabla); en el celular cada fila pasa a tarjeta.
- Los datos viven en la base (tabla `compradores`), no en el repo.

## Tarifario

Pantalla **Tarifario** (todos los usuarios la ven; los cambios, solo administradores):

- **Cotizador de flete:** km (y toneladas, opcional) → flete por tonelada y total, en pesos y en
  dólares (BNA divisa del tipo configurado para Mercado diario).
- **Descuento (%)** sobre la tarifa en uso: lo aplican el cotizador, el flete de Mercado diario y el
  neto de Estadísticas. Cargar la tarifa **sin** descuento y poner el % acá (no usar las columnas
  "- 5%" de la planilla, o se descuenta dos veces).
- **Cargar tarifa (PDF):** el PDF de la tarifa de referencia (enero y abril). Se lee la tabla
  km → pesos (1 a 1.500 km), la fecha ("31 ENERO 2026" → «Catac Enero 26») y el valor de estadía.
  Volver a subir la planilla de seguimiento no borra ni cambia las tarifas cargadas desde PDF.
- **Recordatorio por mail:** destinatarios y fechas (por defecto 10/01 y 10/04). Sale a las 9 por el
  relay de correo, una vez por fecha; si la app estuvo apagada ese día, sale dentro de la semana.
