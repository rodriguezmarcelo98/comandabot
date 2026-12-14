"""
Cola de mensajes entrantes.

El webhook (y el chat de prueba) solo GUARDAN el mensaje en EntradaCola y responden al tiro;
después se procesa así:
  - Un mensaje a la vez por conversación (local + teléfono), en orden de llegada: si el cliente
    manda "hola", "quiero 2 empanadas" y "y una bebida" seguidos, el segundo se procesa cuando el
    primero ya respondió, viendo su historial completo.
  - Distintas conversaciones se procesan en paralelo.
  - Si el servidor se reinicia a mitad de camino, el mensaje sigue en la base y se retoma:
    lo recoge el siguiente webhook que llegue o el comando `python manage.py procesar_cola`.

El "turno" de cada conversación es una fila en TurnoConversacion que se toma con un UPDATE
condicional (atómico en SQLite y PostgreSQL) y vence solo, por si el proceso que la tenía se cae.
"""

import logging
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django import db
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from . import whatsapp
from .models import EntradaCola, Local, Mensaje, TurnoConversacion
from .services import (
    RESPUESTA_MEDIA_FALLIDA,
    RESPUESTA_NO_SOPORTADO,
    enviar_imagenes_menu,
    obtener_cliente,
    procesar_mensaje_entrante,
)

logger = logging.getLogger(__name__)


FINALES = (EntradaCola.Estado.HECHO, EntradaCola.Estado.ERROR)
# Una entrada pendiente con más de esto sin que nadie la tome se considera abandonada
ABANDONADA_SEGUNDOS = 30


# ---------------------------------------------------------------------------
# Encolar
# ---------------------------------------------------------------------------


def encolar_whatsapp(mensaje: whatsapp.MensajeEntrante):
    """Guarda un mensaje del webhook. Devuelve la entrada, o None si es de un local desconocido o un reintento de Meta."""
    local = Local.objects.filter(whatsapp_phone_number_id=mensaje.phone_number_id, activo=True).first()
    if local is None:
        logger.warning("Mensaje para phone_number_id desconocido o inactivo: %s", mensaje.phone_number_id)
        return None
    try:
        entrada, creada = EntradaCola.objects.get_or_create(
            wamid=mensaje.wamid, defaults={"local": local, "contacto": mensaje.contacto, "datos": asdict(mensaje)}
        )
    except IntegrityError:  # el mismo reintento llegó dos veces a la vez
        return None
    if not creada:
        logger.info("Mensaje %s ya estaba en la cola (reintento de Meta).", mensaje.wamid)
        return None
    return entrada


def encolar_simulado(local, telefono, texto, nombre_perfil="", adjunto=None):
    """Mensaje del chat de prueba del panel: mismo camino que WhatsApp, pero sin enviar nada a Meta."""
    datos = {"texto": texto, "nombre_perfil": nombre_perfil}
    if adjunto:
        datos.update(mime_type=adjunto.mime_type, tipo=adjunto.tipo, nombre=adjunto.nombre)
    # ID propio (como el wamid de WhatsApp): permite reintentar sin duplicar el mensaje
    entrada = EntradaCola.objects.create(
        local=local, contacto=telefono, simulado=True, datos=datos, wamid=f"sim.{uuid.uuid4().hex}"
    )
    if adjunto:
        entrada.archivo.save(adjunto.nombre, ContentFile(adjunto.datos), save=True)
    return entrada


def lanzar(entradas):
    """Procesa las conversaciones de estas entradas: en un hilo (producción) o en línea (tests)."""
    conversaciones = list(dict.fromkeys((e.local_id, e.contacto) for e in entradas if e))
    if not conversaciones:
        return
    if settings.WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO:
        threading.Thread(target=_en_hilo, args=(conversaciones,), daemon=True).start()
    else:
        for local_id, contacto in conversaciones:
            procesar_conversacion(local_id, contacto)


