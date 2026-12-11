"""
Retoma mensajes de la cola que quedaron sin procesar (p. ej. por un reinicio del servidor) y borra
las entradas viejas. El webhook ya procesa los mensajes al llegar: esto es la red de seguridad.

    python manage.py procesar_cola            # se queda corriendo (worker en producción)
    python manage.py procesar_cola --una-vez  # una pasada y termina (para cron)
"""

import time

from django.core.management.base import BaseCommand

from comandas import cola


class Command(BaseCommand):
    help = "Retoma mensajes pendientes de la cola y limpia las entradas viejas"

    def add_arguments(self, parser):
        parser.add_argument("--una-vez", action="store_true", help="Una pasada y termina")
        parser.add_argument("--intervalo", type=int, default=15, help="Segundos entre pasadas")

    def handle(self, *args, una_vez, intervalo, **opts):
        ultima_limpieza = 0.0
        while True:
            retomadas = cola.recuperar_abandonadas()
            if retomadas:
                self.stdout.write(f"Retomadas {retomadas} conversación(es) con mensajes pendientes")
            if time.monotonic() - ultima_limpieza > 3600:
                borradas = cola.limpiar_historial()
                if borradas:
                    self.stdout.write(f"Borradas {borradas} entradas viejas de la cola")
                ultima_limpieza = time.monotonic()
            if una_vez:
                return
            time.sleep(intervalo)
