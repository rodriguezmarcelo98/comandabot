"""
Cifrado de secretos guardados en la base (hoy: el token de WhatsApp de cada local).

Se usa Fernet (AES + HMAC) con la clave TOKENS_CLAVE del .env, aparte de DJANGO_SECRET_KEY para poder
cambiar una sin perder la otra. Los valores cifrados llevan el prefijo "enc:"; un valor sin prefijo se
trata como texto plano (datos antiguos o cargados a mano en el admin: Local.save() los cifra).

OJO: si se pierde TOKENS_CLAVE, los tokens no se pueden leer y cada local debe volver a "Conectar WhatsApp".
Para cambiar la clave: poner la nueva PRIMERO y la vieja después, separadas por coma (TOKENS_CLAVE=nueva,vieja),
correr `python manage.py recifrar_tokens` y luego quitar la vieja.
"""

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

PREFIJO = "enc:"


def _fernet() -> MultiFernet:
    claves = [c.strip() for c in settings.TOKENS_CLAVE.split(",") if c.strip()]
    if not claves:
        if not settings.DEBUG:
            raise ImproperlyConfigured("Falta TOKENS_CLAVE en el .env (clave para cifrar los tokens de WhatsApp).")
        # Solo desarrollo: clave derivada de SECRET_KEY para no exigir configuración extra
        claves = [base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest()).decode()]
    return MultiFernet([Fernet(c.encode()) for c in claves])


def esta_cifrado(valor: str) -> bool:
    return bool(valor) and valor.startswith(PREFIJO)


def cifrar(texto: str) -> str:
    if not texto or esta_cifrado(texto):
        return texto
    return PREFIJO + _fernet().encrypt(texto.encode()).decode()


def descifrar(valor: str) -> str:
    """Texto plano del valor guardado. "" si no se puede descifrar (clave equivocada o perdida)."""
    if not esta_cifrado(valor):
        return valor or ""
    try:
        return _fernet().decrypt(valor.removeprefix(PREFIJO).encode()).decode()
    except InvalidToken:
        logger.error("No se pudo descifrar un token: ¿cambió TOKENS_CLAVE?")
        return ""


def recifrar(valor: str) -> str:
    """Vuelve a cifrar con la primera clave de TOKENS_CLAVE (para rotar claves)."""
    if not esta_cifrado(valor):
        return cifrar(valor)
    return PREFIJO + _fernet().rotate(valor.removeprefix(PREFIJO).encode()).decode()
