"""
Respaldos de la base de datos en Cloudflare R2 (bucket privado R2_BUCKET_RESPALDOS).

Un respaldo es un JSON comprimido (dumpdata de Django): no depende de la versión de PostgreSQL ni de pg_dump.
Contiene datos de clientes y los tokens de WhatsApp CIFRADOS con TOKENS_CLAVE: sin esa clave los tokens no sirven.

Restaurar (en una base vacía, con la misma versión del código):
    python manage.py migrate
    python manage.py loaddata respaldo.json        # el .json.gz se descomprime antes: gunzip respaldo.json.gz
"""

import gzip
import io
import json
from datetime import timedelta

import boto3
from botocore.config import Config
from django.conf import settings
from django.core.management import call_command
from django.utils import timezone

PREFIJO = "respaldos/"
# Se regeneran con migrate / se pierden sin consecuencias
EXCLUIR = ["contenttypes", "auth.permission", "sessions", "admin.logentry"]


def configurado():
    return bool(settings.R2_CONFIGURADO and settings.R2_BUCKET_RESPALDOS)


def cliente_r2():
    return boto3.client(
        "s3",
        endpoint_url=settings.R2_ENDPOINT_URL,
        aws_access_key_id=settings.R2_ACCESS_KEY_ID,
        aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
        region_name="auto",
        config=Config(signature_version="s3v4", retries={"max_attempts": 5, "mode": "standard"}),
    )


def volcar_base():
    """La base completa como JSON comprimido (bytes)."""
    salida = io.StringIO()
    call_command("dumpdata", *[f"--exclude={e}" for e in EXCLUIR], "--indent=0", stdout=salida)
    json.loads(salida.getvalue())  # si el volcado quedó cortado o roto, falla aquí y NO se sube
    return gzip.compress(salida.getvalue().encode("utf-8"))


def _claves(cliente):
    """Todas las claves de respaldos que hay en el bucket."""
    claves, token = [], None
    while True:
        kw = {"Bucket": settings.R2_BUCKET_RESPALDOS, "Prefix": PREFIJO}
        if token:
            kw["ContinuationToken"] = token
        r = cliente.list_objects_v2(**kw)
        claves += [o["Key"] for o in r.get("Contents", [])]
        if not r.get("IsTruncated"):
            return claves
        token = r["NextContinuationToken"]


def hay_respaldo_de_hoy(cliente, ahora=None):
    hoy = timezone.localtime(ahora or timezone.now()).strftime("%Y-%m-%d")
    return any(k.startswith(f"{PREFIJO}{hoy}") for k in _claves(cliente))


def respaldar(cliente=None, ahora=None):
    """Sube un respaldo nuevo y borra los de más de RESPALDOS_DIAS días. Devuelve la clave subida."""
    cliente = cliente or cliente_r2()
    ahora = timezone.localtime(ahora or timezone.now())
    clave = f"{PREFIJO}{ahora:%Y-%m-%d_%H%M}.json.gz"
    cliente.put_object(Bucket=settings.R2_BUCKET_RESPALDOS, Key=clave, Body=volcar_base(), ContentType="application/gzip")
    limite = (ahora - timedelta(days=settings.RESPALDOS_DIAS)).strftime("%Y-%m-%d")
    for k in _claves(cliente):
        # El nombre empieza con la fecha: comparar texto basta. Nunca se borra el recién subido.
        if k != clave and k[len(PREFIJO):len(PREFIJO) + 10] < limite:
            cliente.delete_object(Bucket=settings.R2_BUCKET_RESPALDOS, Key=k)
    return clave
