"""
Sitio público: portada que ofrece ComandaBot y páginas legales (privacidad, términos, cookies).
Páginas estáticas con plantillas de Django; los datos de la empresa salen del .env (ver settings).
"""

from urllib.parse import quote

from django.conf import settings
from django.http import Http404
from django.shortcuts import render
from django.urls import path
from django.views.generic import TemplateView

MENSAJE_WHATSAPP = "Hola, quiero saber más de ComandaBot para mi local."


def datos_empresa(request):
    """Context processor: datos legales y de contacto para el pie de página y las políticas."""
    telefono = "".join(c for c in settings.SOPORTE_TELEFONO if c.isdigit())
    return {
        "empresa": {
            "nombre_legal": settings.EMPRESA_NOMBRE_LEGAL,
            "nombre_fantasia": settings.EMPRESA_NOMBRE_FANTASIA,
            "rut": settings.EMPRESA_RUT,
            "direccion": settings.EMPRESA_DIRECCION,
            "email": settings.CONTACTO_EMAIL,
            "telefono": settings.SOPORTE_TELEFONO,
            "whatsapp_url": f"https://wa.me/{telefono}?text={quote(MENSAJE_WHATSAPP)}" if telefono else "",
            "sitio_url": settings.SITIO_URL,
        },
        # Vacío = enlaces relativos (sitio estático y desarrollo); con PANEL_EN_RAIZ, "/" es el panel: ir a la portada real
        "portada_url": settings.PORTADA_URL if settings.PANEL_EN_RAIZ else "",
    }


class Pagina(TemplateView):
    actualizado = "16 de diciembre de 2026"  # fecha de las políticas: cambiarla al modificarlas

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "actualizado": self.actualizado}


def privacidad_local(request, slug):
    """
    Aviso de privacidad de UN local (art. 14 ter de la Ley 21.719): el local es el responsable de los datos de sus
    clientes y ComandaBot se lo publica, armado con lo que declaró al aceptar las condiciones. El bot enlaza aquí en
    su primera respuesta a cada cliente (services._con_aviso_privacidad). Necesita Django: no va en el sitio estático.
    """
    from .legal import pendientes, version
    from .models import AceptacionLegal, Local

    local = Local.objects.filter(slug=slug, activo=True).first()
    if not local or pendientes(local):
        raise Http404("Este local no tiene aviso de privacidad publicado.")
    aceptacion = local.aceptaciones_legales.filter(documento=AceptacionLegal.Documento.ENCARGO).first()
    return render(request, "sitio/privacidad_local.html", {
        "local": local, "titular": aceptacion, "actualizado": version(AceptacionLegal.Documento.ENCARGO),
    })


urlpatterns = [
    path("", Pagina.as_view(template_name="sitio/inicio.html"), name="inicio"),
    path("privacidad/", Pagina.as_view(template_name="sitio/privacidad.html"), name="privacidad"),
    path("privacidad/<slug:slug>/", privacidad_local, name="privacidad-local"),
    path("cookies/", Pagina.as_view(template_name="sitio/cookies.html"), name="cookies"),
    # Los que acepta el local en el panel: cada uno con su fecha (ver comandas/legal.py)
    path("terminos/", Pagina.as_view(template_name="sitio/terminos.html", actualizado="16 de diciembre de 2026"), name="terminos"),
    path("encargo-de-datos/", Pagina.as_view(template_name="sitio/encargo.html", actualizado="16 de diciembre de 2026"), name="encargo"),
]
