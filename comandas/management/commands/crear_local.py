import secrets
from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from comandas.models import Local


class Command(BaseCommand):
    help = (
        "Da de alta un local nuevo con su usuario dueño. El local queda con la configuración por "
        "defecto (personalidad del bot, reglas, horario); el dueño la ajusta desde el panel."
    )

    def add_arguments(self, parser):
        parser.add_argument("--nombre", required=True, help="Nombre del local")
        parser.add_argument("--usuario", required=True, help="Usuario para entrar al panel")
        parser.add_argument("--email", default="")
        parser.add_argument("--password", help="Si se omite, se genera una aleatoria")
        parser.add_argument("--phone-number-id", help="Phone number ID de Meta (puede cargarse después en el admin)")
        parser.add_argument("--numero", default="", help="Número de WhatsApp visible, ej. +56912345678")
        parser.add_argument("--token", default="", help="Access token propio (si no, usa el del .env)")
        parser.add_argument(
            "--inicio",
            type=date.fromisoformat,
            help="Día en que empieza a pagar, AAAA-MM-DD (por defecto hoy): se renueva ese día de cada mes",
        )

    @transaction.atomic
    def handle(self, *args, **o):
        User = get_user_model()
        if User.objects.filter(username=o["usuario"]).exists():
            raise CommandError(f"El usuario '{o['usuario']}' ya existe.")

        slug = base = slugify(o["nombre"]) or "local"
        n = 2
        while Local.objects.filter(slug=slug).exists():
            slug, n = f"{base}-{n}", n + 1

        local = Local.objects.create(
            nombre=o["nombre"],
            slug=slug,
            # Placeholder único hasta conectar el número real (el webhook no lo va a rutear)
            whatsapp_phone_number_id=o["phone_number_id"] or f"pendiente-{slug}",
            whatsapp_numero=o["numero"],
            whatsapp_access_token=o["token"],
            inicio_servicio=o["inicio"] or timezone.localdate(),
        )
        password = o["password"] or secrets.token_urlsafe(9)
        # Usuario común (no staff): entra al panel, no al admin de Django
        user = User.objects.create_user(username=o["usuario"], email=o["email"], password=password)
        local.usuarios.add(user)

        self.stdout.write(self.style.SUCCESS(f"Local '{local.nombre}' creado (id={local.id}, slug={local.slug})"))
        self.stdout.write(f"  Inicio:     {local.inicio_servicio:%d/%m/%Y} (se renueva el día {local.inicio_servicio.day} de cada mes)")
        self.stdout.write(f"  Usuario:    {user.username}")
        self.stdout.write(f"  Contraseña: {password}")
        if not o["phone_number_id"]:
            self.stdout.write(self.style.WARNING("  WhatsApp sin conectar: carga el Phone Number ID en el admin."))
