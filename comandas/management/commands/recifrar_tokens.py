"""Cifra los tokens de WhatsApp que estén en texto plano y re-cifra el resto con la primera clave de TOKENS_CLAVE."""

from django.core.management.base import BaseCommand

from comandas import cifrado
from comandas.models import Local


class Command(BaseCommand):
    help = "Cifra/re-cifra los tokens de WhatsApp de los locales (después de cambiar TOKENS_CLAVE)."

    def handle(self, *args, **options):
        n = 0
        for local in Local.objects.exclude(whatsapp_access_token=""):
            nuevo = cifrado.recifrar(local.whatsapp_access_token)
            if nuevo != local.whatsapp_access_token:
                Local.objects.filter(pk=local.pk).update(whatsapp_access_token=nuevo)
                n += 1
        self.stdout.write(self.style.SUCCESS(f"{n} token(s) cifrados con la clave actual."))
