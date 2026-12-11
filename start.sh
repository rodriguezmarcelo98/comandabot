#!/bin/sh
# Arranque en Railway: migra, recoge estáticos, deja el worker de la cola en segundo plano y sirve con gunicorn.
set -e
python manage.py migrate --noinput
python manage.py collectstatic --noinput
# Crea el superusuario la primera vez si hay DJANGO_SUPERUSER_USERNAME/PASSWORD/EMAIL (si ya existe, no hace nada)
if [ -n "$DJANGO_SUPERUSER_USERNAME" ]; then python manage.py createsuperuser --noinput || true; fi
# CREAR-LOCAL-TEMPORAL (borrar este bloque y las variables CREAR_LOCAL_* cuando el local ya exista)
if [ -n "$CREAR_LOCAL_NOMBRE" ]; then
  python manage.py crear_local --nombre "$CREAR_LOCAL_NOMBRE" --usuario "$CREAR_LOCAL_USUARIO" \
    --password "$CREAR_LOCAL_PASSWORD" --phone-number-id "$CREAR_LOCAL_PHONE_NUMBER_ID" \
    --numero "$CREAR_LOCAL_NUMERO" || true
fi
# FIN CREAR-LOCAL-TEMPORAL
python manage.py procesar_cola &
exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-8010} --workers 2 --threads 4 --timeout 120 --access-logfile -
