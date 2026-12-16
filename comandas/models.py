"""
Modelos multitenant de ComandaBot.

Toda entidad de negocio cuelga (directa o indirectamente) de `Local`, que es el
tenant. Las consultas siempre deben filtrarse por local: ver
`LocalScopedQuerySet.del_local()` y los viewsets en views.py.
"""

from calendar import monthrange
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils.timezone import localdate as timezone_localdate

from . import cifrado


def formatear_precio(monto):
    """Formato chileno: $8.500 (sin decimales si el monto es entero)."""
    monto = Decimal(monto)
    if monto == monto.to_integral_value():
        return "$" + f"{int(monto):,}".replace(",", ".")
    return "$" + f"{monto:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


class TimeStampedModel(models.Model):
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class LocalScopedQuerySet(models.QuerySet):
    def del_local(self, local):
        return self.filter(local=local)

    def de_usuario(self, user):
        """Registros de los locales a los que el usuario tiene acceso."""
        if user.is_superuser:
            return self
        return self.filter(local__usuarios=user)


class MetodoPago(models.TextChoices):
    EFECTIVO = "efectivo", "Efectivo"
    TRANSFERENCIA = "transferencia", "Transferencia"
    TARJETA = "tarjeta", "Tarjeta de débito/crédito"


# --- Valores por defecto para locales nuevos (el dueño los ajusta en Configuración) ---

INSTRUCCIONES_BOT_POR_DEFECTO = (
    "Atiende de forma amable y breve, en español de Chile: tutea al cliente, con un tono cercano "
    "pero sin exagerar modismos. Usa pocos emojis. Saluda por su nombre si lo conoces."
)

REGLAS_POR_DEFECTO = (
    "- Si el cliente pide algo que no está en el menú, ofrécele la alternativa más parecida.\n"
    "- Para delivery, confirma la dirección completa: calle, número, depto o casa y comuna.\n"
    "- Si preguntan por promociones y no hay ninguna indicada aquí, di que por ahora no hay."
)

DIAS = ["lun", "mar", "mie", "jue", "vie", "sab", "dom"]
NOMBRES_DIAS = {"lun": "Lunes", "mar": "Martes", "mie": "Miércoles", "jue": "Jueves", "vie": "Viernes", "sab": "Sábado", "dom": "Domingo"}


def horario_por_defecto():
    return {dia: {"abierto": True, "desde": "12:00", "hasta": "23:00"} for dia in DIAS}


def instrucciones_por_defecto():
    return INSTRUCCIONES_BOT_POR_DEFECTO


def reglas_por_defecto():
    return REGLAS_POR_DEFECTO


# Plan único de ComandaBot (decidido 2026-12-14): $44.990 al mes (IVA incluido) por local, sin importar su tamaño.
# `mensajes_mes` es un tope de uso justo BLANDO: el panel lo muestra y Administración avisa, pero el bot NO se corta.
# Un local que lo pasa se conversa a mano (plan aparte o cobro extra).
PLANES = {
    "unico": {
        "nombre": "ComandaBot",
        "mensajes_mes": 3000,
        "precio": 44990,
        "descripcion": "Todas las funciones, hasta unos 330 pedidos al mes. Si lo pasas, conversamos un plan a tu medida.",
    },
}
# Respuestas por la API que Meta no cobra cada mes, por número (desde 2026-10-01)
META_RESPUESTAS_GRATIS_MES = 1000


def _mismo_dia_del_mes(base, anio, mes):
    """El día de `base` en el mes indicado (acepta mes 0 o 13); si ese mes es más corto, su último día."""
    anio, mes = anio + (mes - 1) // 12, (mes - 1) % 12 + 1
    return date(anio, mes, min(base.day, monthrange(anio, mes)[1]))


def _inicio_del_dia(fecha):
    """Medianoche de esa fecha en la hora local (Chile), para filtrar por rango."""
    from django.utils import timezone

    return timezone.make_aware(datetime.combine(fecha, time.min))


