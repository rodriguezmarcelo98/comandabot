"""Cliente mínimo para WhatsApp Cloud API: parseo de webhooks, firma, descarga de medios y envío de mensajes."""

import hashlib
import hmac
import logging
from dataclasses import dataclass

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.facebook.com/{version}"

# Tipos de WhatsApp que se pasan a Gemini -> tipo interno de Mensaje
TIPOS_MEDIA = {"audio": "audio", "image": "imagen", "document": "documento"}
# Documentos aceptados: los comprobantes de los bancos suelen llegar como PDF o captura
MIME_DOCUMENTOS = ("application/pdf", "image/")


class MediaError(Exception):
    """No se pudo descargar el archivo adjunto de WhatsApp."""


@dataclass
class MensajeEntrante:
    phone_number_id: str  # identifica al Local
    telefono: str  # wa_id del cliente; "" si Meta no lo manda (cliente con nombre de usuario y sin interacción previa)
    wamid: str
    tipo: str  # tipo de WhatsApp: text, audio, image, document, ...
    texto: str | None  # cuerpo o caption
    nombre_perfil: str = ""
    media_id: str | None = None
    mime_type: str = ""
    user_id: str = ""  # BSUID de Meta: identifica al cliente aunque no venga su número
    enviado_en: int = 0  # hora en que el cliente lo escribió (segundos Unix, según Meta); 0 = no vino

    @property
    def contacto(self):
        """Identifica la conversación: el user_id si viene (Meta lo manda siempre desde 2026), si no, el número."""
        return self.user_id or self.telefono

    @property
    def destino(self):
        """A dónde responderle: el número si lo tenemos, si no, el user_id."""
        return self.telefono or self.user_id

    @property
    def soportado(self):
        if self.tipo == "document":
            return self.mime_type.startswith(MIME_DOCUMENTOS)
        return bool(self.texto) or self.tipo in TIPOS_MEDIA


@dataclass
class Adjunto:
    """Archivo descargado listo para enviar a Gemini."""

    datos: bytes
    mime_type: str
    tipo: str  # audio | imagen | documento
    nombre: str = "archivo"


def verificar_firma(body: bytes, header: str | None) -> bool:
    """Valida X-Hub-Signature-256 con el App Secret de Meta."""
    secret = settings.WHATSAPP_APP_SECRET
    if not secret:
        if settings.WHATSAPP_PERMITIR_SIN_FIRMA:
            logger.warning("WHATSAPP_APP_SECRET no configurado: no se verifica la firma del webhook (solo desarrollo).")
            return True
        logger.error("WHATSAPP_APP_SECRET no configurado: se rechaza el webhook (no se puede validar que venga de Meta).")
        return False
    if not header or not header.startswith("sha256="):
        return False
    esperado = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, header.removeprefix("sha256="))


def _segundos(valor) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return 0


def extraer_mensajes(payload: dict) -> list[MensajeEntrante]:
    """
    Extrae los mensajes de clientes de un webhook de WhatsApp.
    Ignora notificaciones de estado (sent/delivered/read).
    """
    mensajes = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            phone_number_id = value.get("metadata", {}).get("phone_number_id")
            # Sin número, el contacto se reconoce por user_id; sin nombre de perfil, vale el nombre de usuario
            contactos = {}
            for c in value.get("contacts", []):
                perfil = c.get("profile", {})
                datos = {"nombre": perfil.get("name") or perfil.get("username") or "", "user_id": c.get("user_id", "")}
                for clave in (c.get("wa_id"), c.get("user_id")):
                    if clave:
                        contactos[clave] = datos
            for msg in value.get("messages", []):
                tipo = msg.get("type")
                if tipo == "system":
                    continue  # avisos de Meta (cambio de número o de ID): ver extraer_cambios_de_id
                telefono = msg.get("from") or ""
                contacto = contactos.get(telefono) or contactos.get(msg.get("from_user_id")) or {}
                media = msg.get(tipo, {}) if tipo in TIPOS_MEDIA else {}
                mensajes.append(
                    MensajeEntrante(
                        phone_number_id=phone_number_id,
                        telefono=telefono,
                        wamid=msg.get("id"),
                        tipo=tipo,
                        texto=_texto_de(msg),
                        nombre_perfil=contacto.get("nombre", ""),
                        media_id=media.get("id"),
                        mime_type=media.get("mime_type", ""),
                        user_id=msg.get("from_user_id") or contacto.get("user_id", ""),
                        enviado_en=_segundos(msg.get("timestamp")),
                    )
                )
    return mensajes


