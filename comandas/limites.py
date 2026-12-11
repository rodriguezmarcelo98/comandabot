"""
Límite de intentos de login (contra adivinar contraseñas por fuerza bruta) en el login del panel
(POST /api/auth/token/) y en el del admin de Django (POST /admin/login/).

Se cuenta por NOMBRE DE USUARIO y no por IP: detrás del proxy de Railway la IP real depende de cuántos saltos
haya y una cabecera falsa evadiría un límite por IP. Con límite por usuario, adivinar la clave de una cuenta
tiene un tope aunque el atacante cambie de IP. (Costo: quien spamee un usuario puede bloquearlo unos minutos.)

El contador vive en el caché de Django (en memoria de cada proceso de gunicorn): con 2 procesos el tope real
es hasta el doble del declarado. Sirve para frenar la fuerza bruta, no es un contador exacto.
"""

import json

from django.core.cache import cache
from django.http import JsonResponse

from .errores import _responder

# (segundos de la ventana, intentos máximos): se cumplen todas
LIMITES = [(60, 5), (3600, 30)]
RUTAS = ("/api/auth/token/", "/admin/login/")


def _usuario(request):
    if request.content_type == "application/json":
        try:
            return str(json.loads(request.body or b"{}").get("username", ""))
        except (ValueError, AttributeError):
            return ""
    return str(request.POST.get("username", ""))


def _excedido(usuario):
    """Registra el intento y devuelve los segundos de espera si se pasó de algún límite, o 0."""
    espera = 0
    for ventana, maximo in LIMITES:
        clave = f"login:{ventana}:{usuario.strip().lower()[:150]}"
        cache.add(clave, 0, timeout=ventana)
        try:
            intentos = cache.incr(clave)
        except ValueError:  # expiró justo entre add e incr
            cache.set(clave, 1, timeout=ventana)
            intentos = 1
        if intentos > maximo:
            espera = max(espera, ventana)
    return espera


class LimiteLoginMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST" and request.path in RUTAS:
            espera = _excedido(_usuario(request))
            if espera:
                if request.path.startswith("/api/"):
                    r = JsonResponse({"detail": "Demasiados intentos. Espera unos minutos e inténtalo de nuevo."}, status=429)
                else:
                    r = _responder(request, 429)
                r["Retry-After"] = str(espera)
                return r
        return self.get_response(request)