class Local(TimeStampedModel):
    """Tenant: un comercio con su propio número de WhatsApp y catálogo."""

    nombre = models.CharField(max_length=120)
    slug = models.SlugField(unique=True)
    activo = models.BooleanField(default=True)
    # Día en que empezó a pagar: cada local se renueva ese mismo día de cada mes (ver ciclo())
    inicio_servicio = models.DateField(default=timezone_localdate, help_text="Se renueva este mismo día de cada mes.")
    # Hasta cuándo está pagado (o en prueba gratis). Lo llena ComandaBot a mano: al crear el local = fin de la prueba;
    # cada vez que pagan = fecha del próximo cobro. Solo avisa en Administración; NO corta el bot.
    pagado_hasta = models.DateField(
        null=True, blank=True, help_text="Hasta cuándo está pagado o en prueba. Pasada esta fecha, Administración lo marca vencido."
    )
    # Lo cambia ComandaBot (admin), no el dueño desde el panel
    plan = models.CharField(
        max_length=12, choices=[(k, v["nombre"]) for k, v in PLANES.items()], default="unico"
    )

    # Identificación del número en WhatsApp Cloud API.
    # El webhook trae `metadata.phone_number_id`: es la clave para rutear el mensaje.
    whatsapp_phone_number_id = models.CharField(
        max_length=64, unique=True, help_text="Phone number ID de Meta (no es el número de teléfono)."
    )
    whatsapp_numero = models.CharField(max_length=32, blank=True, help_text="Número visible, ej. +5491122334455")
    # Guardado CIFRADO (cifrado.py, clave TOKENS_CLAVE): leerlo con `token_whatsapp`, nunca directo
    whatsapp_access_token = models.TextField(
        blank=True, help_text="Opcional. Si está vacío se usa WHATSAPP_ACCESS_TOKEN del entorno. Se guarda cifrado."
    )
    # Lo llena "Conectar WhatsApp" (registro insertado de Meta, ver conexion_whatsapp.py)
    whatsapp_waba_id = models.CharField(max_length=64, blank=True, db_index=True, help_text="Cuenta de WhatsApp Business (WABA) del local.")
    whatsapp_business_id = models.CharField(max_length=64, blank=True, help_text="Portafolio comercial del local en Meta.")
    whatsapp_coexistencia = models.BooleanField(default=False, help_text="El número sigue en la app WhatsApp Business del teléfono.")
    whatsapp_pin = models.CharField(max_length=6, blank=True, help_text="PIN de verificación en dos pasos (solo números sin coexistencia).")
    whatsapp_conectado_en = models.DateTimeField(null=True, blank=True)
    # Motivo si el local se desconectó desde su app o Meta lo desconectó ("" = conectado o nunca conectado)
    whatsapp_desconexion = models.CharField(max_length=120, blank=True)

    # Contexto que se inyecta en el prompt de la IA
    direccion = models.CharField(max_length=255, blank=True)
    # Horario por día: {"lun": {"abierto": true, "desde": "19:00", "hasta": "00:00"}, ...}
    # Si "hasta" <= "desde", cierra al día siguiente (ej. 19:00 a 02:00).
    horario_semanal = models.JSONField(default=horario_por_defecto, blank=True)
    horario = models.CharField(max_length=255, blank=True, help_text="Nota del horario. Ej: Feriados cerrado")
    # SIN USO desde 2026-11-23: los locales al momento nunca toman pedidos cerrados y los de encargo
    # siempre los toman. Se dejó la columna para no migrar; se puede borrar en una limpieza futura.
    acepta_pedidos_fuera_de_horario = models.BooleanField(
        default=False, help_text="Si está desactivado, el bot no confirma pedidos con el local cerrado."
    )

    # Qué envía el bot cuando el cliente pide el menú
    class EnvioMenu(models.TextChoices):
        TEXTO = "texto", "Lista de texto (generada desde los productos)"
        IMAGENES = "imagenes", "Imágenes del menú"
        AMBOS = "ambos", "Imágenes y lista de texto"

    envio_menu = models.CharField(max_length=10, choices=EnvioMenu.choices, default=EnvioMenu.TEXTO)
    menu_al_saludar = models.BooleanField(
        default=True, help_text="En una conversación nueva, el bot saluda y envía el menú de inmediato."
    )

    # Bot
    bot_activo = models.BooleanField(default=True, help_text="Si se apaga, todos los mensajes van a atención humana.")
    instrucciones_bot = models.TextField(
        blank=True, default=instrucciones_por_defecto, help_text="Personalidad y estilo del bot."
    )
    reglas = models.TextField(
        blank=True,
        default=reglas_por_defecto,
        help_text="Reglas del local para el bot: zonas, promociones, políticas, etc.",
    )
    hace_delivery = models.BooleanField(default=True)
    costo_envio = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    pedido_minimo_delivery = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0"), help_text="Subtotal mínimo para delivery (0 = sin mínimo)."
    )
    moneda = models.CharField(max_length=8, default="CLP")
    # Si están vacíos, el bot no da tiempos (dice que lo consulta con el local)
    tiempo_retiro = models.CharField(max_length=60, blank=True, help_text="Ej: 20 a 30 minutos")
    tiempo_delivery = models.CharField(max_length=60, blank=True, help_text="Ej: 40 a 50 minutos")

    # Medios de pago. Los datos bancarios los envía el backend tal cual: la IA nunca los transcribe.
    acepta_efectivo = models.BooleanField(default=True)
    acepta_transferencia = models.BooleanField(default=True)
    acepta_tarjeta = models.BooleanField(default=True, help_text="Débito/crédito (POS al entregar o en el local)")
    # La máquina de tarjeta no viaja con el delivery: en delivery solo efectivo o transferencia
    tarjeta_solo_en_local = models.BooleanField(default=False, help_text="La máquina de tarjeta solo está en el local")
    datos_transferencia = models.TextField(
        blank=True, help_text="Se envían al cliente que paga por transferencia. Ej: nombre, RUT, banco, tipo y N° de cuenta, email."
    )

    # Al momento (comida rápida) o por encargo (tortas, pastelería): con fecha de entrega y anticipación mínima
    class TipoPedidos(models.TextChoices):
        AL_MOMENTO = "al_momento", "Al momento"
        ENCARGO = "encargo", "Por encargo"

    tipo_pedidos = models.CharField(max_length=12, choices=TipoPedidos.choices, default=TipoPedidos.AL_MOMENTO)
    dias_anticipacion = models.PositiveSmallIntegerField(
        default=2, help_text="Por encargo: días hábiles mínimos entre el pedido y la entrega (hábiles = días que abre el local)."
    )
    porcentaje_abono = models.PositiveSmallIntegerField(
        default=0, help_text="Por encargo: % del total que se transfiere para reservar (0 = sin abono)."
    )

    # El ticket siempre tiene 32 columnas; el ancho del papel solo cambia el tamaño de la letra al imprimir
    class AnchoPapel(models.IntegerChoices):
        MM58 = 58, "58 mm"
        MM80 = 80, "80 mm"

    ancho_papel = models.PositiveSmallIntegerField(choices=AnchoPapel.choices, default=AnchoPapel.MM80)

    usuarios = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="locales", blank=True)

    class Meta:
        verbose_name_plural = "locales"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    def save(self, *args, **kwargs):
        # Un token puesto en texto plano (conectar, crear_local, admin) se cifra antes de guardar
        self.whatsapp_access_token = cifrado.cifrar(self.whatsapp_access_token)
        super().save(*args, **kwargs)

    @property
    def token_whatsapp(self):
        """Token de WhatsApp propio del local, descifrado ("" si no tiene)."""
        return cifrado.descifrar(self.whatsapp_access_token)

    @property
    def whatsapp_conectado(self):
        """
        False mientras tenga el ID provisorio que pone crear_local ("pendiente-…"): todavía no hay número real.
        También False si el local se desconectó (desde su app o por Meta): enviar fallaría.
        """
        return (
            bool(self.whatsapp_phone_number_id)
            and not self.whatsapp_phone_number_id.startswith("pendiente-")
            and not self.whatsapp_desconexion
        )

    def horario_texto(self):
        """Ej: 'Lunes: cerrado · Martes a Domingo: 19:00 a 00:00'. Agrupa días seguidos iguales."""
        if not self.horario_semanal:
            return self.horario or ""
        grupos = []  # [(primer_dia, ultimo_dia, descripcion)]
        for dia in DIAS:
            d = self.horario_semanal.get(dia) or {}
            desc = f"{d.get('desde')} a {d.get('hasta')}" if d.get("abierto") else "cerrado"
            if grupos and grupos[-1][2] == desc:
                grupos[-1] = (grupos[-1][0], dia, desc)
            else:
                grupos.append((dia, dia, desc))
        partes = []
        for ini, fin, desc in grupos:
            dias = NOMBRES_DIAS[ini] if ini == fin else f"{NOMBRES_DIAS[ini]} a {NOMBRES_DIAS[fin]}"
            partes.append(f"{dias}: {desc}")
        texto = " · ".join(partes)
        return f"{texto} ({self.horario})" if self.horario else texto

    def esta_abierto(self, momento=None):
        """True/False según el horario semanal. Sin horario cargado se considera abierto."""
        from datetime import datetime, timedelta

        from django.utils import timezone

        if not self.horario_semanal:
            return True
        ahora = timezone.localtime(momento or timezone.now())
        hora = ahora.strftime("%H:%M")
        hoy = self.horario_semanal.get(DIAS[ahora.weekday()]) or {}
        ayer = self.horario_semanal.get(DIAS[(ahora - timedelta(days=1)).weekday()]) or {}

        if hoy.get("abierto"):
            desde, hasta = hoy["desde"], hoy["hasta"]
            if hasta > desde and desde <= hora < hasta:
                return True
            if hasta <= desde and hora >= desde:  # abre hoy y cierra después de medianoche
                return True
        # Turno de ayer que cruza la medianoche (ej. 19:00 a 02:00)
        if ayer.get("abierto") and ayer["hasta"] <= ayer["desde"] and hora < ayer["hasta"]:
            return True
        return False

    def abrio_entre(self, desde, hasta):
        """True si el local estuvo abierto en algún momento entre `desde` y `hasta` (revisa cada 5 min)."""
        from datetime import timedelta

        if self.esta_abierto(hasta):
            return True
        paso = timedelta(minutes=5)
        momento = desde
        limite = min(hasta, desde + timedelta(days=8))  # en 8 días ya pasó una semana completa de horario
        while momento < limite:
            if self.esta_abierto(momento):
                return True
            momento += paso
        return hasta > limite and any((self.horario_semanal.get(d) or {}).get("abierto") for d in DIAS)

    # --- Pedidos por encargo ---------------------------------------------------
    @property
    def es_encargo(self):
        return self.tipo_pedidos == self.TipoPedidos.ENCARGO

    def es_dia_habil(self, fecha):
        """Día hábil = el local abre ese día según su horario semanal (sin horario cargado, todos)."""
        if not self.horario_semanal:
            return True
        return bool((self.horario_semanal.get(DIAS[fecha.weekday()]) or {}).get("abierto"))

    def primera_fecha_encargo(self, hoy=None):
        """Primera fecha de entrega posible: hoy + `dias_anticipacion` días hábiles (siempre en un día hábil)."""
        from datetime import timedelta

        from django.utils import timezone

        fecha = hoy or timezone.localdate()
        if not any(self.es_dia_habil(fecha + timedelta(days=i)) for i in range(7)):
            return None  # el horario no tiene ningún día abierto
        contados = 0
        while contados < self.dias_anticipacion:
            fecha += timedelta(days=1)
            if self.es_dia_habil(fecha):
                contados += 1
        while not self.es_dia_habil(fecha):  # anticipación 0 y hoy cerrado
            fecha += timedelta(days=1)
        return fecha

    def horario_de(self, fecha):
        """(desde, hasta) como 'HH:MM' del día, o None si ese día cierra. Sin horario cargado: todo el día."""
        if not self.horario_semanal:
            return ("00:00", "23:59")
        dia = self.horario_semanal.get(DIAS[fecha.weekday()]) or {}
        return (dia["desde"], dia["hasta"]) if dia.get("abierto") else None

    def atiende_a_esa_hora(self, fecha, hora):
        """True si `hora` (datetime.time) cae dentro del horario de `fecha` (incluye turnos que pasan la medianoche)."""
        horario = self.horario_de(fecha)
        if horario is None:
            return False
        desde, hasta = horario
        h = hora.strftime("%H:%M")
        return desde <= h <= hasta if hasta > desde else (h >= desde or h <= hasta)

    def monto_abono(self, total):
        """Abono en pesos (redondeado). 0 si no es por encargo, no pide abono o no acepta transferencias."""
        if not (self.es_encargo and self.porcentaje_abono and self.acepta_transferencia):
            return Decimal("0")
        return (Decimal(total) * self.porcentaje_abono / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)

    def metodos_pago(self, tipo_entrega=None):
        """
        Medios de pago aceptados por el local, como lista de MetodoPago. Con `tipo_entrega="delivery"`,
        sin tarjeta si la máquina solo está en el local (tarjeta_solo_en_local).
        """
        aceptados = {
            MetodoPago.EFECTIVO: self.acepta_efectivo,
            MetodoPago.TRANSFERENCIA: self.acepta_transferencia,
            MetodoPago.TARJETA: self.acepta_tarjeta and not (tipo_entrega == "delivery" and self.tarjeta_solo_en_local),
        }
        return [metodo for metodo, acepta in aceptados.items() if acepta]

    def ciclo(self, hoy=None):
        """
        Ciclo de facturación actual del local: (inicio, renovación), fechas. Cada local se renueva el mismo
        día del mes en que empezó el servicio (si empezó un 31, en meses más cortos se renueva el último día).
        """
        from django.utils import timezone

        hoy = hoy or timezone.localdate()
        base = self.inicio_servicio or timezone.localdate(self.creado)
        if hoy < base:  # todavía no empieza: el primer ciclo parte en la fecha de inicio
            return base, _mismo_dia_del_mes(base, base.year, base.month + 1)
        inicio = _mismo_dia_del_mes(base, hoy.year, hoy.month)
        if inicio > hoy:
            inicio = _mismo_dia_del_mes(base, hoy.year, hoy.month - 1)
        return inicio, _mismo_dia_del_mes(base, inicio.year, inicio.month + 1)

    def uso_del_ciclo(self, hoy=None):
        """
        Uso del plan en el ciclo actual del local (ver ciclo()):
        - mensajes_bot: lo que escribieron los clientes y atendió el bot (pasó por la IA); es lo que limita
          el plan. Lo atendido por una persona no cuenta.
        - mensajes_clientes: todo lo que escribieron los clientes en el ciclo (informativo).
        Y lo de Meta, que va por MES CALENDARIO (su tramo gratis se reinicia el día 1, no en el ciclo del local):
        - respuestas_api: lo que salió por la API (bot + personas desde el panel); Meta regala 1.000 al mes
          por número y cobra el resto. Lo escrito desde la app del teléfono no cuenta (no pasa por la API).
          Es aproximado: un envío de N fotos del menú queda como un solo registro.
        """
        from django.utils import timezone

        hoy = hoy or timezone.localdate()
        inicio, renovacion = self.ciclo(hoy)
        del_ciclo = self.mensajes.filter(creado__gte=_inicio_del_dia(inicio), creado__lt=_inicio_del_dia(renovacion))
        mes_meta = hoy.replace(day=1)
        salientes = self.mensajes.filter(creado__gte=_inicio_del_dia(mes_meta), direccion="out", error_envio="")
        plan = PLANES[self.plan]
        respuestas_bot = salientes.filter(usuario__isnull=True, desde_telefono=False).count()
        respuestas_panel = salientes.filter(usuario__isnull=False).count()
        return {
            "plan": self.plan,
            "plan_nombre": plan["nombre"],
            "desde": inicio.isoformat(),
            "renovacion": renovacion.isoformat(),  # día en que se reinicia el contador (y se cobra el ciclo siguiente)
            # Día del mes en que se renueva (el de inicio; en meses más cortos cae el último día)
            "dia_renovacion": (self.inicio_servicio or timezone.localdate(self.creado)).day,
            "mensajes_bot": del_ciclo.filter(direccion="in", atendido_por_bot=True).count(),
            "mensajes_clientes": del_ciclo.filter(direccion="in").count(),
            "tope_plan": plan["mensajes_mes"],
            # Quién respondió en el mes calendario: el bot (IA), una persona desde el panel, o el dueño desde su teléfono
            "meta_desde": mes_meta.isoformat(),
            "respuestas_bot": respuestas_bot,
            "respuestas_panel": respuestas_panel,
            "respuestas_telefono": salientes.filter(desde_telefono=True).count(),
            "respuestas_api": respuestas_bot + respuestas_panel,
            "gratis_meta": META_RESPUESTAS_GRATIS_MES,
            "planes": [{"id": k, **v} for k, v in PLANES.items()],
        }


