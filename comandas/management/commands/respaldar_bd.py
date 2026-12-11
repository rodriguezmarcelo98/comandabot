"""
Respalda la base en Cloudflare R2 (ver comandas/respaldos.py).

    python manage.py respaldar_bd              # respalda ahora
    python manage.py respaldar_bd --si-toca    # solo si hoy todavía no hay respaldo (lo usa start.sh cada hora)
"""

from django.core.management.base import BaseCommand, CommandError

from comandas import respaldos


class Command(BaseCommand):
    help = "Sube un respaldo de la base a Cloudflare R2 y borra los antiguos"

    def add_arguments(self, parser):
        parser.add_argument("--si-toca", action="store_true", help="Solo si hoy aún no hay respaldo")

    def handle(self, *args, si_toca, **opts):
        if not respaldos.configurado():
            if si_toca:
                self.stdout.write("Respaldos desactivados (faltan variables R2_*).")
                return
            raise CommandError("Faltan R2_ENDPOINT_URL, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY o R2_BUCKET_RESPALDOS.")
        cliente = respaldos.cliente_r2()
        if si_toca and respaldos.hay_respaldo_de_hoy(cliente):
            return
        self.stdout.write(f"Respaldo subido: {respaldos.respaldar(cliente)}")
