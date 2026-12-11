from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from comandas.errores import salud
from rest_framework.authtoken.views import ObtainAuthToken


class ObtenerToken(ObtainAuthToken):
    """Login del panel. Sin autenticación previa: con SessionAuthentication, una sesión abierta (p. ej. el admin
    de Django en el mismo navegador) hacía exigir CSRF y el login del panel fallaba con 403."""

    authentication_classes = []


obtain_auth_token = ObtenerToken.as_view()

handler400 = "comandas.errores.error_400"
handler403 = "comandas.errores.error_403"
handler404 = "comandas.errores.error_404"
handler500 = "comandas.errores.error_500"

urlpatterns = [
    path("salud/", salud, name="salud"),
    # Dominio dedicado al panel (panel.comandabot.cl): la raíz lleva directo al panel. La portada pública
    # vive en comandabot.cl (sitio estático); /privacidad/ y demás páginas legales siguen funcionando.
    *([path("", RedirectView.as_view(url="/panel/", permanent=False))] if settings.PANEL_EN_RAIZ else []),
    path("admin/", admin.site.urls),
    path("api/auth/token/", obtain_auth_token, name="api-token"),
    path("api-auth/", include("rest_framework.urls")),
    path("", include("comandas.urls")),
]