class Producto(TimeStampedModel):
    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="productos")
    nombre = models.CharField(max_length=120)
    descripcion = models.CharField(max_length=255, blank=True)
    categoria = models.CharField(max_length=60, blank=True)
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    disponible = models.BooleanField(default=True)
    orden = models.PositiveSmallIntegerField(default=0, help_text="Posición en el menú (menor = primero)")

    objects = LocalScopedQuerySet.as_manager()

    class Meta:
        ordering = ["orden", "id"]
        constraints = [models.UniqueConstraint(fields=["local", "nombre"], name="producto_unico_por_local")]
        indexes = [models.Index(fields=["local", "disponible"])]

    def __str__(self):
        return f"{self.nombre} ({formatear_precio(self.precio)})"


class Cliente(TimeStampedModel):
    """Un cliente pertenece a un único local: el mismo teléfono en dos locales son dos clientes."""

    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="clientes")
    # wa_id de WhatsApp. Puede faltar: si el cliente usa nombre de usuario y nunca interactuó con el
    # local, Meta no manda su número y solo queda whatsapp_user_id
    telefono = models.CharField(max_length=32, blank=True, help_text="wa_id de WhatsApp")
    # BSUID de Meta (user_id, hasta 128 caracteres + prefijo de país): Meta lo manda siempre
    whatsapp_user_id = models.CharField(max_length=160, blank=True, db_index=True)
    nombre = models.CharField(max_length=120, blank=True)
    direccion = models.CharField(max_length=255, blank=True)

    # Atención humana: el bot deriva cuando el cliente lo pide, reclama o pregunta algo que no sabe
    necesita_humano = models.BooleanField(default=False)
    motivo_atencion = models.CharField(max_length=255, blank=True)
    atencion_desde = models.DateTimeField(null=True, blank=True)
    # Mientras esté en el futuro, el bot no responde (una persona tiene la conversación)
    bot_pausado_hasta = models.DateTimeField(null=True, blank=True)
    # Cuándo se le mandó el aviso de privacidad (una sola vez, en la primera respuesta del bot; ver services)
    aviso_privacidad_en = models.DateTimeField(null=True, blank=True)
    # Mensajes entrantes posteriores a esta fecha cuentan como "no leídos" en el panel
    ultimo_leido = models.DateTimeField(null=True, blank=True)

    objects = LocalScopedQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["local", "telefono"], condition=~models.Q(telefono=""), name="cliente_unico_por_local"
            ),
            models.UniqueConstraint(
                fields=["local", "whatsapp_user_id"],
                condition=~models.Q(whatsapp_user_id=""),
                name="cliente_user_id_unico_por_local",
            ),
        ]

    @property
    def destino(self):
        """A dónde responderle por WhatsApp: su número o, si Meta no lo dio, su user_id (BSUID)."""
        return self.telefono or self.whatsapp_user_id

    def __str__(self):
        return self.nombre or self.telefono

    @property
    def bot_pausado(self):
        from django.utils import timezone

        return bool(self.bot_pausado_hasta and self.bot_pausado_hasta > timezone.now())

    def pedir_atencion(self, motivo, pausar_bot=False):
        """Marca la conversación para que una persona la atienda (aviso en el panel)."""
        from datetime import timedelta

        from django.utils import timezone

        ahora = timezone.now()
        # Si ya estaba pendiente, se conserva desde cuándo espera
        if not (self.necesita_humano and self.atencion_desde):
            self.atencion_desde = ahora
        self.necesita_humano = True
        self.motivo_atencion = motivo[:255]
        campos = ["necesita_humano", "motivo_atencion", "atencion_desde", "actualizado"]
        if pausar_bot:
            self.bot_pausado_hasta = ahora + timedelta(hours=settings.BOT_PAUSA_HORAS)
            campos.append("bot_pausado_hasta")
        self.save(update_fields=campos)


