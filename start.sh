#!/bin/sh
# Arranque en Railway: migra, recoge estáticos, deja el worker y los respaldos en segundo plano y sirve con gunicorn.
set -e
python manage.py migrate --noinput
python manage.py collectstatic --noinput
# Crea el superusuario la primera vez si hay DJANGO_SUPERUSER_USERNAME/PASSWORD/EMAIL (si ya existe, no hace nada)
if [ -n "$DJANGO_SUPERUSER_USERNAME" ]; then python manage.py createsuperuser --noinput || true; fi
# MIGRACION-MEDIA-TEMPORAL: pasa a R2 lo que quedó en el volumen (idempotente; no frena el arranque si falla)
python manage.py subir_media_a_r2 || echo "subir_media_a_r2 falló (se reintenta en el próximo arranque)"
# FIN MIGRACION-MEDIA-TEMPORAL

# Worker de la cola: si termina o se cae, se vuelve a levantar (Railway solo vigila el proceso principal)
(
  while true; do
    python manage.py procesar_cola || echo "procesar_cola terminó con error; reinicio en 5 s"
    sleep 5
  done
) &

# Respaldo diario de la base en R2: cada hora mira si hoy ya hay uno (así un redespliegue no se salta el día)
(
  sleep 90
  while true; do
    python manage.py respaldar_bd --si-toca || echo "respaldar_bd falló; reintento en 1 h"
    sleep 3600
  done
) &

exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8010} --workers 2 --threads 4 --timeout 120 --access-logfile -
