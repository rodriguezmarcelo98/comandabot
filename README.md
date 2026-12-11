# ComandaBot

Backend multitenant que recibe pedidos por WhatsApp Cloud API, los interpreta con Gemini Flash y los registra como órdenes por local.

## Estructura

```
config/                 # proyecto Django (settings, urls)
comandas/
  models.py             # Local (tenant), Producto, Cliente, Mensaje, Orden, ItemOrden
  services.py           # GeminiOrderParser + orquestación del flujo del mensaje
  whatsapp.py           # firma del webhook, parseo del payload, envío de respuestas
  views.py              # webhook de WhatsApp + API REST para el frontend
  serializers.py, urls.py, admin.py, tests.py
  management/commands/crear_local_demo.py
```

### Flujo de un mensaje

1. Meta hace POST a `/webhooks/whatsapp/`. Se valida la firma `X-Hub-Signature-256`.
2. `metadata.phone_number_id` identifica al **Local**. Si no existe o está inactivo, se ignora.
3. Se registra el `Mensaje` (el `wamid` es único, así los reintentos de Meta no se procesan dos veces).
4. `GeminiOrderParser` arma el system prompt con los datos, reglas y menú **de ese local**, agrega el historial reciente del cliente y pide a Gemini un JSON con schema forzado.
5. Si la IA marca `pedido_confirmado`, el backend valida cada `producto_id` contra el catálogo del local (que exista, sea del local y esté disponible), toma los precios de la DB y crea la `Orden` con sus `ItemOrden`.
6. Se responde al cliente por WhatsApp: el texto de la IA o el comprobante generado por el servidor.

La conversación es en varios pasos: el bot junta productos, nombre y tipo de entrega, muestra un resumen y crea la orden recién cuando el cliente confirma.

## Puesta en marcha local

```bash
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                 # completar valores
python manage.py migrate
python manage.py createsuperuser
python manage.py crear_local_demo --phone-number-id <PHONE_NUMBER_ID>
python manage.py runserver 0.0.0.0:8010
python manage.py test comandas
```

### Probar sin WhatsApp

```bash
curl -X POST localhost:8010/api/locales/1/simular/ \
  -H "Authorization: Token <TOKEN>" -H "Content-Type: application/json" \
  -d '{"telefono":"5491100000000","texto":"Hola, quiero 2 pizzas napolitanas para retirar, soy Ana"}'
```

## Configurar Meta (WhatsApp Cloud API)

1. **Crear la app**: https://developers.facebook.com/apps → *Crear app* → tipo **Business** → agregar el producto **WhatsApp**. Meta crea un número de prueba.
2. **API Setup** (WhatsApp → API Setup / Configuración de la API):
   - Copiá el **Phone number ID** (no es el número de teléfono) → `python manage.py crear_local_demo --phone-number-id <ID>` o cargalo en el admin.
   - Copiá el **Temporary access token** (dura 24 h) → `WHATSAPP_ACCESS_TOKEN` en `.env`.
   - En "To", agregá tu celular como destinatario permitido (con el número de prueba solo podés escribirle a hasta 5 números verificados).
3. **App Secret**: App settings → Basic → App Secret → `WHATSAPP_APP_SECRET`.
4. **Exponer el servidor con HTTPS** (Meta no acepta localhost):
   ```bash
   # opción A, sin cuenta
   cloudflared tunnel --url http://localhost:8010
   # opción B
   ngrok http 8010
   ```
5. **Webhook** (WhatsApp → Configuration):
   - Callback URL: `https://<tu-tunel>/webhooks/whatsapp/`
   - Verify token: el valor de `WHATSAPP_VERIFY_TOKEN` del `.env`
   - *Verify and save*, después en **Webhook fields** suscribirse a **messages**.
6. Reiniciá el servidor si cambiaste el `.env` y mandale un WhatsApp al número de prueba.

### Token permanente (producción)

Business Settings → Users → **System users** → crear uno con rol Admin → asignarle la app y la WABA → *Generate token* con permisos `whatsapp_business_messaging` y `whatsapp_business_management`.

### Agregar un local nuevo (otro número)

En la WABA, agregá el número (WhatsApp Manager → Phone numbers). Después creá un `Local` en el admin con su `phone_number_id`, su menú y, si el número es de otra cuenta de Meta, su propio `whatsapp_access_token`. Todos los números usan el mismo webhook: el ruteo es por `phone_number_id`.