class Mensaje(models.Model):
    """Log de la conversación. Sirve de historial para la IA y de idempotencia del webhook."""

    class Direccion(models.TextChoices):
        ENTRANTE = "in", "Entrante"
        SALIENTE = "out", "Saliente"

    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="mensajes")
    cliente = models.ForeignKey(Cliente, on_delete=models.CASCADE, related_name="mensajes")
    class Tipo(models.TextChoices):
        TEXTO = "texto", "Texto"
        AUDIO = "audio", "Nota de voz"
        IMAGEN = "imagen", "Imagen"
        DOCUMENTO = "documento", "Documento"

    direccion = models.CharField(max_length=3, choices=Direccion.choices)
    tipo = models.CharField(max_length=10, choices=Tipo.choices, default=Tipo.TEXTO)
    # Para audios se guarda la transcripción de Gemini: así el historial de la IA sigue siendo texto
    texto = models.TextField()
    # Audio/foto/PDF original (no se sirve público: solo por la API autenticada)
    archivo = models.FileField(upload_to="mensajes/%Y/%m/", blank=True)
    mime_type = models.CharField(max_length=100, blank=True)
    # Saliente escrito por una persona desde el panel (null = lo escribió el bot)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    error_envio = models.CharField(max_length=255, blank=True)
    # Saliente que el dueño escribió en la app WhatsApp Business de su teléfono (coexistencia: llega como echo).
    # No pasa por la API: Meta no lo cobra y no lo escribió el bot
    desde_telefono = models.BooleanField(default=False)
    # Entrante que pasó por la IA (Gemini): es lo que consume el plan. Lo que atiende una persona
    # (bot pausado o apagado) o lo que no se pudo leer (stickers, archivos fallidos) no cuenta
    atendido_por_bot = models.BooleanField(default=False)
    # ID del mensaje de WhatsApp (wamid). Meta reintenta webhooks: esto evita procesar dos veces.
    wamid = models.CharField(max_length=128, unique=True, null=True, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    objects = LocalScopedQuerySet.as_manager()

    class Meta:
        ordering = ["creado"]
        indexes = [models.Index(fields=["local", "cliente", "creado"])]

    def __str__(self):
        return f"[{self.direccion}] {self.texto[:40]}"


class Orden(TimeStampedModel):
    # Flujo mínimo pensado para locales chicos: el pedido entra pendiente y se cierra en un clic.
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        RETIRADO = "retirado", "Retirado"
        ENVIADO = "enviado", "Enviado"
        CANCELADO = "cancelado", "Cancelado"

    ESTADOS_CERRADOS = (Estado.RETIRADO, Estado.ENVIADO, Estado.CANCELADO)

    class TipoEntrega(models.TextChoices):
        DELIVERY = "delivery", "Delivery"
        RETIRO = "retiro", "Retiro en local"

    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="ordenes")
    cliente = models.ForeignKey(Cliente, on_delete=models.PROTECT, related_name="ordenes")
    numero = models.PositiveIntegerField(help_text="Correlativo por local")
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.PENDIENTE)
    tipo_entrega = models.CharField(max_length=10, choices=TipoEntrega.choices, default=TipoEntrega.RETIRO)
    direccion_entrega = models.CharField(max_length=255, blank=True)
    metodo_pago = models.CharField(max_length=20, choices=MetodoPago.choices, blank=True)
    notas = models.TextField(blank=True)
    costo_envio = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    total = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    # Solo en locales por encargo: para qué día es y cuánto se pide transferir para reservar
    fecha_entrega = models.DateField(null=True, blank=True)
    # Hora a la que el cliente retira (o recibe): validada contra el horario del día
    hora_entrega = models.TimeField(null=True, blank=True)
    abono = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    impresa = models.BooleanField(default=False)
    cerrado = models.DateTimeField(null=True, blank=True, help_text="Cuándo se marcó retirado/enviado/cancelado")
    # Cuándo se le avisó al cliente "tu pedido está listo" (retiro) o "va en camino" (delivery), antes de cerrarlo
    avisado_en = models.DateTimeField(null=True, blank=True)
    mensaje_original = models.TextField(blank=True)
    respuesta_ia = models.JSONField(default=dict, blank=True, help_text="JSON crudo devuelto por Gemini (auditoría)")

    objects = LocalScopedQuerySet.as_manager()

    class Meta:
        ordering = ["-creado"]
        constraints = [models.UniqueConstraint(fields=["local", "numero"], name="numero_orden_unico_por_local")]
        indexes = [models.Index(fields=["local", "estado", "creado"])]
        verbose_name_plural = "órdenes"

    def __str__(self):
        return f"#{self.numero} - {self.local}"

    def clean(self):
        if self.cliente_id and self.local_id and self.cliente.local_id != self.local_id:
            raise ValidationError("El cliente no pertenece a este local.")

    @property
    def esta_cerrada(self):
        return self.estado in self.ESTADOS_CERRADOS

    def estado_de_cierre(self):
        """Estado que corresponde al cerrar normalmente según el tipo de entrega."""
        return self.Estado.ENVIADO if self.tipo_entrega == self.TipoEntrega.DELIVERY else self.Estado.RETIRADO

    @classmethod
    def siguiente_numero(cls, local):
        """Debe llamarse dentro de una transacción: bloquea el local para evitar números duplicados."""
        Local.objects.select_for_update().filter(pk=local.pk).first()
        ultimo = cls.objects.filter(local=local).aggregate(m=models.Max("numero"))["m"] or 0
        return ultimo + 1

    def recalcular_total(self, save=True):
        subtotal = sum((item.subtotal for item in self.items.all()), Decimal("0"))
        self.total = subtotal + self.costo_envio
        if save:
            self.save(update_fields=["total", "actualizado"])
        return self.total