def _en_hilo(conversaciones):
    try:
        for local_id, contacto in conversaciones:
            procesar_conversacion(local_id, contacto)
        recuperar_abandonadas()  # de paso, retoma lo que haya dejado un reinicio
    except Exception:
        logger.exception("Error en el hilo de la cola")
    finally:
        db.connection.close()  # el hilo abre su propia conexión


def esperar(entrada, timeout):
    """Espera a que la entrada termine (para el chat de prueba, que muestra el resultado)."""
    limite = time.monotonic() + timeout
    while True:
        entrada.refresh_from_db()
        if entrada.estado in FINALES or time.monotonic() >= limite:
            return entrada
        time.sleep(0.3)


# ---------------------------------------------------------------------------
# Procesar
# ---------------------------------------------------------------------------


def procesar_conversacion(local_id, contacto):
    """Procesa en orden los mensajes pendientes de una conversación, si nadie más la está atendiendo."""
    while True:
        turno = _tomar_turno(local_id, contacto)
        if turno is None:
            return  # otro proceso la tiene y procesará también lo nuevo
        try:
            _reanudar_interrumpidas(local_id, contacto)
            while _pendientes(local_id, contacto).exists():
                _renovar_turno(turno)
                _esperar_que_termine_de_escribir(local_id, contacto, turno)
                _ejecutar(_armar_lote(local_id, contacto))
        finally:
            TurnoConversacion.objects.filter(pk=turno.pk).update(ocupado_hasta=None)
        # Algo pudo llegar justo entre la última consulta y soltar el turno: si es así, otra vuelta
        if not _pendientes(local_id, contacto).exists():
            return


def _esperar_que_termine_de_escribir(local_id, contacto, turno):
    """
    Espera COLA_ESPERA_SEGUNDOS desde el ÚLTIMO mensaje del cliente: si sigue escribiendo, la espera se
    alarga, y luego sus mensajes seguidos se responden juntos (una consulta a la IA, una respuesta).
    Solo con procesamiento en segundo plano: en línea (tests, sin hilos) no se espera.
    """
    espera = settings.COLA_ESPERA_SEGUNDOS if settings.WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO else 0
    while espera > 0:
        ultimo = _pendientes(local_id, contacto).order_by("-id").values_list("creado", flat=True).first()
        if ultimo is None:
            return
        falta = espera - (timezone.now() - ultimo).total_seconds()
        if falta <= 0:
            return
        time.sleep(min(falta, espera))
        _renovar_turno(turno)


def _agrupable(entrada):
    """Solo se juntan mensajes de texto: un audio, foto o PDF se procesa solo (la IA lo lee como adjunto)."""
    if entrada.simulado:
        return not entrada.archivo
    return entrada.datos.get("tipo") == "text" and not entrada.datos.get("media_id")


def _armar_lote(local_id, contacto):
    """Los mensajes pendientes seguidos que se responden juntos (máximo COLA_MAX_AGRUPADOS)."""
    pendientes = list(_pendientes(local_id, contacto)[: settings.COLA_MAX_AGRUPADOS])
    if not _agrupable(pendientes[0]):
        return pendientes[:1]
    lote = []
    for entrada in pendientes:
        if not _agrupable(entrada):
            break
        lote.append(entrada)
    return lote


def recuperar_abandonadas():
    """Retoma conversaciones con mensajes que nadie está procesando (p. ej. tras un reinicio). Devuelve cuántas."""
    ahora = timezone.now()
    viejas = ahora - timedelta(seconds=ABANDONADA_SEGUNDOS)
    pendientes = EntradaCola.objects.filter(
        Q(estado=EntradaCola.Estado.PENDIENTE, creado__lt=viejas)
        | Q(estado=EntradaCola.Estado.PROCESANDO, actualizado__lt=ahora - timedelta(seconds=settings.COLA_TURNO_SEGUNDOS))
    )
    # order_by() vacío: si no, el orden por defecto (id) entra en el DISTINCT y repite conversaciones
    conversaciones = list(pendientes.order_by().values_list("local_id", "contacto").distinct())
    for local_id, contacto in conversaciones:
        logger.warning("Retomando mensajes pendientes de %s/%s", local_id, contacto)
        procesar_conversacion(local_id, contacto)
    return len(conversaciones)