## API REST (frontend del local)

Autenticación: `POST /api/auth/token/` con `username`/`password` → header `Authorization: Token <token>`.
Cada usuario ve solo los locales a los que está asociado (`Local.usuarios`).

| Endpoint | Descripción |
|---|---|
| `GET /api/me/` | Usuario logueado y sus locales |
| `GET /api/ordenes/?local=1&estado=activos` | Pedidos pendientes, del más antiguo al más nuevo |
| `GET /api/ordenes/?local=1&estado=cerrados&desde=2026-11-01&hasta=2026-11-05` | Historial (`estado` también acepta `retirado`, `enviado`, `cancelado`) |
| `GET /api/ordenes/resumen/?…mismos filtros…` | Total vendido, cantidad, ticket promedio y conteo por estado (lo cancelado no suma) |
| `PATCH /api/ordenes/{id}/` `{"estado": "retirado"}` | Cerrar el caso (ver estados abajo) |
| `POST /api/ordenes/{id}/imprimir/` | Marca como impresa y devuelve el ticket de 32 columnas |
| `/api/productos/` | CRUD del menú |
| `GET/PATCH /api/locales/{id}/` | Datos, reglas, costo de envío y pedido mínimo del local |
| `POST /api/locales/{id}/simular/` | Probar el bot sin WhatsApp |

### Chats y atención humana

| Endpoint | Descripción |
|---|---|
| `GET /api/conversaciones/?local=1` | Chats (primero los que necesitan atención), con no leídos y ventana de 24 h |
| `GET /api/conversaciones/atencion/?local=1` | Solo los que necesitan a una persona (para el aviso del panel) |
| `GET /api/conversaciones/{id}/mensajes/` | Historial del chat (incluye audios/fotos vía `/api/mensajes/{id}/archivo/`) |
| `POST /api/conversaciones/{id}/responder/` `{"texto": "..."}` | Envía un WhatsApp como persona; pausa el bot para ese cliente |
| `POST /api/conversaciones/{id}/tomar/` | Pausa el bot sin escribir |
| `POST /api/conversaciones/{id}/resolver/` | Cierra el aviso y devuelve el chat al bot |

El bot deriva cuando el cliente **pide una persona o reclama** (se pausa) o pregunta algo que **no sabe** (avisa pero sigue atendiendo). También avisa si Gemini falla o si un comprobante no coincide. La pausa vence sola tras `BOT_PAUSA_HORAS` (2 h) sin respuesta humana. WhatsApp solo permite escribirle al cliente dentro de las 24 h desde su último mensaje.

### Estados de un pedido

Flujo mínimo para locales chicos: `pendiente` → **un clic** → `retirado` (si es retiro) / `enviado` (si es delivery) / `cancelado`.
Un pedido cerrado solo puede volver a `pendiente` (para deshacer un clic equivocado).

## Alta de un local nuevo (multi-local)

Cada local tiene sus propios usuarios, menú, chats y pedidos: un usuario solo ve los locales a los que pertenece.

```bash
python manage.py crear_local --nombre "Sushi Ñuñoa" --usuario sushinunoa --email dueño@correo.cl \
    --phone-number-id 123456789012345 --numero "+56912345678"
```

- Crea el local con **valores por defecto** (personalidad del bot, reglas, horario 12:00–23:00, todos los pagos) y un usuario **no staff** (entra al panel, no al admin de Django). Imprime la contraseña generada.
- Lo técnico lo cargas tú: Phone Number ID, número y, si el número es de otra cuenta de Meta, su token (admin de Django → Locales). Sin `--phone-number-id` queda como `pendiente-<slug>` hasta conectarlo.
- El dueño configura el resto en **Panel → ⚙️ Configuración**: datos y horario semanal, menú (productos, precios, categorías, agotados, orden), delivery (costo, mínimo, tiempos), medios de pago y datos de transferencia, y el bot (encendido/apagado, personalidad, reglas).
- El dueño **no** puede editar el núcleo técnico del prompt (formato, cálculo de totales, datos bancarios): solo personalidad y reglas, que se inyectan en secciones propias.

## Panel de pedidos (React)

Código en [frontend/](frontend/). Se compila dentro de Django y queda servido en **http://localhost:8010/panel/**. La raíz `/` es el sitio público (portada y páginas legales: `comandas/sitio.py` y `comandas/templates/sitio/`).