class ItemOrden(models.Model):
    orden = models.ForeignKey(Orden, on_delete=models.CASCADE, related_name="items")
    # SET_NULL: si se borra el producto, la orden histórica conserva nombre y precio
    producto = models.ForeignKey(Producto, on_delete=models.SET_NULL, null=True, related_name="items_orden")
    nombre_producto = models.CharField(max_length=120)
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2)
    cantidad = models.PositiveIntegerField(default=1)
    notas = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "ítem de orden"
        verbose_name_plural = "ítems de orden"

    def __str__(self):
        return f"{self.cantidad} x {self.nombre_producto}"

    @property
    def subtotal(self):
        return self.precio_unitario * self.cantidad

    def clean(self):
        if self.producto_id and self.producto.local_id != self.orden.local_id:
            raise ValidationError("El producto no pertenece al local de la orden.")

    def save(self, *args, **kwargs):
        if self.producto_id and self.producto.local_id != self.orden.local_id:
            raise ValidationError("El producto no pertenece al local de la orden.")
        super().save(*args, **kwargs)


@transaction.atomic
def crear_orden(*, local, cliente, items, **campos):
    """
    Crea una orden con sus ítems de forma atómica.
    `items` es una lista de dicts: {"producto": Producto, "cantidad": int, "notas": str}.
    Los precios se toman SIEMPRE de la base de datos, nunca de la IA.
    """
    if cliente.local_id != local.pk or any(item["producto"].local_id != local.pk for item in items):
        raise ValidationError("Cliente o productos de otro local: violación de aislamiento entre tenants.")
    orden =Orden.objects.create(local=local, cliente=cliente, numero=Orden.siguiente_numero(local), **campos)
    ItemOrden.objects.bulk_create(
        [
            ItemOrden(
                orden=orden,
                producto=item["producto"],
                nombre_producto=item["producto"].nombre,
                precio_unitario=item["producto"].precio,
                cantidad=item["cantidad"],
                notas=item.get("notas", ""),
            )
            for item in items
        ]
    )
    orden.recalcular_total()
    return orden


