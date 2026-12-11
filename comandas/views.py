import json
import logging
import textwrap
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.db.models import Case, Count, F, Max, OuterRef, Q, Subquery, Sum, TimeField, When
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.response import Response
from rest_framework.views import APIView

from . import cola, conexion_whatsapp, ecos, legal, whatsapp
from .permisos import ConfigDesbloqueada, generar_token_config
from .models import Cliente, Comprobante, ConsumoIA, ImagenMenu, Local, Mensaje, Orden, Producto, formatear_precio
from .serializers import (
    AceptarLegalSerializer,
    ComprobanteSerializer,
    ConectarWhatsAppSerializer,
    ImagenMenuSerializer,
    ProductoImportadoSerializer,
    ConversacionSerializer,
    MensajeSerializer,
    ResponderSerializer,
    LocalSerializer,
    OrdenSerializer,
    ProductoSerializer,
    SimularMensajeSerializer,
)
from .services import (
    GeminiError,
    GeminiOrderParser,
    aplicar_importacion,
    comparar_con_menu,
    fecha_legible,
    marcar_no_entregado,
    registrar_consumo_ia,
    texto_aviso_pedido,
)

logger = logging.getLogger(__name__)

# Cuánto espera "simular" la respuesta (con varios mensajes en cola del mismo cliente, cada uno espera a los anteriores)
SIMULAR_ESPERA_SEGUNDOS = 110



class WhatsAppWebhookView(APIView):
    """
    Endpoint que Meta llama:
      GET  -> verificación del webhook (hub.challenge)
      POST -> mensajes entrantes / notificaciones de estado
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        mode = request.query_params.get("hub.mode")
        token = request.query_params.get("hub.verify_token")
        challenge = request.query_params.get("hub.challenge", "")
        if mode == "subscribe" and settings.WHATSAPP_VERIFY_TOKEN and token == settings.WHATSAPP_VERIFY_TOKEN:
            logger.info("Webhook de WhatsApp verificado.")
            # Meta espera el challenge tal cual, en texto plano
            return HttpResponse(challenge, content_type="text/plain")
        logger.warning("Verificación de webhook fallida (mode=%s).", mode)
        return HttpResponse("Forbidden", status=403)

    def post(self, request):
        body = request.body  # leer antes que request.data: la firma se calcula sobre los bytes crudos
        if not whatsapp.verificar_firma(body, request.headers.get("X-Hub-Signature-256")):
            logger.warning("Firma de webhook inválida.")
            return HttpResponse("Invalid signature", status=403)

        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return HttpResponse("Bad request", status=400)

        logger.debug("Webhook recibido: %s", body[:2000].decode(errors="replace"))
        # Meta espera un 200 en pocos segundos y Gemini puede tardar más: el mensaje se guarda en la cola
        # (así un reinicio no lo pierde) y se procesa aparte, un mensaje a la vez por conversación
        entradas = [cola.encolar_whatsapp(m) for m in whatsapp.extraer_mensajes(payload)]
        cola.lanzar(entradas)
        # Lo que el dueño escribe desde la app de su teléfono (coexistencia): solo se registra, sin IA
        for eco in whatsapp.extraer_ecos(payload):
            try:
                ecos.registrar_eco(eco)
            except Exception:
                logger.exception("Error registrando el echo %s", eco.wamid)
        # Meta aceptó un envío pero después no lo entregó (ej. cuenta bloqueada): se marca en el chat
        for wamid, motivo in whatsapp.extraer_fallas(payload):
            if marcar_no_entregado(wamid, motivo):
                logger.warning("Mensaje %s no entregado: %s", wamid, motivo)
        # Avisos de Meta: el cliente cambió de número o de user_id (se actualiza el mismo cliente)
        for cambio in whatsapp.extraer_cambios_de_id(payload):
            try:
                ecos.aplicar_cambio_de_id(cambio)
            except Exception:
                logger.exception("Error aplicando el cambio de ID %s", cambio)
        # El local se desconectó desde su app (o Meta lo sacó), o volvió a conectarse
        for waba_id, evento, motivo in conexion_whatsapp.extraer_avisos_de_cuenta(payload):
            try:
                conexion_whatsapp.aplicar_aviso_de_cuenta(waba_id, evento, motivo)
            except Exception:
                logger.exception("Error aplicando account_update %s de %s", evento, waba_id)
        return Response({"status": "ok"}, status=status.HTTP_200_OK)


# ---------------------------------------------------------------------------
# API para el frontend del local (todo filtrado por los locales del usuario)
# ---------------------------------------------------------------------------


class MeView(APIView):
    """Usuario logueado y locales a los que tiene acceso (para el panel)."""

    def get(self, request):
        user = request.user
        locales = Local.objects.all() if user.is_superuser else user.locales.all()
        return Response(
            {
                "usuario": user.get_username(),
                "nombre": user.get_full_name() or user.get_username(),
                "locales": [{"id": l.id, "nombre": l.nombre, "moneda": l.moneda, "ancho_papel": l.ancho_papel} for l in locales.filter(activo=True)],
                "soporte_telefono": settings.SOPORTE_TELEFONO,
                "es_admin": user.is_superuser,  # ve la sección Administración del panel
                # Para el botón "Conectar WhatsApp" (registro insertado de Meta); no son secretos
                "meta": {
                    "app_id": settings.WHATSAPP_APP_ID,
                    "config_id": settings.WHATSAPP_ES_CONFIG_ID,
                    "simulacion": settings.SIMULACION_HABILITADA,  # PROBAR-BOT (temporal): muestra la pestaña
                },
            }
        )


def panel(request, ruta=""):
    """Sirve el build de React del panel (frontend/ compilado a comandas/static/panel/)."""
    index = Path(__file__).resolve().parent / "static" / "panel" / "index.html"
    if not index.exists():
        return HttpResponse(
            "El panel no está compilado. Ejecuta: cd frontend && npm install && npm run build",
            status=503,
            content_type="text/plain; charset=utf-8",
        )
    return HttpResponse(index.read_text(encoding="utf-8"))


class CerrarSesionView(APIView):
    """Revoca el token del usuario en el servidor: si roban o pierden un tablet, cerrar sesión corta de verdad el acceso."""

    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class DesbloquearConfigView(APIView):
    """Reingresar la contraseña para poder modificar Configuración durante unos minutos."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "desbloqueo_config"

    def post(self, request):
        if not request.user.check_password(request.data.get("password", "")):
            return Response({"detail": "Contraseña incorrecta."}, status=status.HTTP_400_BAD_REQUEST)
        minutos = settings.CONFIG_DESBLOQUEO_MINUTOS
        return Response({"token": generar_token_config(request.user), "expira_en_segundos": minutos * 60})


class LocalViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """Configuración del local: cada usuario solo ve y edita los locales a los que pertenece."""

    serializer_class = LocalSerializer

    def get_permissions(self):
        # Editar el local o su menú exige contraseña reciente; `simular` y la lectura no
        if self.action in ("update", "partial_update", "importar_menu", "aplicar_importacion", "conectar_whatsapp", "aceptar_legal"):
            return [IsAuthenticated(), ConfigDesbloqueada()]
        return super().get_permissions()

    @action(detail=True, methods=["get"])
    def uso(self, request, pk=None):
        """Uso del ciclo actual contra el tope del plan (contador del panel)."""
        return Response(self.get_object().uso_del_ciclo())

    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser])
    def importar_menu(self, request, pk=None):
        """
        Lee fotos/PDF de la carta con Gemini y devuelve los productos detectados para revisar.
        No guarda nada: el dueño confirma con `aplicar_importacion`.
        """
        local = self.get_object()
        archivos = request.FILES.getlist("archivos")
        if not archivos or len(archivos) > 5:
            raise ValidationError({"archivos": "Sube entre 1 y 5 fotos o PDF de la carta."})
        adjuntos = []
        for a in archivos:
            mime = (a.content_type or "").split(";")[0]
            if not (mime.startswith("image/") or mime == "application/pdf"):
                raise ValidationError({"archivos": f"'{a.name}' no es una imagen ni un PDF."})
            if a.size > 10 * 1024 * 1024:
                raise ValidationError({"archivos": f"'{a.name}' pesa más de 10 MB."})
            adjuntos.append(whatsapp.Adjunto(datos=a.read(), mime_type=mime, tipo="imagen", nombre=a.name))
        parser = GeminiOrderParser()
        try:
            extraido = parser.extraer_menu(adjuntos)
            registrar_consumo_ia(local, parser.ultimo_uso, tipo=ConsumoIA.Tipo.MENU)
        except GeminiError:
            logger.exception("Falló la lectura del menú (local=%s)", local.slug)
            return Response(
                {"detail": "No se pudo leer el menú en este momento. Intenta de nuevo en unos minutos."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(
            {"productos": comparar_con_menu(local, extraido["productos"]), "advertencias": extraido["advertencias"]}
        )

    @action(detail=True, methods=["post"])
    def aplicar_importacion(self, request, pk=None):
        """Guarda los productos revisados: crea los nuevos y actualiza precio/datos de los existentes."""
        local = self.get_object()
        datos = ProductoImportadoSerializer(data=request.data.get("productos"), many=True)
        datos.is_valid(raise_exception=True)
        nombres = [p["nombre"].lower() for p in datos.validated_data]
        if len(nombres) != len(set(nombres)):
            raise ValidationError({"productos": "Hay productos con el mismo nombre: renómbralos o elimina el repetido."})
        return Response(aplicar_importacion(local, datos.validated_data))

    def get_queryset(self):
        user = self.request.user
        return Local.objects.all() if user.is_superuser else user.locales.filter(activo=True)

    @action(detail=True, methods=["get"])
    def legal(self, request, pk=None):
        """Documentos que el local debe aceptar antes de conectar WhatsApp, y su última aceptación."""
        local = self.get_object()
        ultima = local.aceptaciones_legales.select_related("usuario").first()
        return Response({
            "documentos": legal.documentos_vigentes(),
            "pendientes": legal.pendientes(local),
            "ultima": ultima and {
                "razon_social": ultima.razon_social, "rut": ultima.rut, "representante": ultima.representante,
                "email": ultima.email, "usuario": ultima.usuario.get_username() if ultima.usuario else "",
                "creado": ultima.creado, "version": ultima.version,
            },
        })

    @action(detail=True, methods=["post"])
    def aceptar_legal(self, request, pk=None):
        """Registra que el local acepta los términos y el contrato de encargo vigentes (evidencia en AceptacionLegal)."""
        local = self.get_object()
        datos = AceptarLegalSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        legal.registrar(local, request.user, datos.validated_data, request)
        return self.legal(request, pk)

    @action(detail=True, methods=["post"])
    def conectar_whatsapp(self, request, pk=None):
        """
        Termina "Conectar WhatsApp": recibe el código y los IDs que entregó el popup de Meta y deja al local
        con su número propio (ver conexion_whatsapp.py). El código vence en 5 minutos.
        """
        local = self.get_object()
        if legal.pendientes(local):
            return Response(
                {"detail": "Primero acepta los términos del servicio y el contrato de encargo de datos.", "code": "legal_pendiente"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        datos = ConectarWhatsAppSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        try:
            resumen = conexion_whatsapp.conectar(local, **datos.validated_data)
        except conexion_whatsapp.ConexionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        local.refresh_from_db()
        return Response({**resumen, "local": LocalSerializer(local, context={"request": request}).data})

    @action(detail=True, methods=["post"])
    def simular(self, request, pk=None):
        """
        Prueba el bot sin WhatsApp: procesa un mensaje y devuelve la respuesta (no envía nada).
        Acepta multipart con `archivo` (audio, imagen o PDF) para simular notas de voz y comprobantes.
        """
        if not settings.SIMULACION_HABILITADA:
            # En producción no debe existir: crearía clientes, pedidos y consumo de IA de mentira
            return Response({"detail": "No encontrado."}, status=status.HTTP_404_NOT_FOUND)
        local = self.get_object()
        datos = SimularMensajeSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        adjunto = None
        if archivo := datos.validated_data.get("archivo"):
            mime = archivo.content_type.split(";")[0]
            tipo = "audio" if mime.startswith("audio/") else "imagen" if mime.startswith("image/") else "documento"
            adjunto = whatsapp.Adjunto(datos=archivo.read(), mime_type=mime, tipo=tipo, nombre=archivo.name)
        # Pasa por la misma cola que WhatsApp: mensajes seguidos del mismo cliente se procesan en orden
        entrada = cola.encolar_simulado(
            local,
            telefono=datos.validated_data["telefono"],
            texto=datos.validated_data["texto"],
            nombre_perfil=datos.validated_data["nombre"],
            adjunto=adjunto,
        )
        cola.lanzar([entrada])
        entrada = cola.esperar(entrada, timeout=SIMULAR_ESPERA_SEGUNDOS)
        if entrada.estado == entrada.Estado.ERROR:
            return Response({"detail": "El bot falló al procesar el mensaje."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        if entrada.estado != entrada.Estado.HECHO:
            return Response({"detail": "El bot sigue procesando: la respuesta aparecerá en el chat."}, status=status.HTTP_202_ACCEPTED)
        r = entrada.resultado
        if r.get("agrupado_en"):
            # Se respondió junto con mensajes que el cliente mandó después: la respuesta va en la del último
            return Response({"agrupado": True, "respuesta": None, "respuesta_previa": None, "orden": None, "comprobante": None})
        orden = Orden.objects.filter(pk=r["orden_id"]).first() if r["orden_id"] else None
        comprobante = Comprobante.objects.filter(pk=r["comprobante_id"]).first() if r["comprobante_id"] else None
        return Response(
            {
                "respuesta": r["respuesta"],
                "interpretacion": r["interpretacion"],
                "orden": OrdenSerializer(orden).data if orden else None,
                "comprobante": ComprobanteSerializer(comprobante).data if comprobante else None,
                "respuesta_previa": r["respuesta_previa"],
                "imagenes_menu": r["imagenes_menu"],
            }
        )


class ProductoViewSet(viewsets.ModelViewSet):
    """Menú del local. Sin paginar: un menú tiene decenas de productos, no miles."""

    serializer_class = ProductoSerializer
    pagination_class = None
    permission_classes = [IsAuthenticated, ConfigDesbloqueada]

    def get_queryset(self):
        qs = Producto.objects.de_usuario(self.request.user).select_related("local")
        if local := self.request.query_params.get("local"):
            qs = qs.filter(local_id=local)
        return qs


class PaginacionOrdenes(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


class OrdenViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """
    Órdenes de los locales del usuario.
    Filtros:
      ?local=<id>
      ?estado=activos | cerrados | pendiente | retirado | enviado | cancelado
      ?desde=YYYY-MM-DD&hasta=YYYY-MM-DD   (fecha de creación, en la zona horaria del sistema)
      ?impresa=true|false
    Los activos se devuelven del más antiguo al más nuevo (orden de cocina).
    """

    serializer_class = OrdenSerializer
    pagination_class = PaginacionOrdenes

    def get_queryset(self):
        qs = Orden.objects.de_usuario(self.request.user).select_related("cliente", "local").prefetch_related("items", "comprobantes")
        params = self.request.query_params
        if local := params.get("local"):
            qs = qs.filter(local_id=local)

        estado = params.get("estado")
        if estado == "activos":
            # Encargos primero, por fecha y hora de entrega; los "al momento" (sin fecha), estrictamente por
            # orden de llegada: una hora de retiro sin fecha no debe adelantar a quien lleva más rato esperando
            hora_del_encargo = Case(When(fecha_entrega__isnull=False, then=F("hora_entrega")), output_field=TimeField())
            qs = qs.filter(estado=Orden.Estado.PENDIENTE).order_by(
                F("fecha_entrega").asc(nulls_last=True), hora_del_encargo.asc(nulls_last=True), "creado"
            )
        elif estado == "cerrados":
            qs = qs.filter(estado__in=Orden.ESTADOS_CERRADOS)
        elif estado:
            qs = qs.filter(estado=estado)

        try:
            if desde := params.get("desde"):
                qs = qs.filter(creado__date__gte=date.fromisoformat(desde))
            if hasta := params.get("hasta"):
                qs = qs.filter(creado__date__lte=date.fromisoformat(hasta))
        except ValueError:
            raise ValidationError({"fecha": "Formato de fecha inválido, usar YYYY-MM-DD."})

        if (impresa := params.get("impresa")) is not None:
            qs = qs.filter(impresa=impresa.lower() in ("1", "true"))
        return qs

    @action(detail=False, methods=["get"])
    def resumen(self, request):
        """Totales para los mismos filtros del listado. Lo cancelado no suma a lo vendido."""
        qs = self.get_queryset()
        vendidas = qs.exclude(estado=Orden.Estado.CANCELADO)
        agregado = vendidas.aggregate(total=Sum("total"), cantidad=Count("id"))
        por_estado = dict(qs.order_by().values_list("estado").annotate(n=Count("id")))
        total = agregado["total"] or Decimal("0")
        cantidad = agregado["cantidad"]
        return Response(
            {
                "total_vendido": total,
                "pedidos_vendidos": cantidad,
                "ticket_promedio": (total / cantidad).quantize(Decimal("1")) if cantidad else Decimal("0"),
                "por_estado": {e: por_estado.get(e, 0) for e in Orden.Estado.values},
            }
        )

    @action(detail=True, methods=["post"])
    def avisar(self, request, pk=None):
        """
        Le avisa al cliente por WhatsApp que su pedido está listo para retirar o va en camino (texto fijo,
        sin IA). El pedido sigue pendiente: se cierra después con Retirado/Entregado. No pausa el bot: si el
        cliente responde "gracias" o pregunta algo, el bot lo atiende.
        """
        orden = self.get_object()
        if orden.esta_cerrada:
            raise ValidationError({"detail": "El pedido ya está cerrado."})
        texto = texto_aviso_pedido(orden)
        envio = whatsapp.enviar_texto(orden.local, orden.cliente.destino, texto)
        # Con el envío desactivado (desarrollo / Probar bot) el flujo sigue igual, como si hubiera salido
        salio = envio.ok or envio.deshabilitado
        Mensaje.objects.create(
            local=orden.local,
            cliente=orden.cliente,
            direccion=Mensaje.Direccion.SALIENTE,
            texto=texto,
            usuario=request.user,
            wamid=envio.wamid,
            error_envio="" if salio else envio.error,
        )
        if not salio:
            return Response(
                {"detail": f"No se pudo avisar al cliente: {envio.error}", "orden": OrdenSerializer(orden).data},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        orden.avisado_en = timezone.now()
        orden.save(update_fields=["avisado_en", "actualizado"])
        # solo_en_chat: no salió por WhatsApp (local sin número conectado o envío desactivado)
        return Response({**OrdenSerializer(orden).data, "solo_en_chat": envio.deshabilitado, "motivo": envio.error if envio.deshabilitado else ""})

    @action(detail=True, methods=["post"])
    def imprimir(self, request, pk=None):
        """Marca la orden como impresa y devuelve el ticket en texto plano (para impresora térmica)."""
        orden = self.get_object()
        orden.impresa = True
        orden.save(update_fields=["impresa", "actualizado"])
        return HttpResponse(_ticket(orden), content_type="text/plain; charset=utf-8")


class ConversacionViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """
    Chats de WhatsApp de los locales del usuario (una conversación = un Cliente).
    Primero las que necesitan atención humana, después las más recientes.
    """

    serializer_class = ConversacionSerializer
    pagination_class = None

    def get_queryset(self):
        qs = Cliente.objects.de_usuario(self.request.user)
        if local := self.request.query_params.get("local"):
            qs = qs.filter(local_id=local)
        ultimo = Mensaje.objects.filter(cliente=OuterRef("pk")).order_by("-creado")
        no_leido = Q(mensajes__direccion=Mensaje.Direccion.ENTRANTE) & (
            Q(ultimo_leido__isnull=True) | Q(mensajes__creado__gt=F("ultimo_leido"))
        )
        return (
            qs.annotate(
                ultimo_mensaje=Max("mensajes__creado"),
                ultimo_entrante=Max("mensajes__creado", filter=Q(mensajes__direccion=Mensaje.Direccion.ENTRANTE)),
                no_leidos=Count("mensajes", filter=no_leido),
                ultimo_texto=Subquery(ultimo.values("texto")[:1]),
                ultima_direccion=Subquery(ultimo.values("direccion")[:1]),
            )
            .filter(ultimo_mensaje__isnull=False)
            .order_by("-necesita_humano", "-ultimo_mensaje")
        )

    def list(self, request, *args, **kwargs):
        return Response(self.get_serializer(self.get_queryset()[:100], many=True).data)

    @action(detail=False, methods=["get"])
    def atencion(self, request):
        """
        Liviano, para el polling del panel: chats que necesitan a una persona, o que
        tiene una persona (bot pausado) y tienen mensajes sin leer.
        """
        ahora = timezone.now()
        qs = self.get_queryset().filter(
            Q(necesita_humano=True) | (Q(bot_pausado_hasta__gt=ahora) & Q(no_leidos__gt=0))
        )
        return Response(self.get_serializer(qs, many=True).data)

    @action(detail=True, methods=["get"])
    def mensajes(self, request, pk=None):
        cliente = self.get_object()
        mensajes = cliente.mensajes.select_related("usuario").order_by("-creado")[:300]
        return Response(MensajeSerializer(reversed(mensajes), many=True).data)

    @action(detail=True, methods=["post"])
    def leido(self, request, pk=None):
        cliente = self.get_object()
        cliente.ultimo_leido = timezone.now()
        cliente.save(update_fields=["ultimo_leido"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def responder(self, request, pk=None):
        """
        Envía un mensaje escrito por una persona. Pausa el bot (se renueva con cada
        respuesta) y da por atendido el aviso.
        """
        cliente = self.get_object()
        datos = ResponderSerializer(data=request.data)
        datos.is_valid(raise_exception=True)
        texto = datos.validated_data["texto"]

        envio = whatsapp.enviar_texto(cliente.local, cliente.destino, texto)
        mensaje = Mensaje.objects.create(
            local=cliente.local,
            cliente=cliente,
            direccion=Mensaje.Direccion.SALIENTE,
            texto=texto,
            usuario=request.user,
            wamid=envio.wamid,
            error_envio="" if envio.ok else envio.error,
        )
        if envio.ok:
            ahora = timezone.now()
            cliente.necesita_humano = False
            cliente.bot_pausado_hasta = ahora + timedelta(hours=settings.BOT_PAUSA_HORAS)
            cliente.ultimo_leido = ahora
            cliente.save(update_fields=["necesita_humano", "bot_pausado_hasta", "ultimo_leido", "actualizado"])
        return Response(
            MensajeSerializer(mensaje).data,
            status=status.HTTP_201_CREATED if envio.ok else status.HTTP_502_BAD_GATEWAY,
        )

    @action(detail=True, methods=["post"])
    def tomar(self, request, pk=None):
        """Una persona toma la conversación sin escribir todavía: el bot deja de responder."""
        cliente = self.get_object()
        cliente.bot_pausado_hasta = timezone.now() + timedelta(hours=settings.BOT_PAUSA_HORAS)
        cliente.save(update_fields=["bot_pausado_hasta", "actualizado"])
        return Response(self.get_serializer(self.get_queryset().get(pk=cliente.pk)).data)

    @action(detail=True, methods=["post"])
    def resolver(self, request, pk=None):
        """Cierra el aviso y le devuelve la conversación al bot."""
        cliente = self.get_object()
        cliente.necesita_humano = False
        cliente.bot_pausado_hasta = None
        cliente.ultimo_leido = timezone.now()
        cliente.save(update_fields=["necesita_humano", "bot_pausado_hasta", "ultimo_leido", "actualizado"])
        return Response(self.get_serializer(self.get_queryset().get(pk=cliente.pk)).data)


class ImagenMenuViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """Fotos de la carta que el bot envía cuando piden el menú (?local=<id>)."""

    serializer_class = ImagenMenuSerializer
    pagination_class = None
    permission_classes = [IsAuthenticated, ConfigDesbloqueada]
    parser_classes = [MultiPartParser, JSONParser]

    def get_queryset(self):
        qs = ImagenMenu.objects.de_usuario(self.request.user)
        if local := self.request.query_params.get("local"):
            qs = qs.filter(local_id=local)
        return qs

    def perform_create(self, serializer):
        local = serializer.validated_data["local"]
        orden = (local.imagenes_menu.aggregate(m=Max("orden"))["m"] or 0) + 1
        serializer.save(orden=orden)


class ImagenMenuArchivoView(APIView):
    def get(self, request, pk):
        imagen = ImagenMenu.objects.de_usuario(request.user).filter(pk=pk).first()
        if imagen is None:
            raise Http404
        return FileResponse(imagen.archivo.open("rb"), content_type=imagen.mime_type)


class MensajeArchivoView(APIView):
    """Audio/foto/PDF de un mensaje. Solo para usuarios del local."""

    def get(self, request, pk):
        mensaje = Mensaje.objects.de_usuario(request.user).filter(pk=pk).first()
        if mensaje is None or not mensaje.archivo:
            raise Http404
        return FileResponse(mensaje.archivo.open("rb"), content_type=mensaje.mime_type or "application/octet-stream")


class ComprobanteArchivoView(APIView):
    """Descarga el archivo de un comprobante. Solo para usuarios del local (los comprobantes tienen datos bancarios)."""

    def get(self, request, pk):
        comprobante = Comprobante.objects.de_usuario(request.user).filter(pk=pk).first()
        if comprobante is None or not comprobante.archivo:
            raise Http404
        return FileResponse(comprobante.archivo.open("rb"), content_type=comprobante.mime_type)


def _ajustar(texto, ancho, sangria=""):
    """Parte un texto largo en líneas de `ancho` columnas (las siguientes con `sangria`) en vez de cortarlo."""
    return textwrap.wrap(texto, ancho, subsequent_indent=sangria, break_long_words=True) or [""]


def _ticket(orden):
    ancho = 32
    lineas = [
        orden.local.nombre.center(ancho),
        f"Pedido #{orden.numero}".center(ancho),
        timezone.localtime(orden.creado).strftime("%d/%m/%Y %H:%M").center(ancho),
        "-" * ancho,
        f"Cliente: {orden.cliente.nombre or '-'}",
        f"Tel: {orden.cliente.telefono or '(sin número)'}",
        f"Entrega: {orden.get_tipo_entrega_display()}",
    ]
    a_las = f" {orden.hora_entrega:%H:%M}" if orden.hora_entrega else ""
    if orden.fecha_entrega:
        lineas.insert(3, f"PARA EL {fecha_legible(orden.fecha_entrega).upper()}{a_las}".center(ancho))
    elif a_las:
        lineas.insert(3, f"PARA LAS{a_las}".center(ancho))
    if orden.direccion_entrega:
        lineas.append(f"Dir: {orden.direccion_entrega}")
    if orden.metodo_pago:
        lineas.append(f"Pago: {orden.get_metodo_pago_display()}")
    lineas.append("-" * ancho)
    for item in orden.items.all():
        precio = formatear_precio(item.subtotal)
        nombre = _ajustar(f"{item.cantidad} {item.nombre_producto}", ancho - len(precio) - 1, "  ")
        lineas.append(nombre[0].ljust(ancho - len(precio)) + precio)
        lineas += nombre[1:]
        if item.notas:
            lineas += _ajustar(f"  > {item.notas}", ancho, "    ")
    if orden.costo_envio:
        envio = formatear_precio(orden.costo_envio)
        lineas.append("Envío".ljust(ancho - len(envio)) + envio)
    total = formatear_precio(orden.total)
    lineas += ["-" * ancho, "TOTAL".ljust(ancho - len(total)) + total]
    if orden.abono:
        abono, saldo = formatear_precio(orden.abono), formatear_precio(orden.total - orden.abono)
        lineas += ["Abono".ljust(ancho - len(abono)) + abono, "Saldo".ljust(ancho - len(saldo)) + saldo]
    if orden.notas:
        lineas += ["", f"Notas: {orden.notas}"]
    # Lo que no son productos (cliente, dirección, notas) se ajusta a la línea siguiente para no perderlo en el borde
    return "\n".join(l for linea in lineas for l in (_ajustar(linea, ancho, "  ") if len(linea) > ancho else [linea])) + "\n"
