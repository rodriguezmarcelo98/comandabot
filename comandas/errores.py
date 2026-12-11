"""
Páginas de error con la marca de ComandaBot (400, 403, 404, 500 y fallo de CSRF) y la ruta de salud.

- En /api/ y /webhooks/ siguen respondiendo JSON (el panel y Meta no leen HTML).
- Las plantillas (templates/errores/) son autocontenidas: el 500 se renderiza sin contexto ni base de datos.
- Los 502/503/504 los produce el borde de Railway cuando la app no responde: no se pueden servir desde Django.
  Para que casi no ocurran en los despliegues está el healthcheck (/salud/, ver railway.json).
"""

import logging

from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)

PREFIJOS_JSON = ("/api/", "/webhooks/")

MENSAJES = {
    400: "Solicitud inválida.",
    403: "No tienes permiso para hacer esto.",
    404: "No encontrado.",
    429: "Demasiados intentos. Espera unos minutos e inténtalo de nuevo.",
    500: "Error interno del servidor.",
}


def _responder(request, status, detalle=None, **contexto):
    detalle = detalle or MENSAJES[status]
    if request.path.startswith(PREFIJOS_JSON):
        return JsonResponse({"detail": detalle}, status=status)
    try:
        # Sin `request` a propósito: no se ejecutan procesadores de contexto (que podrían tocar la base de datos)
        html = render_to_string(f"errores/{status}.html", {"detalle": detalle, **contexto})
    except Exception:  # pragma: no cover - último recurso: un error al mostrar el error no debe tumbar nada más
        logger.exception("No se pudo renderizar la página de error %s", status)
        return HttpResponse(detalle, status=status, content_type="text/plain; charset=utf-8")
    respuesta = HttpResponse(html, status=status)
    respuesta["Cache-Control"] = "no-store"
    return respuesta


def error_400(request, exception=None):
    return _responder(request, 400)


def error_403(request, exception=None):
    # El mensaje de PermissionDenied suele ser técnico: solo se muestra el genérico
    return _responder(request, 403)


def error_404(request, exception=None):
    return _responder(request, 404)


def error_500(request):
    return _responder(request, 500)


def csrf_fallido(request, reason=""):
    """Formulario con el token de seguridad vencido (típico: pestaña abierta mucho rato o cookies bloqueadas)."""
    return _responder(
        request, 403, "Tu sesión de seguridad venció. Recarga la página e inténtalo de nuevo.", csrf=True,
    )


def salud(request):
    """Healthcheck de Railway: responde 200 cuando la app ya arrancó (migraciones y estáticos ya corrieron)."""
    return HttpResponse("ok", content_type="text/plain")