def ruta_comprobante(instance, filename):
    return f"comprobantes/{instance.local_id}/{instance.creado_ruta}/{filename}"


class Comprobante(models.Model):
    """
    Comprobante de transferencia (foto o PDF) enviado por el cliente.
    Gemini solo LEE los datos visibles: no verifica que la transferencia exista.
    El archivo no se sirve públicamente: se accede por la API con autenticación.
    """

    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="comprobantes")
    cliente = models.ForeignKey(Cliente, on_delete=models.CASCADE, related_name="comprobantes")
    orden = models.ForeignKey(Orden, on_delete=models.SET_NULL, null=True, blank=True, related_name="comprobantes")
    archivo = models.FileField(upload_to=ruta_comprobante)
    mime_type = models.CharField(max_length=100)
    monto_detectado = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    fecha_detectada = models.CharField(max_length=60, blank=True)
    banco = models.CharField(max_length=120, blank=True)
    destinatario = models.CharField(max_length=255, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    objects = LocalScopedQuerySet.as_manager()

    class Meta:
        ordering = ["-creado"]

    def __str__(self):
        return f"Comprobante {self.monto_detectado or '?'} ({self.cliente})"

    @property
    def creado_ruta(self):
        from django.utils import timezone

        return (self.creado or timezone.now()).strftime("%Y/%m")

    @property
    def coincide_monto(self):
        """None si no hay orden o no se leyó el monto; True/False si coincide con el total (o con el abono)."""
        if self.orden_id is None or self.monto_detectado is None:
            return None
        return self.monto_detectado in (self.orden.total, self.orden.abono or self.orden.total)


class ImagenMenu(models.Model):
    """
    Foto de la carta del local, para enviarla por WhatsApp cuando el cliente pide el menú.
    Es solo para mostrar: los precios y totales salen siempre de los Productos.
    """

    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="imagenes_menu")
    archivo = models.FileField(upload_to="menus/%Y/%m/")
    mime_type = models.CharField(max_length=50)
    orden = models.PositiveSmallIntegerField(default=0)
    # Meta guarda los archivos subidos ~30 días: se reutiliza el id mientras siga vigente
    whatsapp_media_id = models.CharField(max_length=100, blank=True)
    whatsapp_subido = models.DateTimeField(null=True, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    objects = LocalScopedQuerySet.as_manager()

    class Meta:
        ordering = ["orden", "id"]
        verbose_name = "imagen del menú"
        verbose_name_plural = "imágenes del menú"

    def __str__(self):
        return f"Menú {self.local} #{self.pk}"


class EntradaCola(models.Model):
    """
    Mensaje entrante esperando que el bot lo procese (ver cola.py).
    Guardarlo antes de responder a Meta hace que un reinicio del servidor no pierda mensajes, y
    procesarlo por turno de conversación evita que mensajes seguidos del mismo cliente se pisen.
    """

    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        PROCESANDO = "procesando", "Procesando"
        HECHO = "hecho", "Hecho"
        ERROR = "error", "Error"

    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="cola")
    # Identifica la conversación: el user_id (BSUID) del cliente o, si no viene, su número
    contacto = models.CharField(max_length=160)
    # Meta reintenta webhooks: el wamid único hace que un reintento no se encole dos veces
    wamid = models.CharField(max_length=128, unique=True, null=True, blank=True)
    # WhatsApp: los campos de MensajeEntrante. Simulado: texto, nombre_perfil y datos del archivo
    datos = models.JSONField(default=dict)
    # Solo mensajes simulados: el archivo adjunto (los de WhatsApp se descargan de Meta al procesar)
    archivo = models.FileField(upload_to="cola/", blank=True)
    simulado = models.BooleanField(default=False)
    estado = models.CharField(max_length=12, choices=Estado.choices, default=Estado.PENDIENTE)
    intentos = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    resultado = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    creado = models.DateTimeField(auto_now_add=True)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(fields=["local", "contacto", "estado"], name="comandas_en_local_contacto_idx"),
            models.Index(fields=["estado", "creado"]),
        ]

    def __str__(self):
        return f"{self.local_id}/{self.contacto} #{self.pk} {self.estado}"