@dataclass
class CambioDeId:
    """Aviso de Meta: el cliente cambió de número (user_changed_number) o se le regeneró el user_id (user_changed_user_id)."""

    phone_number_id: str
    tipo: str
    telefono_anterior: str
    telefono_nuevo: str
    user_id_anterior: str
    user_id_nuevo: str


def extraer_cambios_de_id(payload: dict) -> list[CambioDeId]:
    """
    Mensajes de sistema con cambios de identidad del cliente. Formato según la doc de Meta
    (business-scoped-user-ids): system.type, system.previous_user_id; el número nuevo en system.wa_id.
    """
    cambios = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            phone_number_id = value.get("metadata", {}).get("phone_number_id")
            for msg in value.get("messages", []):
                sistema = msg.get("system", {})
                if msg.get("type") != "system" or sistema.get("type") not in ("user_changed_number", "user_changed_user_id"):
                    continue
                cambios.append(
                    CambioDeId(
                        phone_number_id=phone_number_id,
                        tipo=sistema["type"],
                        telefono_anterior=msg.get("from") or "",
                        telefono_nuevo=sistema.get("wa_id") or sistema.get("new_wa_id") or "",
                        user_id_anterior=sistema.get("previous_user_id", ""),
                        user_id_nuevo=msg.get("from_user_id", ""),
                    )
                )
    return cambios


@dataclass
class EcoSaliente:
    """
    Mensaje que el dueño envió desde la app WhatsApp Business de su teléfono (o un dispositivo vinculado).
    Con coexistencia, Meta manda una copia por el webhook `smb_message_echoes`:
    https://developers.facebook.com/docs/whatsapp/cloud-api/webhooks/reference/smb_message_echoes
    """

    phone_number_id: str
    telefono: str  # número del cliente; Meta puede omitirlo (entonces vale user_id)
    user_id: str  # BSUID del cliente: Meta lo manda siempre
    wamid: str
    tipo: str  # text, image, video, document, revoke, edit
    texto: str  # cuerpo o caption ("" si no hay)
    original_wamid: str = ""  # revoke/edit: el mensaje que se borró o editó


def extraer_ecos(payload: dict) -> list[EcoSaliente]:
    """Extrae los echoes (mensajes enviados desde la app del teléfono) de un webhook."""
    ecos = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "smb_message_echoes":
                continue
            value = change.get("value", {})
            phone_number_id = value.get("metadata", {}).get("phone_number_id")
            # El número también puede venir en contacts; ahí se busca por user_id
            numeros = {c.get("user_id"): c.get("wa_id", "") for c in value.get("contacts", []) if c.get("user_id")}
            for eco in value.get("message_echoes", []):
                tipo = eco.get("type", "")
                original, texto = "", ""
                if tipo in ("revoke", "edit"):
                    detalle = eco.get(tipo, {})
                    original = detalle.get("original_message_id", "")
                    if tipo == "edit":
                        nuevo = detalle.get("message", {})
                        texto = _texto_de(nuevo) or nuevo.get("video", {}).get("caption") or ""
                else:
                    texto = _texto_de(eco) or eco.get("video", {}).get("caption") or ""
                user_id = eco.get("to_user_id", "")
                ecos.append(
                    EcoSaliente(
                        phone_number_id=phone_number_id,
                        telefono=eco.get("to") or numeros.get(user_id, ""),
                        user_id=user_id,
                        wamid=eco.get("id", ""),
                        tipo=tipo,
                        texto=texto,
                        original_wamid=original,
                    )
                )
    return ecos


