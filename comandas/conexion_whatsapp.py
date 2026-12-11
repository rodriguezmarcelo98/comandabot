"""
"Conectar WhatsApp": el dueño conecta el número de SU local con el registro insertado de Meta
(Embedded Signup, v5) desde el panel. Referencia completa (requisitos, coexistencia, webhooks):
https://claude.ai/artifact/NGZFKQium4uQXyBe73o72m

Flujo:
1. El navegador abre el popup de Meta (FB.login con WHATSAPP_ES_CONFIG_ID) y recibe un código + los IDs
   del número, la cuenta (WABA) y el portafolio. Ver frontend/src/components/config/ConectarWhatsApp.jsx.
2. `conectar()` cambia el código por el token del local (vence en 5 min), suscribe la app a la cuenta
   para recibir sus webhooks y, según el tipo de número:
   - coexistencia (sigue en la app WhatsApp Business): pide sincronizar contactos e historial. Meta deja
     hacerlo UNA sola vez y dentro de 24 h; si no, el local debe desconectarse y repetir todo.
   - número solo API: lo registra con un PIN de 6 dígitos (verificación en dos pasos).
3. Si el local se desconecta (desde su app o Meta lo saca), llega `account_update` y el local queda
   marcado como desconectado: los mensajes del panel dejan de salir por WhatsApp.
"""

import logging
import secrets

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Local
from .whatsapp import GRAPH_BASE, describir_error

logger = logging.getLogger(__name__)

TIMEOUT = 15
# Eventos de account_update que dejan al local sin conexión / la devuelven
EVENTOS_DESCONEXION = {"PARTNER_REMOVED", "ACCOUNT_OFFBOARDED"}
EVENTOS_RECONEXION = {"ACCOUNT_RECONNECTED"}


class ConexionError(Exception):
    """Falla al conectar; el mensaje se muestra tal cual al dueño en el panel."""


def _url(ruta: str) -> str:
    return f"{GRAPH_BASE.format(version=settings.WHATSAPP_API_VERSION)}/{ruta}"