```bash
cd frontend
npm install
npm run build      # compila a comandas/static/panel/ (reiniciar runserver la primera vez)
npm run dev        # desarrollo con recarga en caliente: http://localhost:5173 (proxy de /api a :8010)
```

- **Pedidos activos:** tarjetas en dos columnas (Retiro / Delivery), polling cada 10 s, campana al llegar un pedido nuevo, borde que pasa de amarillo a naranja (15 min) y rojo (30 min) según la espera, botón grande para cerrar con opción de **Deshacer**, impresión del ticket.
- **Historial:** filtros por fecha (Hoy / Ayer / 7 días / Este mes o rango) y estado, total vendido, ticket promedio, cancelados, y botón para reabrir.
- **Sonido:** los navegadores no dejan reproducir audio hasta que el usuario toca la página; el panel muestra un aviso para ese primer toque. La campana está en `frontend/public/campana.wav` (reemplazable).
- Para una pantalla fija en cocina, dejar la pestaña **visible**: con la pestaña en segundo plano Chrome puede espaciar el polling a 1 vez por minuto.

## Producción (Railway)

En línea en https://panel.comandabot.cl. Un proyecto de Railway con tres piezas: el servicio `comandabot` (este repo,
se despliega con cada `git push origin main`), PostgreSQL y dos buckets privados de Cloudflare R2.

- **Arranque** (`start.sh`): migra, `collectstatic` (WhiteNoise sirve el panel compilado), deja corriendo en segundo plano
  el worker de la cola (`procesar_cola`, se relanza solo si cae) y el respaldo diario, y sirve con gunicorn.
- **Media** (fotos, audios, PDF, comprobantes): bucket R2 `R2_BUCKET_MEDIA`. Sin variables `R2_*` va al disco (`MEDIA_ROOT`).
- **Respaldos**: cada hora `respaldar_bd --si-toca` sube a `R2_BUCKET_RESPALDOS` un JSON comprimido (dumpdata) si hoy
  todavía no hay uno, y borra los de más de `RESPALDOS_DIAS` (30). Contiene datos de clientes: bucket privado.
  Restaurar en una base vacía: `python manage.py migrate` y `python manage.py loaddata respaldo.json`.
  Los tokens de WhatsApp de cada local van cifrados con `TOKENS_CLAVE`: **sin esa clave no se pueden leer** (respaldarla fuera de Railway).
- **Arranque y healthcheck**: `railway.json` (comando `./start.sh`, healthcheck `/salud/`, reinicio ante fallos) está en el repo y
  además repetido en la configuración del servicio de Railway. **No borrar `railway.json` ni `start.sh` sin verificar el arranque**:
  sin ellos Railway usa su comando por defecto y el panel queda sin estáticos, sin worker y sin respaldos.
  Un `redeploy` reutiliza la imagen y no toma cambios de comando; para forzar una construcción nueva, reconectar el repo en Railway
  o hacer push. Los 502/503 que igual lleguen los muestra Railway, no Django.
- **Seguridad**: tope de intentos de login por usuario (5 por minuto y 30 por hora; panel y `/admin/`), webhook que rechaza todo si falta
  `WHATSAPP_APP_SECRET` (salvo `DJANGO_DEBUG=true`), cierre de sesión que revoca el token en el servidor, HSTS de 7 días en el panel,
  y la simulación del bot (`SIMULACION_HABILITADA`) apagada fuera de desarrollo.
- **Errores**: `comandas/errores.py` y `templates/errores/` (400, 403, 404, 500 y fallo de CSRF con la marca; JSON en `/api/` y `/webhooks/`).
- **Dominios**: el panel vive en `panel.comandabot.cl` (`PANEL_EN_RAIZ=true` redirige `/` a `/panel/`);
  la portada y las páginas legales públicas son un sitio estático en `comandabot.cl` (ver abajo).
- **Variables**: ver `.env.example`. En producción `DJANGO_DEBUG=false` exige `TOKENS_CLAVE`.
- **Webhook de Meta**: `https://panel.comandabot.cl/webhooks/whatsapp/`.

### Publicar el sitio estático (comandabot.cl)

Tras cambiar portada, textos legales o su fecha de actualización (`comandas/sitio.py`):

```
python manage.py exportar_sitio
cd despliegue/sitio && git diff        # revisar
git add -A && git commit -m "..." && git push   # Render lo publica solo
```

`despliegue/sitio` es otro repositorio (`comandabot-sitio`) y no forma parte de este.