def _texto_de(msg: dict) -> str | None:
    tipo = msg.get("type")
    if tipo == "text":
        return msg.get("text", {}).get("body")
    if tipo == "button":
        return msg.get("button", {}).get("text")
    if tipo == "interactive":
        interactive = msg.get("interactive", {})
        reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
        return reply.get("title")
    if tipo in ("image", "document"):
        return msg.get(tipo, {}).get("caption")  # texto opcional que acompaña la foto/PDF
    return None


def _token(local):
    return local.token_whatsapp or settings.WHATSAPP_ACCESS_TOKEN


def descargar_media(local, mensaje: MensajeEntrante) -> Adjunto:
    """
    Descarga un audio/imagen/PDF de WhatsApp. Meta no lo manda en el webhook:
    hay que pedir la URL con el media_id (vence en ~5 min) y bajarla con el token.
    """
    token = _token(local)
    headers = {"Authorization": f"Bearer {token}"}
    limite = settings.WHATSAPP_MAX_MEDIA_MB * 1024 * 1024
    try:
        info = requests.get(
            f"{GRAPH_BASE.format(version=settings.WHATSAPP_API_VERSION)}/{mensaje.media_id}",
            headers=headers,
            timeout=10,
        )
        info.raise_for_status()
        info = info.json()
        if int(info.get("file_size") or 0) > limite:
            raise MediaError(f"Archivo demasiado grande ({info.get('file_size')} bytes)")

        resp = requests.get(info["url"], headers=headers, timeout=30)
        resp.raise_for_status()
    except (requests.RequestException, KeyError, ValueError) as exc:
        raise MediaError(f"No se pudo descargar el media {mensaje.media_id}: {exc}") from exc
    if len(resp.content) > limite:
        raise MediaError("Archivo demasiado grande")

    # "audio/ogg; codecs=opus" -> "audio/ogg" (Gemini no acepta parámetros en el mime)
    mime = (info.get("mime_type") or mensaje.mime_type).split(";")[0].strip()
    extension = mime.split("/")[-1].replace("jpeg", "jpg")
    return Adjunto(datos=resp.content, mime_type=mime, tipo=TIPOS_MEDIA[mensaje.tipo], nombre=f"{mensaje.wamid}.{extension}")


def es_user_id(destino: str) -> bool:
    """Un número son solo dígitos; un user_id (BSUID) trae prefijo de país y letras, ej. CL.1234…"""
    return not destino.isdigit()


def normalizar_destinatario(telefono: str) -> str:
    """
    Argentina (549...) y México (521...) llegan en el webhook con un dígito extra
    que la API rechaza al enviar (error 131030 con números de prueba). Se quita.
    """
    if len(telefono) == 13 and telefono.startswith(("549", "521")):
        return telefono[:2] + telefono[3:]
    return telefono


@dataclass
class ResultadoEnvio:
    ok: bool
    wamid: str | None = None
    error: str = ""
    # WHATSAPP_SEND_REPLIES=false (desarrollo/tests): no es una falla, no se marca el mensaje como no enviado
    deshabilitado: bool = False

    def __bool__(self):
        return self.ok


# Errores de Meta frecuentes, explicados para quien atiende desde el panel
ERRORES_CONOCIDOS = {
    131047: "Pasaron más de 24 h desde el último mensaje del cliente: WhatsApp no permite escribirle hasta que vuelva a escribir.",
    131030: "El número no está en la lista de destinatarios permitidos (número de prueba de Meta).",
    131031: "La cuenta de WhatsApp Business está bloqueada por Meta: el mensaje no se entregó.",
    190: "El token de acceso de WhatsApp venció o es inválido.",
}


def describir_error(error: dict, por_defecto: str = "Error de WhatsApp") -> str:
    """Texto del error de Meta para mostrar en el panel (los frecuentes, explicados)."""
    detalle = ERRORES_CONOCIDOS.get(error.get("code")) or error.get("message") or error.get("title") or por_defecto
    return detalle[:255]