def limpiar_historial():
    """Borra entradas terminadas hace más de COLA_DIAS_HISTORIAL días. Devuelve cuántas."""
    limite = timezone.now() - timedelta(days=settings.COLA_DIAS_HISTORIAL)
    borradas, _ = EntradaCola.objects.filter(estado__in=FINALES, actualizado__lt=limite).delete()
    return borradas


def _pendientes(local_id, contacto):
    return EntradaCola.objects.filter(local_id=local_id, contacto=contacto, estado=EntradaCola.Estado.PENDIENTE).order_by("id")


def _tomar_turno(local_id, contacto):
    try:
        turno, _ = TurnoConversacion.objects.get_or_create(local_id=local_id, contacto=contacto)
    except IntegrityError:  # otro proceso la creó al mismo tiempo
        turno = TurnoConversacion.objects.get(local_id=local_id, contacto=contacto)
    ahora = timezone.now()
    tomado = (
        TurnoConversacion.objects.filter(pk=turno.pk)
        .filter(Q(ocupado_hasta__isnull=True) | Q(ocupado_hasta__lt=ahora))
        .update(ocupado_hasta=ahora + timedelta(seconds=settings.COLA_TURNO_SEGUNDOS))
    )
    return turno if tomado else None


def _renovar_turno(turno):
    TurnoConversacion.objects.filter(pk=turno.pk).update(
        ocupado_hasta=timezone.now() + timedelta(seconds=settings.COLA_TURNO_SEGUNDOS)
    )


def _reanudar_interrumpidas(local_id, contacto):
    """Con el turno tomado, una entrada 'procesando' es de un proceso que se cayó: se reintenta o se da por fallida."""
    for entrada in EntradaCola.objects.filter(local_id=local_id, contacto=contacto, estado=EntradaCola.Estado.PROCESANDO):
        if entrada.intentos >= settings.COLA_MAX_INTENTOS:
            _finalizar(entrada, EntradaCola.Estado.ERROR, error="Interrumpido (el servidor se reinició mientras se procesaba)")
            logger.error("Mensaje %s abandonado tras %s intentos", entrada.pk, entrada.intentos)
        else:
            entrada.estado = EntradaCola.Estado.PENDIENTE
            entrada.save(update_fields=["estado", "actualizado"])


def _ejecutar(lote):
    """Procesa un lote (uno o varios mensajes seguidos del mismo cliente) como UN turno de conversación."""
    for entrada in lote:
        entrada.estado = EntradaCola.Estado.PROCESANDO
        entrada.intentos += 1
        entrada.save(update_fields=["estado", "intentos", "actualizado"])
    ultima, previas = lote[-1], lote[:-1]
    try:
        procesar = _procesar_simulado if ultima.simulado else _procesar_whatsapp
        resultado = procesar(ultima, previas)
    except Exception as exc:
        logger.exception("Error procesando las entradas %s (intento %s)", [e.pk for e in lote], ultima.intentos)
        # Reintentar es seguro: con el wamid, procesar_mensaje_entrante no duplica el mensaje ni el pedido
        for entrada in lote:
            if entrada.intentos < settings.COLA_MAX_INTENTOS:
                entrada.estado, entrada.error = EntradaCola.Estado.PENDIENTE, str(exc)[:2000]
                entrada.save(update_fields=["estado", "error", "actualizado"])
            else:
                _finalizar(entrada, EntradaCola.Estado.ERROR, error=str(exc)[:2000])
        time.sleep(1)
        return
    # La respuesta queda en el último; los anteriores se marcan como respondidos junto con él
    for entrada in previas:
        _finalizar(entrada, EntradaCola.Estado.HECHO, resultado={"agrupado_en": ultima.pk})
    _finalizar(ultima, EntradaCola.Estado.HECHO, resultado=resultado)


