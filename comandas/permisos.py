"""
Desbloqueo de Configuración con contraseña.

El panel suele quedar abierto en un tablet del local, al alcance de empleados. Para modificar la
configuración (datos del local, menú, pagos, bot) hay que volver a ingresar la contraseña: el
servidor entrega un token firmado de corta duración que se envía en la cabecera X-Config-Token.
"""

from django.conf import settings
from django.core import signing
from rest_framework.permissions import SAFE_METHODS, BasePermission

SALT = "comandabot.config-desbloqueo"
CABECERA = "X-Config-Token"


def _firmador():
    return signing.TimestampSigner(salt=SALT)


def generar_token_config(user):
    return _firmador().sign(str(user.pk))


def token_config_valido(request):
    token = request.headers.get(CABECERA, "")
    try:
        valor = _firmador().unsign(token, max_age=settings.CONFIG_DESBLOQUEO_MINUTOS * 60)
    except signing.BadSignature:  # incluye SignatureExpired
        return False
    return valor == str(request.user.pk)


class ConfigDesbloqueada(BasePermission):
    """Lectura libre; para escribir hace falta haber confirmado la contraseña hace poco."""

    message = {"detail": "Confirma tu contraseña para modificar la configuración.", "code": "config_bloqueada"}

    def has_permission(self, request, view):
        return request.method in SAFE_METHODS or token_config_valido(request)
