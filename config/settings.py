"""
Settings de ComandaBot.

Toda la configuración sensible se lee de variables de entorno (archivo .env en
desarrollo). Ver .env.example para la lista completa.
"""

import os
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


# --- Núcleo -----------------------------------------------------------------
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-insecure-change-me")
DEBUG = env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,.ngrok-free.app,.trycloudflare.com")
# El healthcheck de Railway llama con este Host (ver railway.json y comandas/errores.py: salud)
if "healthcheck.railway.app" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append("healthcheck.railway.app")
CSRF_TRUSTED_ORIGINS = env_list(
    "DJANGO_CSRF_TRUSTED_ORIGINS", "https://*.ngrok-free.app,https://*.trycloudflare.com"
)
CSRF_FAILURE_VIEW = "comandas.errores.csrf_fallido"
# Detrás de ngrok / cloudflared / un proxy con TLS
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# El popup de Meta (Conectar WhatsApp) le avisa a esta página con postMessage y por window.opener: con el valor por
# defecto de Django ("same-origin") se corta ese vínculo y la conexión nunca termina. Sigue aislando de otras páginas.
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin-allow-popups"
if not DEBUG:
    # Producción (Railway): cookies solo por HTTPS. No se fuerza redirección aquí: la hace el borde de Railway.
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # HSTS solo para este host (sin includeSubdomains ni preload): el navegador no volverá a usar HTTP para el panel.
    # El borde de Railway ya redirige HTTP a HTTPS, así que no se activa SECURE_SSL_REDIRECT (rompería el healthcheck).
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "604800"))  # 7 días; subir cuando todo esté estable

# Probar el bot sin WhatsApp (endpoint /api/locales/<id>/simular/ y pestaña "Probar bot" del panel).
# Solo en desarrollo: en producción (DJANGO_DEBUG=false) queda apagado salvo que se active a propósito.
SIMULACION_HABILITADA = env_bool("SIMULACION_HABILITADA", DEBUG)

# Portada pública (sitio estático). Con PANEL_EN_RAIZ, los enlaces "inicio" de las páginas legales que sirve este
# dominio van allá, porque aquí "/" lleva al panel.
PORTADA_URL = os.getenv("PORTADA_URL", "https://comandabot.cl").strip().rstrip("/")
# True en el dominio del panel: "/" redirige a "/panel/" (ver config/urls.py)
PANEL_EN_RAIZ = env_bool("PANEL_EN_RAIZ", False)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "comandas",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # sirve /static/ (panel React, admin) en producción
    "django.contrib.sessions.middleware.SessionMiddleware",
    "comandas.limites.LimiteLoginMiddleware",  # tope de intentos de login por usuario (contra fuerza bruta)
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "comandas.sitio.datos_empresa",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# --- Base de datos ----------------------------------------------------------
# SQLite por defecto; para PostgreSQL:
#   DATABASE_URL=postgres://usuario:clave@localhost:5432/comandabot
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es-cl"
TIME_ZONE = os.getenv("TIME_ZONE", "America/Santiago")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
# --- Cloudflare R2 (compatible con S3) ----------------------------------------------------
# Media de los clientes (fotos, audios, PDF, comprobantes) y respaldos de la base. Sin estas variables
# la media va al disco (MEDIA_ROOT) y los respaldos quedan desactivados (desarrollo).
R2_ENDPOINT_URL = os.getenv("R2_ENDPOINT_URL", "").strip()  # https://<ACCOUNT_ID>.r2.cloudflarestorage.com
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID", "").strip()
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
R2_BUCKET_MEDIA = os.getenv("R2_BUCKET_MEDIA", "").strip()
R2_BUCKET_RESPALDOS = os.getenv("R2_BUCKET_RESPALDOS", "").strip()
RESPALDOS_DIAS = int(os.getenv("RESPALDOS_DIAS", "30"))  # cuántos días se conservan los respaldos
R2_CONFIGURADO = bool(R2_ENDPOINT_URL and R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY)
if R2_CONFIGURADO and R2_BUCKET_MEDIA:
    # Buckets privados: los archivos solo salen por la API autenticada (FileField.open), nunca por URL pública
    STORAGES["default"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": R2_BUCKET_MEDIA,
            "endpoint_url": R2_ENDPOINT_URL,
            "access_key": R2_ACCESS_KEY_ID,
            "secret_key": R2_SECRET_ACCESS_KEY,
            "region_name": "auto",
            "signature_version": "s3v4",
            "file_overwrite": False,
            "default_acl": None,
        },
    }
