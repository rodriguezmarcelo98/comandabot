"""
Echoes de coexistencia: mensajes que el dueño escribe desde la app WhatsApp Business de su teléfono.

Meta manda una copia por el webhook `smb_message_echoes` (solo en números conectados con coexistencia).
Se registran en la conversación y cuentan como que una persona tomó el chat, igual que responder
desde el panel: el bot se pausa y el aviso de atención queda resuelto. No pasan por la API, así
que Meta no los cobra (no cuentan en el uso del mes).
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Cliente, Local, Mensaje
from .services import obtener_cliente
from .whatsapp import CambioDeId, EcoSaliente

logger = logging.getLogger(__name__)

PREFIJO_TIPO = {"image": "📷 (foto)", "video": "🎬 (video)", "document": "📄 (documento)"}
TEXTO_ELIMINADO = "🚫 (mensaje eliminado desde el teléfono)"


def registrar_eco(eco: EcoSaliente):
    """Registra un echo. Devuelve el Mensaje creado o editado, o None si se ignoró."""
    local = Local.objects.filter(whatsapp_phone_number_id=eco.phone_number_id, activo=True).first()
    if local is None:
        logger.warning("Echo para phone_number_id desconocido o inactivo: %s", eco.phone_number_id)
        return None

    if eco.tipo in ("revoke", "edit"):
        return _corregir(local, eco)

    if Mensaje.objects.filter(wamid=eco.wamid).exists():
        return None  # reintento de Meta, o un mensaje que ya registramos al enviarlo por la API

    cliente = _buscar_cliente(local, eco)
    if cliente is None:
        logger.warning("Echo %s sin cliente identificable (sin número ni user_id conocido)", eco.wamid)
        return None

    texto = " ".join(filter(None, [PREFIJO_TIPO.get(eco.tipo), eco.texto])) or f"({eco.tipo})"
    try:
        mensaje = Mensaje.objects.create(
            local=local,
            cliente=cliente,
            direccion=Mensaje.Direccion.SALIENTE,
            texto=texto,
            wamid=eco.wamid,
            desde_telefono=True,
        )
    except IntegrityError:
        return None  # el mismo echo llegó dos veces a la vez

    # Una persona respondió: igual que responder desde el panel
    ahora = timezone.now()
    cliente.necesita_humano = False
    cliente.bot_pausado_hasta = ahora + timedelta(hours=settings.BOT_PAUSA_HORAS)
    cliente.ultimo_leido = ahora
    cliente.save(update_fields=["necesita_humano", "bot_pausado_hasta", "ultimo_leido", "actualizado"])
    return mensaje


def _buscar_cliente(local, eco):
    """Por user_id o número (ver obtener_cliente); lo crea si el dueño le escribe primero a alguien nuevo."""
    if not (eco.telefono or eco.user_id):
        return None
    return obtener_cliente(local, eco.telefono, eco.user_id)


def _corregir(local, eco):
    """El dueño borró o editó un mensaje desde el teléfono: se refleja en el panel."""
    mensaje = Mensaje.objects.filter(local=local, wamid=eco.original_wamid).first()
    if mensaje is None:
        return None
    if eco.tipo == "revoke":
        mensaje.texto = TEXTO_ELIMINADO
    else:
        mensaje.texto = f"{eco.texto} (editado)" if eco.texto else mensaje.texto
    mensaje.save(update_fields=["texto"])
    return mensaje


def aplicar_cambio_de_id(cambio: CambioDeId):
    """
    Meta avisa que el cliente cambió de número o que su user_id se regeneró: se actualiza el mismo
    cliente para no partir su historial en dos. Devuelve el Cliente actualizado o None.
    """
    local = Local.objects.filter(whatsapp_phone_number_id=cambio.phone_number_id, activo=True).first()
    if local is None:
        return None
    cliente = None
    if cambio.user_id_anterior:
        cliente = Cliente.objects.filter(local=local, whatsapp_user_id=cambio.user_id_anterior).first()
    if cliente is None and cambio.telefono_anterior:
        cliente = Cliente.objects.filter(local=local, telefono=cambio.telefono_anterior).first()
    if cliente is None:
        return None
    if cambio.tipo == "user_changed_number" and cambio.telefono_nuevo:
        cliente.telefono = cambio.telefono_nuevo
    if cambio.user_id_nuevo:
        cliente.whatsapp_user_id = cambio.user_id_nuevo
    try:
        with transaction.atomic():
            cliente.save(update_fields=["telefono", "whatsapp_user_id", "actualizado"])
    except IntegrityError:
        logger.warning("Cambio de ID de %s no aplicado: el dato nuevo ya es de otro cliente del local", cliente.pk)
        return None
    logger.info("Cliente %s actualizado por %s", cliente.pk, cambio.tipo)
    return cliente
