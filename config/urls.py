from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView
from rest_framework.authtoken.views import obtain_auth_token

urlpatterns = [
    # Dominio dedicado al panel (panel.comandabot.cl): la raíz lleva directo al panel. La portada pública
    # vive en comandabot.cl (sitio estático); /privacidad/ y demás páginas legales siguen funcionando.
    *([path("", RedirectView.as_view(url="/panel/", permanent=False))] if settings.PANEL_EN_RAIZ else []),
    path("admin/", admin.site.urls),
    path("api/auth/token/", obtain_auth_token, name="api-token"),
    path("api-auth/", include("rest_framework.urls")),
    path("", include("comandas.urls")),
]