# Archivos subidos (comprobantes). NO se sirven públicamente: solo por la API autenticada.
MEDIA_ROOT = Path(os.getenv("MEDIA_ROOT", BASE_DIR / "media"))
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Django REST Framework --------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    # Intentos de contraseña para desbloquear Configuración (evita adivinarla por fuerza bruta)
    "DEFAULT_THROTTLE_RATES": {"desbloqueo_config": "5/min"},
    "PAGE_SIZE": 50,
}

# --- Gemini -----------------------------------------------------------------
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
# Se usa si el modelo principal está saturado (503) después de los reintentos
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-flash-lite-latest")
GEMINI_MAX_REINTENTOS = int(os.getenv("GEMINI_MAX_REINTENTOS", "3"))
GEMINI_TIMEOUT_SEGUNDOS = int(os.getenv("GEMINI_TIMEOUT_SEGUNDOS", "20"))
# Mensajes previos del cliente que se envían como contexto a la IA
GEMINI_HISTORY_MESSAGES = int(os.getenv("GEMINI_HISTORY_MESSAGES", "12"))
GEMINI_HISTORY_HOURS = int(os.getenv("GEMINI_HISTORY_HOURS", "3"))
# Cuánto se pausa el bot cuando una persona toma la conversación (se renueva con cada respuesta humana)
BOT_PAUSA_HORAS = int(os.getenv("BOT_PAUSA_HORAS", "2"))
# Si el cliente no escribió en estas horas, su próximo mensaje inicia una conversación nueva
NUEVA_CONVERSACION_HORAS = int(os.getenv("NUEVA_CONVERSACION_HORAS", "12"))

# --- Panel --------------------------------------------------------------------
# Cuánto dura el desbloqueo de Configuración tras reingresar la contraseña
CONFIG_DESBLOQUEO_MINUTOS = int(os.getenv("CONFIG_DESBLOQUEO_MINUTOS", "15"))
# WhatsApp de soporte que el panel muestra cuando algo falla repetidamente (ej: +56912345678)
SOPORTE_TELEFONO = os.getenv("SOPORTE_TELEFONO", "").strip()

# --- Sitio público (portada y páginas legales) ----------------------------------
# Deben coincidir EXACTAMENTE con los documentos del SII: Meta los compara al verificar la empresa
EMPRESA_NOMBRE_LEGAL = os.getenv("EMPRESA_NOMBRE_LEGAL", "").strip()
# Nombre de fantasía para el pie de página; la razón social completa va en los textos legales
EMPRESA_NOMBRE_FANTASIA = os.getenv("EMPRESA_NOMBRE_FANTASIA", "").strip()
EMPRESA_RUT = os.getenv("EMPRESA_RUT", "").strip()
EMPRESA_DIRECCION = os.getenv("EMPRESA_DIRECCION", "").strip()
CONTACTO_EMAIL = os.getenv("CONTACTO_EMAIL", "").strip()
SITIO_URL = os.getenv("SITIO_URL", "").strip().rstrip("/")

