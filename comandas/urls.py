from django.urls import include, path, re_path
from rest_framework.routers import DefaultRouter

from .administracion import ResumenAdminView

from .views import (
    ComprobanteArchivoView,
    ConversacionViewSet,
    ImagenMenuArchivoView,
    ImagenMenuViewSet,
    CerrarSesionView,
    DesbloquearConfigView,
    MensajeArchivoView,
    LocalViewSet,
    MeView,
    OrdenViewSet,
    ProductoViewSet,
    WhatsAppWebhookView,
    panel,
)

router = DefaultRouter()
router.register("locales", LocalViewSet, basename="local")
router.register("productos", ProductoViewSet, basename="producto")
router.register("ordenes", OrdenViewSet, basename="orden")
router.register("conversaciones", ConversacionViewSet, basename="conversacion")
router.register("imagenes-menu", ImagenMenuViewSet, basename="imagen-menu")

urlpatterns = [
    path("webhooks/whatsapp/", WhatsAppWebhookView.as_view(), name="whatsapp-webhook"),
    path("api/me/", MeView.as_view(), name="api-me"),
    path("api/admin/resumen/", ResumenAdminView.as_view(), name="admin-resumen"),
    path("api/auth/logout/", CerrarSesionView.as_view(), name="logout"),
    path("api/auth/desbloquear-config/", DesbloquearConfigView.as_view(), name="desbloquear-config"),
    path("api/comprobantes/<int:pk>/archivo/", ComprobanteArchivoView.as_view(), name="comprobante-archivo"),
    path("api/mensajes/<int:pk>/archivo/", MensajeArchivoView.as_view(), name="mensaje-archivo"),
    path("api/imagenes-menu/<int:pk>/archivo/", ImagenMenuArchivoView.as_view(), name="imagen-menu-archivo"),
    path("api/", include(router.urls)),
    re_path(r"^panel/(?P<ruta>.*)$", panel, name="panel"),
    path("", include("comandas.sitio")),
]
