"""
MIGRACION-MEDIA-TEMPORAL: copia a R2 los archivos que quedaron en el disco (MEDIA_ROOT) antes de pasar la media a R2.
Es idempotente (omite lo que ya está en el bucket). Cuando el volumen esté vacío de pendientes, borrar este comando
y su llamada en start.sh.

    python manage.py subir_media_a_r2
"""

import mimetypes
from pathlib import Path

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Sube a R2 los archivos de MEDIA_ROOT que aún no están en el bucket"

    def handle(self, *args, **opts):
        if not (settings.R2_CONFIGURADO and settings.R2_BUCKET_MEDIA):
            self.stdout.write("R2 de media no configurado: nada que hacer.")
            return
        raiz = Path(settings.MEDIA_ROOT)
        if not raiz.is_dir():
            return
        subidos = omitidos = 0
        for ruta in sorted(p for p in raiz.rglob("*") if p.is_file()):
            nombre = ruta.relative_to(raiz).as_posix()
            if default_storage.exists(nombre):
                omitidos += 1
                continue
            with ruta.open("rb") as f:
                # file_overwrite=False evitaría pisar, pero aquí el nombre ya es el definitivo
                default_storage.bucket.upload_fileobj(
                    f, nombre, ExtraArgs={"ContentType": mimetypes.guess_type(nombre)[0] or "application/octet-stream"}
                )
            subidos += 1
        self.stdout.write(f"Media a R2: {subidos} subidos, {omitidos} ya estaban.")