def _finalizar(entrada, estado, error="", resultado=None):
    entrada.estado, entrada.error, entrada.resultado = estado, error, resultado
    campos = ["estado", "error", "resultado", "actualizado"]
    if entrada.archivo:  # el adjunto ya quedó guardado en el Mensaje: la copia de la cola sobra
        entrada.archivo.delete(save=False)
        campos.append("archivo")
    entrada.save(update_fields=campos)


def _resumen(resultado):
    """Lo que el chat de prueba necesita saber del resultado (guardable como JSON)."""
    return {
        "respuesta": resultado.respuesta,
        "respuesta_previa": resultado.respuesta_previa,
        "interpretacion": resultado.interpretacion,
        "orden_id": resultado.orden.pk if resultado.orden else None,
        "comprobante_id": resultado.comprobante.pk if resultado.comprobante else None,
        "imagenes_menu": [i.pk for i in resultado.imagenes],
        "duplicado": resultado.duplicado,
        "para_humano": resultado.para_humano,
    }


def _procesar_whatsapp(entrada, previas=()):
    """
    Mensaje real: descarga el adjunto de Meta, procesa y envía las respuestas por WhatsApp.
    `previas`: entradas de texto que el cliente mandó justo antes (se responden junto con esta).
    """
    local = entrada.local
    mensaje = whatsapp.MensajeEntrante(**entrada.datos)
    previos = [(e.datos.get("texto") or "", e.wamid) for e in previas]

    if _llego_fuera_de_orden(local, mensaje):
        return _guardar_sin_responder(local, mensaje)

    if not mensaje.soportado:
        return _responder_sin_ia(local, mensaje, TEXTO_NO_SOPORTADO.get(mensaje.tipo, f"({mensaje.tipo})"), RESPUESTA_NO_SOPORTADO)

    adjunto = None
    if mensaje.media_id:
        try:
            adjunto = whatsapp.descargar_media(local, mensaje)
        except whatsapp.MediaError:
            logger.exception("Falló la descarga del archivo de %s", mensaje.destino)
            entrante = "📎 (archivo que no se pudo abrir)" + (f" {mensaje.texto}" if mensaje.texto else "")
            return _responder_sin_ia(local, mensaje, entrante, RESPUESTA_MEDIA_FALLIDA)

    resultado = procesar_mensaje_entrante(
        local=local,
        telefono=mensaje.telefono,
        user_id=mensaje.user_id,
        texto=mensaje.texto or "",
        wamid=mensaje.wamid,
        nombre_perfil=mensaje.nombre_perfil,
        adjunto=adjunto,
        reanudar=entrada.intentos > 1,
        previos=previos,
    )
    # Se responde con lo más completo que sepamos del cliente: su número si ya lo tenemos, aunque
    # este mensaje haya llegado solo con user_id
    destino = obtener_cliente(local, mensaje.telefono, mensaje.user_id).destino
    if resultado.respuesta_previa:
        _anotar_envio(resultado.registro_previa, whatsapp.enviar_texto(local, destino, resultado.respuesta_previa))
    if resultado.imagenes:
        enviar_imagenes_menu(local, destino, resultado.imagenes)
    if resultado.respuesta:
        _anotar_envio(resultado.registro_respuesta, whatsapp.enviar_texto(local, destino, resultado.respuesta))
    return _resumen(resultado)


def _llego_fuera_de_orden(local, mensaje):
    """
    Texto que el cliente escribió bastante ANTES de la última respuesta que le enviamos (del bot o del local) y que
    recién nos llegó: Meta lo entregó con atraso. Un mensaje normal siempre es posterior a nuestra última respuesta.
    """
    if not mensaje.enviado_en or mensaje.tipo != "text":
        return False
    cliente = obtener_cliente(local, mensaje.telefono, mensaje.user_id, mensaje.nombre_perfil)
    ultima = Mensaje.objects.filter(cliente=cliente, direccion=Mensaje.Direccion.SALIENTE).order_by("-creado").first()
    if ultima is None:
        return False
    escrito = datetime.fromtimestamp(mensaje.enviado_en, tz=dt_timezone.utc)
    return (ultima.creado - escrito).total_seconds() > settings.MENSAJE_VIEJO_SEGUNDOS


