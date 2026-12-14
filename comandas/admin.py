from django.contrib import admin

from .models import AceptacionLegal, Cliente, Comprobante, ImagenMenu, ItemOrden, Local, Mensaje, Orden, Producto


class ProductoInline(admin.TabularInline):
    model = Producto
    extra = 1
    fields = ["orden", "nombre", "categoria", "precio", "disponible", "descripcion"]


@admin.register(Local)
class LocalAdmin(admin.ModelAdmin):
    list_display = ["nombre", "plan", "inicio_servicio", "pagado_hasta", "whatsapp_numero", "whatsapp_phone_number_id", "activo"]
    list_filter = ["plan", "activo"]
    prepopulated_fields = {"slug": ["nombre"]}
    filter_horizontal = ["usuarios"]
    inlines = [ProductoInline]


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    list_display = ["nombre", "local", "categoria", "precio", "disponible", "orden"]
    list_filter = ["local", "disponible", "categoria"]
    list_editable = ["precio", "disponible", "orden"]
    search_fields = ["nombre"]


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ["telefono", "nombre", "local", "creado"]
    list_filter = ["local"]
    search_fields = ["telefono", "nombre"]


class ItemOrdenInline(admin.TabularInline):
    model = ItemOrden
    extra = 0
    readonly_fields = ["subtotal"]


@admin.register(Orden)
class OrdenAdmin(admin.ModelAdmin):
    list_display = ["numero", "local", "cliente", "estado", "tipo_entrega", "metodo_pago", "total", "impresa", "creado"]
    list_filter = ["local", "estado", "tipo_entrega", "metodo_pago", "impresa"]
    list_editable = ["estado"]
    search_fields = ["cliente__telefono", "cliente__nombre"]
    readonly_fields = ["numero", "total", "mensaje_original", "respuesta_ia", "creado"]
    inlines = [ItemOrdenInline]


@admin.register(Mensaje)
class MensajeAdmin(admin.ModelAdmin):
    list_display = ["creado", "local", "cliente", "direccion", "texto"]
    list_filter = ["local", "direccion"]
    search_fields = ["texto", "cliente__telefono"]


@admin.register(Comprobante)
class ComprobanteAdmin(admin.ModelAdmin):
    list_display = ["creado", "local", "cliente", "orden", "monto_detectado", "banco"]
    list_filter = ["local"]
    raw_id_fields = ["orden", "cliente"]


@admin.register(ImagenMenu)
class ImagenMenuAdmin(admin.ModelAdmin):
    list_display = ["id", "local", "orden", "mime_type", "creado"]
    list_filter = ["local"]


@admin.register(AceptacionLegal)
class AceptacionLegalAdmin(admin.ModelAdmin):
    """Evidencia de contratos aceptados en el panel: solo lectura."""

    list_display = ["local", "documento", "version", "razon_social", "rut", "usuario", "creado"]
    list_filter = ["documento", "version"]
    search_fields = ["local__nombre", "razon_social", "rut"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