def _llamar(metodo: str, ruta: str, token: str | None = None, que: str = "", **kwargs) -> dict:
    """Llama a la Graph API y devuelve el JSON; ante error lanza ConexionError con un texto legible."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        resp = requests.request(metodo, _url(ruta), headers=headers, timeout=TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        logger.exception("Error de red con Meta (%s)", que)
        raise ConexionError(f"No se pudo contactar a Meta ({que}). Intenta de nuevo.") from exc
    try:
        datos = resp.json()
    except ValueError:
        datos = {}
    if resp.status_code >= 400:
        logger.error("Meta respondió %s al %s: %s", resp.status_code, que, resp.text[:500])
        raise ConexionError(f"Meta rechazó el paso «{que}»: {describir_error(datos.get('error', {}), f'error {resp.status_code}')}")
    return datos


def intercambiar_codigo(code: str) -> str:
    """El código del popup por el token del local (business token). Solo servidor a servidor: lleva el app secret."""
    if not settings.WHATSAPP_APP_SECRET:
        raise ConexionError("Falta WHATSAPP_APP_SECRET en el servidor.")
    datos = _llamar(
        "GET", "oauth/access_token", que="obtener el permiso",
        params={"client_id": settings.WHATSAPP_APP_ID, "client_secret": settings.WHATSAPP_APP_SECRET, "code": code},
    )
    token = datos.get("access_token")
    if not token:
        raise ConexionError("Meta no entregó el permiso de acceso. Vuelve a intentarlo.")
    return token


def consultar_numero(phone_number_id: str, token: str) -> dict:
    """Número visible, nombre verificado y si está en la app WhatsApp Business. Vacío si falla (no es crítico)."""
    try:
        return _llamar(
            "GET", phone_number_id, token, que="consultar el número",
            params={"fields": "display_phone_number,verified_name,is_on_biz_app,platform_type"},
        )
    except ConexionError:
        return {}


def sincronizar(phone_number_id: str, token: str, tipo: str) -> str:
    """Pide a Meta mandar contactos (smb_app_state_sync) o historial (history) por webhook. "" si OK, o el error."""
    try:
        _llamar(
            "POST", f"{phone_number_id}/smb_app_data", token, que=f"sincronizar {tipo}",
            json={"messaging_product": "whatsapp", "sync_type": tipo},
        )
        return ""
    except ConexionError as exc:
        return str(exc)


def conectar(local: Local, *, code: str, phone_number_id: str, waba_id: str, business_id: str = "", coexistencia: bool) -> dict:
    """Deja al local con su número propio. Devuelve un resumen para el panel; lanza ConexionError si no se pudo."""
    if Local.objects.filter(whatsapp_phone_number_id=phone_number_id).exclude(pk=local.pk).exists():
        raise ConexionError("Ese número de WhatsApp ya está conectado a otro local. Escríbenos a soporte.")

    token = intercambiar_codigo(code)
    # Sin esta suscripción, los mensajes de los clientes del local no llegan al webhook
    _llamar("POST", f"{waba_id}/subscribed_apps", token, que="recibir los mensajes")

    info = consultar_numero(phone_number_id, token)
    if "is_on_biz_app" in info:
        coexistencia = bool(info["is_on_biz_app"])

    pin = ""
    if not coexistencia:
        # Número solo API: hay que registrarlo. Con coexistencia NO (ya está registrado en la app)
        pin = f"{secrets.randbelow(10**6):06d}"
        _llamar("POST", f"{phone_number_id}/register", token, que="activar el número",
                json={"messaging_product": "whatsapp", "pin": pin})

    with transaction.atomic():
        local.whatsapp_phone_number_id = phone_number_id
        local.whatsapp_waba_id = waba_id
        local.whatsapp_business_id = business_id
        local.whatsapp_access_token = token
        local.whatsapp_coexistencia = coexistencia
        local.whatsapp_pin = pin
        local.whatsapp_conectado_en = timezone.now()
        local.whatsapp_desconexion = ""
        if info.get("display_phone_number"):
            local.whatsapp_numero = info["display_phone_number"]
        local.save()
    logger.info("Local %s conectó WhatsApp (phone_number_id=%s, coexistencia=%s)", local.slug, phone_number_id, coexistencia)

    errores_sync = {}
    if coexistencia:
        # Una sola vez y dentro de 24 h: se hace de inmediato. Los datos llegan después por webhook
        errores_sync = {
            "contactos": sincronizar(phone_number_id, token, "smb_app_state_sync"),
            "historial": sincronizar(phone_number_id, token, "history"),
        }
        for tipo, error in errores_sync.items():
            if error:
                logger.error("Local %s: falló sincronizar %s: %s", local.slug, tipo, error)

    return {
        "numero": local.whatsapp_numero,
        "nombre_verificado": info.get("verified_name", ""),
        "coexistencia": coexistencia,
        "errores_sincronizacion": {k: v for k, v in errores_sync.items() if v},
    }


def extraer_avisos_de_cuenta(payload: dict) -> list[tuple[str, str, str]]:
    """Webhooks `account_update` de conexión: [(waba_id, evento, motivo)]."""
    avisos = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "account_update":
                continue
            value = change.get("value", {})
            evento = value.get("event", "")
            if evento not in EVENTOS_DESCONEXION | EVENTOS_RECONEXION:
                continue
            # El formato exacto se confirmará con la primera conexión real: se deja en el log
            logger.info("account_update %s: %s", evento, value)
            waba_id = (value.get("waba_info") or {}).get("waba_id") or entry.get("id") or ""
            motivo = (value.get("disconnection_info") or {}).get("reason") or evento
            if waba_id:
                avisos.append((str(waba_id), evento, motivo))
    return avisos


def aplicar_aviso_de_cuenta(waba_id: str, evento: str, motivo: str) -> int:
    """Marca como desconectados (o reconectados) los locales de esa cuenta. Devuelve cuántos cambió."""
    locales = Local.objects.filter(whatsapp_waba_id=waba_id)
    if evento in EVENTOS_DESCONEXION:
        n = locales.update(whatsapp_desconexion=motivo[:120])
        logger.warning("WABA %s desconectada (%s): %s local(es)", waba_id, motivo, n)
    else:
        n = locales.update(whatsapp_desconexion="")
        logger.info("WABA %s reconectada: %s local(es)", waba_id, n)
    return n