def _guardar_sin_responder(local, mensaje):
    """Deja el mensaje atrasado en el chat para que el local lo vea, sin pasar por la IA ni responderlo."""
    cliente = obtener_cliente(local, mensaje.telefono, mensaje.user_id, mensaje.nombre_perfil)
    logger.warning("Mensaje %s llegó con atraso (escrito a las %s): se guarda sin responder", mensaje.wamid, mensaje.enviado_en)
    try:
        with transaction.atomic():
            Mensaje.objects.create(
                local=local, cliente=cliente, direccion=Mensaje.Direccion.ENTRANTE, texto=mensaje.texto or "", wamid=mensaje.wamid
            )
    except IntegrityError:
        return {"respuesta": None, "duplicado": True}
    return {"respuesta": None, "fuera_de_orden": True}


# Cómo se ve en el chat un mensaje que el bot no puede leer
TEXTO_NO_SOPORTADO = {
    "sticker": "🙂 (sticker)",
    "video": "🎬 (video)",
    "location": "📍 (ubicación)",
    "contacts": "👤 (contacto compartido)",
    "reaction": "(reacción)",
}


def _responder_sin_ia(local, mensaje, texto_entrante, respuesta):
    """
    Mensaje que no pasa por la IA (sticker, archivo que no se pudo descargar): queda en el chat con
    la respuesta automática, para que el local lo vea. No cuenta para el plan (no lo atendió el bot).
    """
    cliente = obtener_cliente(local, mensaje.telefono, mensaje.user_id, mensaje.nombre_perfil)
    try:
        with transaction.atomic():
            Mensaje.objects.create(
                local=local, cliente=cliente, direccion=Mensaje.Direccion.ENTRANTE, texto=texto_entrante, wamid=mensaje.wamid
            )
    except IntegrityError:
        return {"respuesta": None, "duplicado": True}  # reintento: ya se registró y respondió
    registro = Mensaje.objects.create(local=local, cliente=cliente, direccion=Mensaje.Direccion.SALIENTE, texto=respuesta)
    _anotar_envio(registro, whatsapp.enviar_texto(local, cliente.destino, respuesta))
    return {"respuesta": respuesta}


def _anotar_envio(registro, envio):
    """
    Anota en el mensaje del chat cómo salió el envío: su wamid (para marcarlo si Meta avisa después
    que no lo entregó) o el error inmediato. Con el envío desactivado (desarrollo) no se marca nada.
    """
    if registro is None or envio.deshabilitado:
        return
    if envio.ok:
        registro.wamid = envio.wamid
        try:
            with transaction.atomic():
                registro.save(update_fields=["wamid"])
        except IntegrityError:  # Meta no repite wamids; si pasara, no vale la pena botar el procesamiento
            logger.warning("wamid %s repetido: no se anotó en el mensaje %s", envio.wamid, registro.pk)
    else:
        registro.error_envio = envio.error
        registro.save(update_fields=["error_envio"])


def _procesar_simulado(entrada, previas=()):
    """Mensaje del chat de prueba: igual que WhatsApp, pero las respuestas solo quedan en la base."""
    datos = entrada.datos
    adjunto = None
    if entrada.archivo:
        with entrada.archivo.open("rb") as f:
            adjunto = whatsapp.Adjunto(datos=f.read(), mime_type=datos["mime_type"], tipo=datos["tipo"], nombre=datos["nombre"])
    resultado = procesar_mensaje_entrante(
        local=entrada.local,
        telefono=entrada.contacto,
        texto=datos.get("texto", ""),
        nombre_perfil=datos.get("nombre_perfil", ""),
        adjunto=adjunto,
        wamid=entrada.wamid,
        reanudar=entrada.intentos > 1,
        previos=[(e.datos.get("texto") or "", e.wamid) for e in previas],
    )
    return _resumen(resultado)
