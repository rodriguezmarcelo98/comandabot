#!/bin/sh
# Arranque en Railway: migra, recoge estáticos, deja el worker de la cola en segundo plano y sirve con gunicorn.
set -e
python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py procesar_cola &
exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8010} --workers 2 --threads 4 --timeout 120 --access-logfile -