class TurnoConversacion(models.Model):
    """
    Candado por conversación: un solo proceso atiende a un cliente a la vez.
    `ocupado_hasta` vence solo, así un proceso que se cae no deja la conversación bloqueada.
    """

    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="+")
    contacto = models.CharField(max_length=160)  # igual que EntradaCola.contacto
    ocupado_hasta = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["local", "contacto"], name="turno_unico_por_conversacion")]


class ConsumoIA(models.Model):
    """
    Cada consulta a Gemini con sus tokens (lo que factura Google), para ver el costo real por local
    en la sección Administración. El costo en pesos se calcula al consultar, con GEMINI_PRECIOS_USD.
    """

    class Tipo(models.TextChoices):
        MENSAJE = "mensaje", "Mensaje de cliente"
        MENU = "menu", "Importar menú desde fotos"

    local = models.ForeignKey(Local, on_delete=models.CASCADE, related_name="consumos_ia")
    mensaje = models.ForeignKey(Mensaje, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    tipo = models.CharField(max_length=10, choices=Tipo.choices, default=Tipo.MENSAJE)
    modelo = models.CharField(max_length=64)
    tokens_entrada = models.PositiveIntegerField(default=0)
    tokens_salida = models.PositiveIntegerField(default=0)  # incluye los de "pensamiento", que Google cobra como salida
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["local", "creado"])]

    def __str__(self):
        return f"{self.local_id} {self.tipo} {self.modelo} {self.tokens_entrada}+{self.tokens_salida}"