def extraer_fallas(payload: dict) -> list[tuple[str, str]]:
    """
    Avisos de estado `failed`: Meta aceptó el envío pero después no lo entregó (cuenta bloqueada,
    fuera de las 24 h, etc.). Devuelve [(wamid, motivo)]. Los demás estados (sent/delivered/read) se ignoran.
    """
    fallas = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for estado in change.get("value", {}).get("statuses", []):
                if estado.get("status") == "failed" and estado.get("id"):
                    error = (estado.get("errors") or [{}])[0]
                    fallas.append((estado["id"], describir_error(error)))
    return fallas


def enviar_texto(local, destino: str, texto: str) -> ResultadoEnvio:
    """Envía un texto desde el número del local a `destino` (número o user_id del cliente). No lanza excepciones."""
    return _enviar(local, destino, {"type": "text", "text": {"preview_url": False, "body": texto[:4096]}}, texto)


def enviar_imagen(local, destino: str, media_id: str, caption: str = "") -> ResultadoEnvio:
    """Envía una imagen ya subida a Meta (ver subir_media). No lanza excepciones."""
    imagen = {"id": media_id}
    if caption:
        imagen["caption"] = caption[:1024]
    return _enviar(local, destino, {"type": "image", "image": imagen}, f"[imagen {media_id}] {caption}")


def subir_media(local, datos: bytes, mime_type: str, nombre: str) -> str:
    """Sube un archivo a WhatsApp y devuelve su media_id (Meta lo conserva ~30 días)."""
    token = _token(local)
    url = f"{GRAPH_BASE.format(version=settings.WHATSAPP_API_VERSION)}/{local.whatsapp_phone_number_id}/media"
    try:
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            data={"messaging_product": "whatsapp", "type": mime_type},
            files={"file": (nombre, datos, mime_type)},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["id"]
    except (requests.RequestException, KeyError, ValueError) as exc:
        raise MediaError(f"No se pudo subir el archivo a WhatsApp: {exc}") from exc


def _enviar(local, destino: str, contenido: dict, descripcion: str) -> ResultadoEnvio:
    if not settings.WHATSAPP_SEND_REPLIES:
        logger.info("[envío deshabilitado] a %s: %s", destino, descripcion)
        return ResultadoEnvio(ok=False, error="Envío deshabilitado (WHATSAPP_SEND_REPLIES=false).", deshabilitado=True)
    if not local.whatsapp_conectado:
        # Local de prueba o recién creado: Meta rechazaría el envío con un error técnico. Igual que con el
        # envío desactivado, el mensaje queda solo en el chat del panel
        logger.info("[local sin WhatsApp conectado] %s a %s: %s", local.slug, destino, descripcion)
        return ResultadoEnvio(ok=False, error="El local todavía no tiene WhatsApp conectado.", deshabilitado=True)
    token = _token(local)
    if not token:
        logger.error("No hay access token de WhatsApp para el local %s", local.slug)
        return ResultadoEnvio(ok=False, error="El local no tiene token de WhatsApp configurado.")

    url = f"{GRAPH_BASE.format(version=settings.WHATSAPP_API_VERSION)}/{local.whatsapp_phone_number_id}/messages"
    # Sin número (cliente con nombre de usuario), Meta pide enviar al user_id en `recipient` en vez de `to`
    para = {"recipient": destino} if es_user_id(destino) else {"to": normalizar_destinatario(destino)}
    payload = {"messaging_product": "whatsapp", **para, **contenido}
    try:
        resp = requests.post(url, json=payload, headers={"Authorization": f"Bearer {token}"}, timeout=10)
    except requests.RequestException:
        logger.exception("Error de red enviando WhatsApp a %s", destino)
        return ResultadoEnvio(ok=False, error="Error de red al contactar a WhatsApp.")
    if resp.status_code >= 400:
        logger.error("WhatsApp API %s: %s", resp.status_code, resp.text[:500])
        try:
            error = resp.json().get("error", {})
        except ValueError:
            error = {}
        return ResultadoEnvio(ok=False, error=describir_error(error, f"Error {resp.status_code}"))
    try:
        wamid = resp.json()["messages"][0]["id"]
    except (ValueError, KeyError, IndexError):
        wamid = None
    return ResultadoEnvio(ok=True, wamid=wamid)
