#!/bin/sh
# Arranque en Railway: migra, recoge estáticos, deja el worker de la cola en segundo plano y sirve con gunicorn.
set -e
python manage.py migrate --noinput
python manage.py collectstatic --noinput
# Crea el superusuario la primera vez si hay DJANGO_SUPERUSER_USERNAME/PASSWORD/EMAIL (si ya existe, no hace nada)
if [ -n "$DJANGO_SUPERUSER_USERNAME" ]; then python manage.py createsuperuser --noinput || true; fi
python manage.py procesar_cola &
exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8010} --workers 2 --threads 4 --timeout 120 --access-logfile -