class AceptacionLegal(models.Model):
    """
    Registro de que un local aceptó un documento legal (términos, contrato de encargo de datos) desde el panel.
    Es la evidencia del contrato electrónico (Ley 19.799): quién, cuándo, qué versión y desde dónde.
    No se edita ni se borra: una versión nueva del documento genera otra aceptación. Ver legal.py.
    """

    class Documento(models.TextChoices):
        TERMINOS = "terminos", "Términos del servicio"
        ENCARGO = "encargo", "Contrato de encargo de tratamiento de datos"

    local = models.ForeignKey(Local, on_delete=models.PROTECT, related_name="aceptaciones_legales")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    documento = models.CharField(max_length=10, choices=Documento.choices)
    version = models.CharField(max_length=40, help_text="Fecha de la versión aceptada")
    hash_texto = models.CharField(max_length=64, help_text="SHA-256 del texto que se mostró")
    # Quién contrata (lo declara quien acepta)
    razon_social = models.CharField(max_length=160)
    rut = models.CharField(max_length=12)
    representante = models.CharField(max_length=120)
    email = models.EmailField()
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-creado"]
        verbose_name = "aceptación legal"
        verbose_name_plural = "aceptaciones legales"

    def __str__(self):
        return f"{self.local} · {self.get_documento_display()} v{self.version} · {self.creado:%Y-%m-%d}"
