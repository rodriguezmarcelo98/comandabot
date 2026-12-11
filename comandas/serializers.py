import re
from datetime import timedelta

from django.utils import timezone
from rest_framework import serializers

from .models import (
    DIAS,
    INSTRUCCIONES_BOT_POR_DEFECTO,
    NOMBRES_DIAS,
    REGLAS_POR_DEFECTO,
    Cliente,
    Comprobante,
    ImagenMenu,
    ItemOrden,
    Local,
    Mensaje,
    Orden,
    Producto,
)


HORA_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class LocalSerializer(serializers.ModelSerializer):
    """
    Configuración del local que edita el dueño desde el panel.
    Lo técnico (WhatsApp, slug, activo) queda fuera o solo lectura: lo administra el superadmin.
    """

    horario_texto = serializers.CharField(read_only=True)
    abierto_ahora = serializers.SerializerMethodField()
    instrucciones_por_defecto = serializers.SerializerMethodField()
    reglas_por_defecto = serializers.SerializerMethodField()
    primera_fecha_encargo = serializers.SerializerMethodField()
    dias_anticipacion = serializers.IntegerField(min_value=0, max_value=60, required=False)
    porcentaje_abono = serializers.IntegerField(min_value=0, max_value=100, required=False)
    whatsapp_conectado = serializers.BooleanField(read_only=True)

    class Meta:
        model = Local
        fields = [
            "id", "nombre", "slug", "whatsapp_numero", "moneda",
            # Local y horario
            "direccion", "horario_semanal", "horario",
            "horario_texto", "abierto_ahora", "tiempo_retiro", "tiempo_delivery",
            # Entrega
            "hace_delivery", "costo_envio", "pedido_minimo_delivery",
            # Pagos
            "acepta_efectivo", "acepta_transferencia", "acepta_tarjeta", "tarjeta_solo_en_local", "datos_transferencia",
            # Bot
            "bot_activo", "instrucciones_bot", "reglas", "instrucciones_por_defecto", "reglas_por_defecto",
            # Menú
            "envio_menu", "menu_al_saludar",
            # Pedidos por encargo
            "tipo_pedidos", "dias_anticipacion", "porcentaje_abono", "primera_fecha_encargo",
            # Impresión
            "ancho_papel",
            # WhatsApp (solo lectura: se cambia con "Conectar WhatsApp")
            "whatsapp_conectado", "whatsapp_coexistencia", "whatsapp_conectado_en", "whatsapp_desconexion",
        ]
        read_only_fields = [
            "slug", "whatsapp_numero", "moneda",
            "whatsapp_coexistencia", "whatsapp_conectado_en", "whatsapp_desconexion",
        ]

    def get_primera_fecha_encargo(self, local):
        fecha = local.primera_fecha_encargo() if local.es_encargo else None
        return fecha.isoformat() if fecha else None

    def get_abierto_ahora(self, local):
        return local.esta_abierto()

    def get_instrucciones_por_defecto(self, _):
        return INSTRUCCIONES_BOT_POR_DEFECTO

    def get_reglas_por_defecto(self, _):
        return REGLAS_POR_DEFECTO

    def validate_horario_semanal(self, valor):
        if not isinstance(valor, dict) or set(valor) - set(DIAS):
            raise serializers.ValidationError("Formato de horario inválido.")
        limpio = {}
        for dia, d in valor.items():
            if not isinstance(d, dict):
                raise serializers.ValidationError(f"{NOMBRES_DIAS[dia]}: formato inválido.")
            desde, hasta = str(d.get("desde", "")), str(d.get("hasta", ""))
            if not (HORA_RE.match(desde) and HORA_RE.match(hasta)):
                raise serializers.ValidationError(f"{NOMBRES_DIAS[dia]}: usa horas como 19:00.")
            if desde == hasta and d.get("abierto"):
                raise serializers.ValidationError(f"{NOMBRES_DIAS[dia]}: la apertura y el cierre no pueden ser iguales.")
            limpio[dia] = {"abierto": bool(d.get("abierto")), "desde": desde, "hasta": hasta}
        return limpio

    def validate(self, attrs):
        def valor(campo):
            return attrs.get(campo, getattr(self.instance, campo, None))

        if not any(valor(c) for c in ("acepta_efectivo", "acepta_transferencia", "acepta_tarjeta")):
            raise serializers.ValidationError({"acepta_efectivo": "Activa al menos un medio de pago."})
        if (
            valor("hace_delivery")
            and valor("tarjeta_solo_en_local")
            and not (valor("acepta_efectivo") or valor("acepta_transferencia"))
        ):
            raise serializers.ValidationError(
                {"tarjeta_solo_en_local": "Si la tarjeta es solo en el local, para delivery necesitas aceptar efectivo o transferencia."}
            )
        for campo in ("costo_envio", "pedido_minimo_delivery"):
            if campo in attrs and attrs[campo] < 0:
                raise serializers.ValidationError({campo: "No puede ser negativo."})
        return attrs


class ProductoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Producto
        fields = ["id", "local", "nombre", "descripcion", "categoria", "precio", "disponible", "orden"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request is not None:
            # Solo se pueden crear/mover productos en locales propios
            self.fields["local"].queryset = Local.objects.all() if request.user.is_superuser else request.user.locales.all()

    def validate_nombre(self, valor):
        valor = valor.strip()
        if not valor:
            raise serializers.ValidationError("El nombre es obligatorio.")
        return valor

    def validate_precio(self, valor):
        if valor < 0:
            raise serializers.ValidationError("El precio no puede ser negativo.")
        return valor

    def validate(self, attrs):
        # Nombre único dentro del local (la constraint de la DB daría un error 500 poco claro)
        local = attrs.get("local", getattr(self.instance, "local", None))
        nombre = attrs.get("nombre", getattr(self.instance, "nombre", None))
        repetido = Producto.objects.filter(local=local, nombre__iexact=nombre)
        if self.instance:
            repetido = repetido.exclude(pk=self.instance.pk)
        if repetido.exists():
            raise serializers.ValidationError({"nombre": "Ya existe un producto con ese nombre."})
        return attrs


class ClienteSerializer(serializers.ModelSerializer):
    bot_pausado = serializers.BooleanField(read_only=True)

    class Meta:
        model = Cliente
        fields = [
            "id", "telefono", "nombre", "direccion",
            "necesita_humano", "motivo_atencion", "atencion_desde", "bot_pausado", "bot_pausado_hasta",
        ]


class MensajeSerializer(serializers.ModelSerializer):
    autor = serializers.SerializerMethodField()
    tiene_archivo = serializers.SerializerMethodField()

    class Meta:
        model = Mensaje
        fields = ["id", "direccion", "tipo", "texto", "creado", "autor", "error_envio", "tiene_archivo", "mime_type"]

    def get_autor(self, m):
        if m.direccion == Mensaje.Direccion.ENTRANTE:
            return "cliente"
        if m.desde_telefono:
            return "Desde el teléfono"
        return m.usuario.get_full_name() or m.usuario.get_username() if m.usuario_id else "bot"

    def get_tiene_archivo(self, m):
        return bool(m.archivo)


class ConversacionSerializer(ClienteSerializer):
    """Cliente + datos del chat (anotados en la consulta de ConversacionViewSet)."""

    ultimo_mensaje = serializers.DateTimeField(read_only=True)
    ultimo_texto = serializers.CharField(read_only=True)
    ultima_direccion = serializers.CharField(read_only=True)
    no_leidos = serializers.IntegerField(read_only=True)
    ventana_expira = serializers.SerializerMethodField()

    class Meta(ClienteSerializer.Meta):
        fields = ClienteSerializer.Meta.fields + [
            "ultimo_mensaje", "ultimo_texto", "ultima_direccion", "no_leidos", "ventana_expira",
        ]

    def get_ventana_expira(self, c):
        """Hasta cuándo se le puede escribir libremente (24 h desde su último mensaje, regla de WhatsApp)."""
        ultimo = getattr(c, "ultimo_entrante", None)
        return ultimo + timedelta(hours=24) if ultimo else None


class ImagenMenuSerializer(serializers.ModelSerializer):
    # Solo JPEG/PNG de hasta 5 MB: es lo que WhatsApp acepta como imagen
    TIPOS = ("image/jpeg", "image/png")
    MAX_BYTES = 5 * 1024 * 1024

    class Meta:
        model = ImagenMenu
        fields = ["id", "local", "archivo", "mime_type", "orden", "creado"]
        read_only_fields = ["mime_type", "creado"]
        extra_kwargs = {"archivo": {"write_only": True}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request is not None:
            self.fields["local"].queryset = Local.objects.all() if request.user.is_superuser else request.user.locales.all()

    def validate_archivo(self, archivo):
        if archivo.content_type not in self.TIPOS:
            raise serializers.ValidationError("Sube una imagen JPG o PNG.")
        if archivo.size > self.MAX_BYTES:
            raise serializers.ValidationError("La imagen pesa más de 5 MB (límite de WhatsApp).")
        return archivo

    def create(self, validated_data):
        validated_data["mime_type"] = validated_data["archivo"].content_type
        return super().create(validated_data)


class ProductoImportadoSerializer(serializers.Serializer):
    nombre = serializers.CharField(max_length=120, trim_whitespace=True)
    precio = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    categoria = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    descripcion = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class ResponderSerializer(serializers.Serializer):
    texto = serializers.CharField(max_length=4096, trim_whitespace=True)


class ItemOrdenSerializer(serializers.ModelSerializer):
    subtotal = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = ItemOrden
        fields = ["id", "producto", "nombre_producto", "precio_unitario", "cantidad", "notas", "subtotal"]


class ComprobanteSerializer(serializers.ModelSerializer):
    coincide_monto = serializers.BooleanField(read_only=True, allow_null=True)

    class Meta:
        model = Comprobante
        fields = ["id", "monto_detectado", "fecha_detectada", "banco", "destinatario", "mime_type", "coincide_monto", "creado"]


class OrdenSerializer(serializers.ModelSerializer):
    cliente = ClienteSerializer(read_only=True)
    items = ItemOrdenSerializer(many=True, read_only=True)
    comprobantes = ComprobanteSerializer(many=True, read_only=True)

    class Meta:
        model = Orden
        fields = [
            "id", "local", "numero", "estado", "tipo_entrega", "direccion_entrega", "metodo_pago", "notas",
            "costo_envio", "total", "impresa", "cliente", "items", "comprobantes", "mensaje_original",
            "creado", "actualizado", "cerrado", "fecha_entrega", "hora_entrega", "abono", "avisado_en",
        ]
        # Desde el frontend solo se cambia estado / impresa / notas
        read_only_fields = [
            "local", "numero", "tipo_entrega", "direccion_entrega", "metodo_pago", "costo_envio", "total",
            "mensaje_original", "creado", "actualizado", "cerrado", "fecha_entrega", "hora_entrega", "abono",
            "avisado_en",
        ]

    def validate_estado(self, nuevo):
        """
        Transiciones permitidas:
          pendiente -> retirado (retiro) | enviado (delivery) | cancelado
          cerrado   -> pendiente (para deshacer un clic equivocado)
        """
        orden = self.instance
        if orden is None or nuevo == orden.estado:
            return nuevo
        if orden.esta_cerrada:
            if nuevo != Orden.Estado.PENDIENTE:
                raise serializers.ValidationError("La orden ya está cerrada; solo se puede reabrir.")
            return nuevo
        if nuevo == Orden.Estado.CANCELADO or nuevo == orden.estado_de_cierre():
            return nuevo
        raise serializers.ValidationError(
            f"Un pedido de {orden.get_tipo_entrega_display().lower()} se cierra como "
            f"'{orden.estado_de_cierre().label}' o 'Cancelado'."
        )

    def update(self, instance, validated_data):
        if "estado" in validated_data and validated_data["estado"] != instance.estado:
            cerrando = validated_data["estado"] in Orden.ESTADOS_CERRADOS
            instance.cerrado = timezone.now() if cerrando else None
        return super().update(instance, validated_data)


class SimularMensajeSerializer(serializers.Serializer):
    telefono = serializers.CharField(max_length=32, default="5491100000000")
    texto = serializers.CharField(max_length=4000, required=False, allow_blank=True, default="")
    archivo = serializers.FileField(required=False)
    nombre = serializers.CharField(max_length=120, required=False, default="")


class ConectarWhatsAppSerializer(serializers.Serializer):
    """Lo que entrega el popup de Meta al terminar "Conectar WhatsApp" (registro insertado v5)."""

    code = serializers.CharField(max_length=2000)
    phone_number_id = serializers.RegexField(r"^\d{5,30}$")
    waba_id = serializers.RegexField(r"^\d{5,30}$")
    business_id = serializers.RegexField(r"^\d{5,30}$", required=False, allow_blank=True, default="")
    # Evento FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING; el backend lo confirma consultando el número
    coexistencia = serializers.BooleanField(default=True)


class AceptarLegalSerializer(serializers.Serializer):
    """Datos de quien contrata y casillas de aceptación, antes de conectar WhatsApp (ver legal.py)."""

    razon_social = serializers.CharField(max_length=160)
    rut = serializers.CharField(max_length=20)
    representante = serializers.CharField(max_length=120)
    email = serializers.EmailField()
    acepta_terminos = serializers.BooleanField()
    acepta_encargo = serializers.BooleanField()
    declara_facultado = serializers.BooleanField()
    # Versiones que vio el usuario: si cambiaron mientras tenía la pantalla abierta, debe recargar
    versiones = serializers.DictField(child=serializers.CharField())

    def validate_rut(self, valor):
        from .legal import normalizar_rut

        rut = normalizar_rut(valor)
        if not rut:
            raise serializers.ValidationError("El RUT no es válido: revisa el dígito verificador.")
        return rut

    def validate(self, datos):
        from .legal import documentos_vigentes

        if not (datos["acepta_terminos"] and datos["acepta_encargo"] and datos["declara_facultado"]):
            raise serializers.ValidationError("Debes marcar las tres casillas para continuar.")
        vigentes = {d["tipo"]: d["version"] for d in documentos_vigentes()}
        if datos["versiones"] != vigentes:
            raise serializers.ValidationError("Los documentos se actualizaron. Recarga la página y revísalos de nuevo.")
        return datos
