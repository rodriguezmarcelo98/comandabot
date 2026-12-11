"""
Documentos legales que el local acepta en el panel antes de conectar su WhatsApp:
- Términos del servicio (/terminos/)
- Contrato de encargo de tratamiento de datos (/encargo-de-datos/), exigido por el art. 15 bis de la
  Ley 19.628 modificada por la Ley 21.719.

La VERSIÓN de cada documento es su fecha "actualizado" en sitio.py. Al cambiar el texto de un documento hay que
cambiar esa fecha: los locales verán de nuevo la pantalla para aceptar la versión nueva antes de seguir.
Cada aceptación guarda además el SHA-256 del texto mostrado, como evidencia de qué se aceptó exactamente.
"""

import hashlib
import re

from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import resolve, reverse

from .models import AceptacionLegal

DOCUMENTOS = {
    AceptacionLegal.Documento.TERMINOS: {"plantilla": "sitio/terminos.html", "url": "terminos"},
    AceptacionLegal.Documento.ENCARGO: {"plantilla": "sitio/encargo.html", "url": "encargo"},
}


def version(tipo) -> str:
    """Fecha "actualizado" con la que sitio.py publica el documento."""
    return resolve(reverse(DOCUMENTOS[tipo]["url"])).func.view_initkwargs["actualizado"]


def texto(tipo) -> str:
    """Texto del documento tal como se publica (sin etiquetas HTML), para calcular su huella."""
    ruta = reverse(DOCUMENTOS[tipo]["url"])
    html = render_to_string(DOCUMENTOS[tipo]["plantilla"], {"actualizado": version(tipo)}, request=RequestFactory().get(ruta))
    cuerpo = html.split('<article class="legal">', 1)[-1].split("</article>", 1)[0]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cuerpo)).strip()


def huella(tipo) -> str:
    return hashlib.sha256(texto(tipo).encode()).hexdigest()


def documentos_vigentes() -> list[dict]:
    return [
        {"tipo": tipo.value, "titulo": tipo.label, "version": version(tipo), "url": reverse(datos["url"])}
        for tipo, datos in DOCUMENTOS.items()
    ]


def pendientes(local) -> list[str]:
    """Documentos cuya versión vigente el local todavía no acepta."""
    return [
        tipo.value
        for tipo in DOCUMENTOS
        if not local.aceptaciones_legales.filter(documento=tipo, version=version(tipo)).exists()
    ]


def ip_de(request) -> str | None:
    # Detrás del proxy del hosting la IP real viene en X-Forwarded-For (la primera)
    reenviada = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (reenviada.split(",")[0].strip() or request.META.get("REMOTE_ADDR")) or None


def registrar(local, usuario, datos: dict, request) -> list[AceptacionLegal]:
    """Una aceptación por documento vigente, con los datos de quien contrata."""
    comunes = {
        "local": local, "usuario": usuario,
        "razon_social": datos["razon_social"], "rut": datos["rut"],
        "representante": datos["representante"], "email": datos["email"],
        "ip": ip_de(request), "user_agent": request.META.get("HTTP_USER_AGENT", "")[:255],
    }
    return [
        AceptacionLegal.objects.create(documento=tipo, version=version(tipo), hash_texto=huella(tipo), **comunes)
        for tipo in DOCUMENTOS
    ]


def normalizar_rut(rut: str) -> str | None:
    """'76.123.456-k' -> '76123456-K'. None si el dígito verificador no calza."""
    limpio = re.sub(r"[^0-9kK]", "", rut or "").upper()
    if len(limpio) < 2 or not limpio[:-1].isdigit():
        return None
    cuerpo, dv = limpio[:-1], limpio[-1]
    suma, factor = 0, 2
    for d in reversed(cuerpo):
        suma += int(d) * factor
        factor = 2 if factor == 7 else factor + 1
    esperado = {10: "K", 11: "0"}.get(11 - suma % 11, str(11 - suma % 11))
    return f"{int(cuerpo)}-{dv}" if dv == esperado else None