# --- WhatsApp Cloud API -----------------------------------------------------
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "")
# Token por defecto; cada Local puede tener el suyo propio
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v23.0")
WHATSAPP_SEND_REPLIES = env_bool("WHATSAPP_SEND_REPLIES", True)
# "Conectar WhatsApp" (registro insertado / Embedded Signup): app de Meta y configuración de Facebook Login for Business
WHATSAPP_APP_ID = os.getenv("WHATSAPP_APP_ID", "1097035523211425")
WHATSAPP_ES_CONFIG_ID = os.getenv("WHATSAPP_ES_CONFIG_ID", "")
# Clave(s) Fernet para cifrar los tokens de WhatsApp de cada local en la base (ver comandas/cifrado.py)
TOKENS_CLAVE = os.getenv("TOKENS_CLAVE", "")
# Tamaño máximo de audios/imágenes/PDF que se descargan y se envían a Gemini
WHATSAPP_MAX_MEDIA_MB = int(os.getenv("WHATSAPP_MAX_MEDIA_MB", "10"))
# Aceptar webhooks SIN firma cuando falta WHATSAPP_APP_SECRET: solo en desarrollo. En producción, sin el secreto
# (por ejemplo, si se borra la variable por error) el webhook rechaza todo en vez de aceptar mensajes falsos.
WHATSAPP_PERMITIR_SIN_FIRMA = env_bool("WHATSAPP_PERMITIR_SIN_FIRMA", DEBUG)
# Responder 200 a Meta al instante y procesar el mensaje en un hilo aparte
WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO = env_bool("WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO", True)

# Precios de Gemini (USD por 1M de tokens: entrada, salida), plan pagado. Para el costo en Administración.
# Fuente: https://aistudio.google.com/docs/pricing (revisado 2026-11-09). Actualizar si Google cambia precios.
GEMINI_PRECIOS_USD = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
}
# Tipo de cambio para mostrar costos en pesos (aproximado; ajustar cada tanto)
DOLAR_CLP = int(os.getenv("DOLAR_CLP", "950"))
# --- Cola de mensajes (comandas/cola.py) ---------------------------------------
# Cuánto puede tardar un mensaje antes de que otro proceso dé por caído al que lo atendía
# (Gemini con reintentos y modelo de respaldo tarda ~1,5 minutos en el peor caso; se renueva en cada mensaje)
COLA_TURNO_SEGUNDOS = int(os.getenv("COLA_TURNO_SEGUNDOS", "120"))
# Intentos por mensaje si el proceso falla o se interrumpe (p. ej. un reinicio mientras Gemini responde)
COLA_MAX_INTENTOS = int(os.getenv("COLA_MAX_INTENTOS", "3"))
# Meta a veces entrega un mensaje con minutos de atraso (con coexistencia se vio uno de ~4 min). Si el cliente lo escribió
# hace más de esto ANTES de la última respuesta que le enviamos, es un mensaje viejo fuera de orden: se guarda en el chat
# pero el bot no lo responde (respondería algo que ya se resolvió, ej. reabrir un pedido ya entregado)
MENSAJE_VIEJO_SEGUNDOS = int(os.getenv("MENSAJE_VIEJO_SEGUNDOS", "90"))
# Segundos que el bot espera desde el ÚLTIMO mensaje del cliente antes de responder: si escribe varios
# seguidos ("emm", "nose", "transferencia"), se responden juntos (una consulta a la IA, una respuesta)
COLA_ESPERA_SEGUNDOS = float(os.getenv("COLA_ESPERA_SEGUNDOS", "4"))
# Máximo de mensajes que se juntan en una sola respuesta
COLA_MAX_AGRUPADOS = int(os.getenv("COLA_MAX_AGRUPADOS", "10"))
# Días que se guardan las entradas ya procesadas (el historial real queda en Mensaje)
COLA_DIAS_HISTORIAL = int(os.getenv("COLA_DIAS_HISTORIAL", "7"))

# --- Logging ----------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simple": {"format": "[{asctime}] {levelname} {name}: {message}", "style": "{"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simple"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {"comandas": {"level": os.getenv("COMANDAS_LOG_LEVEL", "DEBUG" if DEBUG else "INFO")}},
}
