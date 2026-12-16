import hashlib
import hmac
import json
import shutil
import tempfile
from decimal import Decimal
from datetime import datetime
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from . import cola
from .models import PLANES, Cliente, Comprobante, ConsumoIA, EntradaCola, Local, Mensaje, Orden, Producto, TurnoConversacion, formatear_precio
from .services import RESPUESTA_ERROR_IA, GeminiError, GeminiOrderParser, procesar_mensaje_entrante
from .whatsapp import Adjunto, normalizar_destinatario


def respuesta_ia(**kwargs):
    base = {
        "intencion": "pedido",
        "items": [],
        "productos_no_encontrados": [],
        "cliente_nombre": "Ana",
        "tipo_entrega": "retiro",
        "direccion_entrega": "",
        "metodo_pago": "efectivo",
        "notas": "",
        "enviar_menu": False,
        "enviar_datos_transferencia": False,
        "atencion_humana": "no",
        "motivo_atencion": "",
        "transcripcion": "",
        "comprobante": {"es_comprobante": False, "monto": None, "fecha": "", "banco": "", "destinatario": ""},
        "listo_para_confirmar": False,
        "pedido_confirmado": False,
        "respuesta": "¿Confirmás?",
    }
    base.update(kwargs)
    return base


class FakeParser:
    def __init__(self, resultado=None, error=None):
        self.resultado, self.error, self.llamadas = resultado, error, []

    def interpretar(self, local_id, texto, historial=None, cliente=None, adjunto=None, primera_vez=False):
        self.llamadas.append((local_id, texto, historial))
        self.primera_vez = primera_vez
        self.adjunto = adjunto
        if self.error:
            raise self.error
        return self.resultado


class BaseTest(TestCase):
    def setUp(self):
        # Sin horario cargado = siempre abierto: los tests no dependen de la hora en que corren
        # menu_al_saludar apagado: cada test lo activa si lo necesita (MenuAlSaludarTests)
        self.local = Local.objects.create(
            nombre="Pizzería A", slug="a", whatsapp_phone_number_id="111", costo_envio=Decimal("500"),
            horario_semanal={}, menu_al_saludar=False,
        )
        self.otro = Local.objects.create(
            nombre="Burger B", slug="b", whatsapp_phone_number_id="222", horario_semanal={}, menu_al_saludar=False
        )
        self.muzza = Producto.objects.create(local=self.local, nombre="Muzzarella", precio=Decimal("8000"))
        self.agotada = Producto.objects.create(local=self.local, nombre="Napolitana", precio=Decimal("9000"), disponible=False)
        self.burger = Producto.objects.create(local=self.otro, nombre="Burger", precio=Decimal("7000"))


class ProcesarMensajeTests(BaseTest):
    def test_pedido_confirmado_crea_orden_con_precios_de_la_db(self):
        parser = FakeParser(respuesta_ia(pedido_confirmado=True, items=[{"producto_id": self.muzza.id, "cantidad": 2, "notas": ""}]))
        r = procesar_mensaje_entrante(self.local, "5491111", "sí, confirmo", wamid="w1", parser=parser)
        self.assertIsNotNone(r.orden)
        self.assertEqual(r.orden.total, Decimal("16000"))
        self.assertEqual(r.orden.numero, 1)
        self.assertIn("Pedido #1", r.respuesta)
        self.assertEqual(r.orden.cliente.nombre, "Ana")

    def test_delivery_suma_envio(self):
        parser = FakeParser(respuesta_ia(
            pedido_confirmado=True, tipo_entrega="delivery", direccion_entrega="Calle 1",
            items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}],
        ))
        r = procesar_mensaje_entrante(self.local, "5491111", "dale", parser=parser)
        self.assertEqual(r.orden.total, Decimal("8500"))

    def test_sin_confirmar_no_crea_orden(self):
        parser = FakeParser(respuesta_ia(items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}]))
        r = procesar_mensaje_entrante(self.local, "5491111", "quiero una muzza", parser=parser)
        self.assertIsNone(r.orden)
        self.assertEqual(r.respuesta, "¿Confirmás?")

    def test_resumen_previo_lo_calcula_el_backend(self):
        # Aunque la IA escriba un total equivocado, el cliente ve el calculado con precios de la DB
        parser = FakeParser(respuesta_ia(
            listo_para_confirmar=True, respuesta="Total: $1",
            tipo_entrega="delivery", direccion_entrega="Calle 1",
            items=[{"producto_id": self.muzza.id, "cantidad": 2, "notas": "sin aceitunas"}],
        ))
        r = procesar_mensaje_entrante(self.local, "5491111", "a Calle 1", parser=parser)
        self.assertIsNone(r.orden)
        self.assertNotIn("$1\n", r.respuesta)
        self.assertIn("2 x Muzzarella (sin aceitunas) — $16.000", r.respuesta)
        self.assertIn("Envío — $500", r.respuesta)
        self.assertIn("*Total: $16.500*", r.respuesta)
        self.assertIn("¿Confirmas el pedido?", r.respuesta)

    def test_resumen_y_comprobante_coinciden(self):
        ia = respuesta_ia(listo_para_confirmar=True, items=[{"producto_id": self.muzza.id, "cantidad": 3, "notas": ""}])
        resumen = procesar_mensaje_entrante(self.local, "5491111", "listo", parser=FakeParser(ia)).respuesta
        ia = {**ia, "pedido_confirmado": True}
        comprobante = procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia)).respuesta
        detalle = lambda txt: [l for l in txt.splitlines() if l.startswith(("•", "*Total"))]
        self.assertEqual(detalle(resumen), detalle(comprobante))

    def test_pedido_minimo_delivery_lo_valida_el_backend(self):
        self.local.pedido_minimo_delivery = Decimal("10000")
        self.local.save()
        ia = respuesta_ia(
            pedido_confirmado=True, tipo_entrega="delivery", direccion_entrega="Calle 1",
            items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}],
        )
        r = procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia))
        self.assertIsNone(r.orden)
        self.assertIn("pedido mínimo para delivery es $10.000", r.respuesta)
        # Para retiro no aplica el mínimo
        r = procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser({**ia, "tipo_entrega": "retiro"}))
        self.assertIsNotNone(r.orden)

    def test_menu_completo_lo_genera_el_backend(self):
        parser = FakeParser(respuesta_ia(intencion="consulta", enviar_menu=True, respuesta="Tenemos pizzas y más"))
        r = procesar_mensaje_entrante(self.local, "5491111", "me pasas el menú?", parser=parser)
        self.assertNotIn("Tenemos pizzas y más", r.respuesta)
        self.assertIn("• Muzzarella — $8.000", r.respuesta)
        self.assertNotIn("Napolitana", r.respuesta)  # agotada
        self.assertNotIn("Burger", r.respuesta)  # de otro local
        self.assertIn("Delivery: $500", r.respuesta)

    def test_sin_metodo_de_pago_lo_pregunta(self):
        ia = respuesta_ia(listo_para_confirmar=True, metodo_pago="indefinido",
                          items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}])
        r = procesar_mensaje_entrante(self.local, "5491111", "listo", parser=FakeParser(ia))
        self.assertIn("¿Cómo vas a pagar?", r.respuesta)
        self.assertIn("efectivo, transferencia o tarjeta de débito/crédito", r.respuesta)

    def test_metodo_no_aceptado(self):
        self.local.acepta_tarjeta = False
        self.local.save()
        ia = respuesta_ia(pedido_confirmado=True, metodo_pago="tarjeta",
                          items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}])
        r = procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia))
        self.assertIsNone(r.orden)
        self.assertIn("no aceptamos tarjeta", r.respuesta)

    def test_transferencia_envia_datos_bancarios_con_el_monto(self):
        self.local.datos_transferencia = "Banco X\nCta Cte 123-456"
        self.local.save()
        ia = respuesta_ia(pedido_confirmado=True, metodo_pago="transferencia",
                          items=[{"producto_id": self.muzza.id, "cantidad": 2, "notas": ""}])
        r = procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia))
        self.assertEqual(r.orden.metodo_pago, "transferencia")
        self.assertIn("🏦 Pago: transferencia", r.respuesta)
        self.assertIn("Cta Cte 123-456", r.respuesta)
        self.assertIn("*Monto: $16.000*", r.respuesta)

    def test_datos_transferencia_a_pedido(self):
        self.local.datos_transferencia = "Cta Cte 123-456"
        self.local.save()
        ia = respuesta_ia(intencion="consulta", enviar_datos_transferencia=True, respuesta="Cta 999 (inventada)")
        r = procesar_mensaje_entrante(self.local, "5491111", "a qué cuenta transfiero?", parser=FakeParser(ia))
        self.assertIn("Cta Cte 123-456", r.respuesta)
        self.assertNotIn("999", r.respuesta)

    def test_producto_de_otro_local_es_rechazado(self):
        parser = FakeParser(respuesta_ia(pedido_confirmado=True, items=[{"producto_id": self.burger.id, "cantidad": 1, "notas": ""}]))
        r = procesar_mensaje_entrante(self.local, "5491111", "confirmo", parser=parser)
        self.assertIsNone(r.orden)
        self.assertIn("no tenemos disponibles", r.respuesta)
        self.assertFalse(Orden.objects.exists())

    def test_producto_agotado_es_rechazado(self):
        parser = FakeParser(respuesta_ia(pedido_confirmado=True, items=[{"producto_id": self.agotada.id, "cantidad": 1, "notas": ""}]))
        r = procesar_mensaje_entrante(self.local, "5491111", "confirmo", parser=parser)
        self.assertIsNone(r.orden)
        self.assertIn("Napolitana", r.respuesta)

    def test_error_de_gemini_responde_mensaje_generico(self):
        r = procesar_mensaje_entrante(self.local, "5491111", "hola", parser=FakeParser(error=GeminiError("boom")))
        self.assertEqual(r.respuesta, RESPUESTA_ERROR_IA)

    def test_wamid_duplicado_se_ignora(self):
        parser = FakeParser(respuesta_ia())
        procesar_mensaje_entrante(self.local, "5491111", "hola", wamid="dup", parser=parser)
        r = procesar_mensaje_entrante(self.local, "5491111", "hola", wamid="dup", parser=parser)
        self.assertTrue(r.duplicado)
        self.assertEqual(len(parser.llamadas), 1)

    def test_historial_se_pasa_a_la_ia(self):
        parser = FakeParser(respuesta_ia())
        procesar_mensaje_entrante(self.local, "5491111", "quiero una muzza", parser=parser)
        procesar_mensaje_entrante(self.local, "5491111", "retiro", parser=parser)
        historial = parser.llamadas[1][2]
        self.assertEqual([m.texto for m in historial], ["quiero una muzza", "¿Confirmás?"])

    def test_clientes_separados_por_local(self):
        parser = FakeParser(respuesta_ia())
        procesar_mensaje_entrante(self.local, "5491111", "hola", parser=parser)
        procesar_mensaje_entrante(self.otro, "5491111", "hola", parser=parser)
        self.assertEqual(self.local.clientes.count(), 1)
        self.assertEqual(self.otro.clientes.count(), 1)


class PromptTests(BaseTest):
    def test_tiempos_no_informados_y_pedidos_abiertos(self):
        prompt = GeminiOrderParser.construir_system_prompt(self.local)
        self.assertIn("Tiempo estimado para retiro: NO INFORMADO", prompt)
        self.assertIn("NUNCA inventes tiempos", prompt)
        self.local.tiempo_retiro = "20 a 30 minutos"
        self.local.save()
        self.assertIn("Tiempo estimado para retiro: 20 a 30 minutos", GeminiOrderParser.construir_system_prompt(self.local))

    def test_comprobante_del_pedido_incluye_tiempo_estimado(self):
        self.local.tiempo_retiro = "20 a 30 minutos"
        self.local.save()
        ia = respuesta_ia(pedido_confirmado=True, items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}])
        r = procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia))
        self.assertIn("⏱️ Tiempo estimado: 20 a 30 minutos", r.respuesta)
        from .services import _describir_pedidos_abiertos
        contexto = _describir_pedidos_abiertos(self.local, r.orden.cliente)
        self.assertIn(f"#{r.orden.numero}", contexto)

    def test_prompt_solo_contiene_menu_del_local(self):
        prompt = GeminiOrderParser.construir_system_prompt(self.local)
        self.assertIn(f"[id={self.muzza.id}] Muzzarella", prompt)
        self.assertNotIn("Burger", prompt)
        self.assertNotIn(f"[id={self.agotada.id}]", prompt)


@override_settings(
    WHATSAPP_VERIFY_TOKEN="secreto",
    WHATSAPP_APP_SECRET="appsecret",
    WHATSAPP_SEND_REPLIES=False,
    WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False,
)
class WebhookTests(BaseTest):
    def payload(self, phone_number_id="111", texto="hola"):
        return {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"value": {
                "metadata": {"phone_number_id": phone_number_id},
                "contacts": [{"wa_id": "5491155", "profile": {"name": "Juan"}}],
                "messages": [{"from": "5491155", "id": "wamid.X", "type": "text", "text": {"body": texto}}],
            }}]}],
        }

    def post(self, data, firmar=True):
        body = json.dumps(data).encode()
        headers = {}
        if firmar:
            headers["HTTP_X_HUB_SIGNATURE_256"] = "sha256=" + hmac.new(b"appsecret", body, hashlib.sha256).hexdigest()
        return self.client.post("/webhooks/whatsapp/", body, content_type="application/json", **headers)

    def test_verificacion_get(self):
        r = self.client.get("/webhooks/whatsapp/", {"hub.mode": "subscribe", "hub.verify_token": "secreto", "hub.challenge": "123"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"123")
        r = self.client.get("/webhooks/whatsapp/", {"hub.mode": "subscribe", "hub.verify_token": "mal", "hub.challenge": "123"})
        self.assertEqual(r.status_code, 403)

    def test_firma_invalida(self):
        self.assertEqual(self.post(self.payload(), firmar=False).status_code, 403)

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="¡Hola Juan!"))
    def test_mensaje_ruteado_al_local_correcto(self, mock_ia):
        r = self.post(self.payload("111"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(mock_ia.call_args.args[0], self.local.id)
        cliente = self.local.clientes.get()
        self.assertEqual(cliente.nombre, "Juan")
        self.assertEqual(Mensaje.objects.filter(local=self.local).count(), 2)

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_local_desconocido_responde_200_sin_procesar(self, mock_ia):
        self.assertEqual(self.post(self.payload("999")).status_code, 200)
        mock_ia.assert_not_called()


class ApiTests(BaseTest):
    def test_usuario_solo_ve_ordenes_de_su_local(self):
        user = User.objects.create_user("dueño_a", password="x")
        self.local.usuarios.add(user)
        for local, producto in [(self.local, self.muzza), (self.otro, self.burger)]:
            parser = FakeParser(respuesta_ia(pedido_confirmado=True, items=[{"producto_id": producto.id, "cantidad": 1, "notas": ""}]))
            procesar_mensaje_entrante(local, "5491111", "ok", parser=parser)

        api = APIClient()
        api.force_authenticate(user)
        data = api.get("/api/ordenes/").json()
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["results"][0]["local"], self.local.id)

        orden_ajena = Orden.objects.get(local=self.otro)
        self.assertEqual(api.post(f"/api/ordenes/{orden_ajena.id}/imprimir/").status_code, 404)
        # Aun con la configuración desbloqueada, no puede crear productos en otro local
        from .permisos import generar_token_config
        api.credentials(HTTP_X_CONFIG_TOKEN=generar_token_config(user))
        self.assertEqual(api.post(f"/api/productos/", {"local": self.otro.id, "nombre": "X", "precio": "1"}).status_code, 400)


class PanelApiTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user("dueño", password="x")
        self.local.usuarios.add(self.user)
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def orden(self, tipo="retiro", cantidad=1):
        ia = respuesta_ia(
            pedido_confirmado=True, tipo_entrega=tipo, direccion_entrega="Calle 1",
            items=[{"producto_id": self.muzza.id, "cantidad": cantidad, "notas": ""}],
        )
        return procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia)).orden

    def patch(self, orden, estado):
        return self.api.patch(f"/api/ordenes/{orden.id}/", {"estado": estado}, format="json")

    def test_cierre_segun_tipo_de_entrega(self):
        retiro, delivery = self.orden("retiro"), self.orden("delivery")
        self.assertEqual(self.patch(retiro, "enviado").status_code, 400)
        self.assertEqual(self.patch(delivery, "retirado").status_code, 400)
        self.assertEqual(self.patch(retiro, "retirado").status_code, 200)
        self.assertEqual(self.patch(delivery, "enviado").status_code, 200)
        retiro.refresh_from_db()
        self.assertIsNotNone(retiro.cerrado)

    def test_reabrir_para_deshacer(self):
        o = self.orden()
        self.patch(o, "cancelado")
        self.assertEqual(self.patch(o, "retirado").status_code, 400)  # cerrada: solo se reabre
        self.assertEqual(self.patch(o, "pendiente").status_code, 200)
        o.refresh_from_db()
        self.assertIsNone(o.cerrado)

    def test_activos_y_cerrados(self):
        a, b, c = self.orden(), self.orden(), self.orden()
        self.patch(b, "retirado")
        activos = self.api.get("/api/ordenes/?estado=activos").json()["results"]
        self.assertEqual([o["numero"] for o in activos], [a.numero, c.numero])  # más antiguo primero
        cerrados = self.api.get("/api/ordenes/?estado=cerrados").json()["results"]
        self.assertEqual([o["numero"] for o in cerrados], [b.numero])

    def test_resumen_excluye_cancelados(self):
        a, b, c = self.orden(cantidad=1), self.orden(cantidad=2), self.orden(cantidad=3)
        self.patch(a, "retirado")
        self.patch(b, "retirado")
        self.patch(c, "cancelado")
        hoy = timezone.localdate().isoformat()
        r = self.api.get(f"/api/ordenes/resumen/?estado=cerrados&desde={hoy}&hasta={hoy}").json()
        self.assertEqual(Decimal(r["total_vendido"]), Decimal("24000"))
        self.assertEqual(r["pedidos_vendidos"], 2)
        self.assertEqual(r["por_estado"]["cancelado"], 1)

    def test_fecha_invalida(self):
        self.assertEqual(self.api.get("/api/ordenes/?desde=ayer").status_code, 400)

    def test_me(self):
        r = self.api.get("/api/me/").json()
        self.assertEqual([l["id"] for l in r["locales"]], [self.local.id])

    @override_settings(SOPORTE_TELEFONO="+56911112222")
    def test_me_incluye_telefono_soporte(self):
        self.assertEqual(self.api.get("/api/me/").json()["soporte_telefono"], "+56911112222")


class FormatoPrecioTests(TestCase):
    def test_formato_chileno(self):
        self.assertEqual(formatear_precio(Decimal("8500.00")), "$8.500")
        self.assertEqual(formatear_precio(Decimal("1234567")), "$1.234.567")
        self.assertEqual(formatear_precio(Decimal("990")), "$990")
        self.assertEqual(formatear_precio(Decimal("1500.50")), "$1.500,50")


class WhatsAppUtilsTests(TestCase):
    def test_normalizar_destinatario(self):
        self.assertEqual(normalizar_destinatario("5491122334455"), "541122334455")
        self.assertEqual(normalizar_destinatario("5215512345678"), "525512345678")
        self.assertEqual(normalizar_destinatario("34612345678"), "34612345678")


MEDIA_TEST = tempfile.mkdtemp(prefix="comandabot-test-media-")


@override_settings(MEDIA_ROOT=MEDIA_TEST)
class AdjuntosTests(BaseTest):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(MEDIA_TEST, ignore_errors=True)
        super().tearDownClass()

    def orden_transferencia(self, cantidad=1):
        ia = respuesta_ia(pedido_confirmado=True, metodo_pago="transferencia",
                          items=[{"producto_id": self.muzza.id, "cantidad": cantidad, "notas": ""}])
        return procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia)).orden

    def enviar_comprobante(self, monto):
        ia = respuesta_ia(intencion="otro", respuesta="Gracias", comprobante={
            "es_comprobante": True, "monto": Decimal(monto) if monto else None, "fecha": "05/11", "banco": "BancoEstado", "destinatario": "Pizzería"})
        adjunto = Adjunto(datos=b"%PDF-fake", mime_type="application/pdf", tipo="documento", nombre="c.pdf")
        parser = FakeParser(ia)
        r = procesar_mensaje_entrante(self.local, "5491111", "", adjunto=adjunto, parser=parser)
        return r, parser

    def test_nota_de_voz_se_guarda_transcrita(self):
        ia = respuesta_ia(transcripcion="quiero una muzza para retirar", respuesta="¿Cómo pagas?")
        adjunto = Adjunto(datos=b"OggS", mime_type="audio/ogg", tipo="audio")
        parser = FakeParser(ia)
        procesar_mensaje_entrante(self.local, "5491111", "", wamid="w-audio", adjunto=adjunto, parser=parser)
        self.assertIs(parser.adjunto, adjunto)
        m = Mensaje.objects.get(wamid="w-audio")
        self.assertEqual(m.tipo, "audio")
        self.assertEqual(m.texto, "🎤 quiero una muzza para retirar")

    def test_comprobante_se_asocia_al_pedido_y_coincide(self):
        orden = self.orden_transferencia(cantidad=2)  # $16.000
        r, _ = self.enviar_comprobante("16000")
        self.assertEqual(r.comprobante.orden, orden)
        self.assertTrue(r.comprobante.coincide_monto)
        self.assertIn("por $16.000 para el pedido #1 ✅", r.respuesta)
        self.assertTrue(r.comprobante.archivo.read().startswith(b"%PDF"))
        self.assertIsNone(r.orden)  # no crea pedidos nuevos

    def test_comprobante_con_monto_distinto(self):
        self.orden_transferencia(cantidad=2)
        r, _ = self.enviar_comprobante("10000")
        self.assertFalse(r.comprobante.coincide_monto)
        self.assertIn("pero el total del pedido #1 es $16.000", r.respuesta)

    def test_comprobante_sin_pedido(self):
        r, _ = self.enviar_comprobante("5000")
        self.assertIsNone(r.comprobante.orden)
        self.assertIn("No encontramos un pedido", r.respuesta)

    def test_archivo_solo_para_usuarios_del_local(self):
        self.orden_transferencia()
        r, _ = self.enviar_comprobante("8000")
        dueño, ajeno = User.objects.create_user("a", password="x"), User.objects.create_user("b", password="x")
        self.local.usuarios.add(dueño)
        self.otro.usuarios.add(ajeno)
        api = APIClient()
        api.force_authenticate(ajeno)
        self.assertEqual(api.get(f"/api/comprobantes/{r.comprobante.id}/archivo/").status_code, 404)
        api.force_authenticate(dueño)
        resp = api.get(f"/api/comprobantes/{r.comprobante.id}/archivo/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b"".join(resp.streaming_content), b"%PDF-fake")
        orden = api.get("/api/ordenes/?estado=activos").json()["results"][0]
        self.assertEqual(orden["comprobantes"][0]["coincide_monto"], True)


@override_settings(
    WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True, WHATSAPP_SEND_REPLIES=False, WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False, MEDIA_ROOT=MEDIA_TEST
)
class WebhookMediaTests(BaseTest):
    def post(self, mensaje):
        payload = {"entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": "111"},
            "contacts": [{"wa_id": "5491155", "profile": {"name": "Juan"}}],
            "messages": [{"from": "5491155", "id": "wamid.M", **mensaje}],
        }}]}]}
        return self.client.post("/webhooks/whatsapp/", json.dumps(payload), content_type="application/json")

    @patch("comandas.views.whatsapp.enviar_texto")
    @patch("comandas.services.GeminiOrderParser.interpretar")
    @patch("comandas.views.whatsapp.descargar_media")
    def test_audio_se_descarga_y_pasa_a_gemini(self, descargar, interpretar, enviar):
        descargar.return_value = Adjunto(datos=b"OggS", mime_type="audio/ogg", tipo="audio")
        interpretar.return_value = respuesta_ia(transcripcion="hola", respuesta="¡Hola!")
        self.post({"type": "audio", "audio": {"id": "MEDIA1", "mime_type": "audio/ogg; codecs=opus", "voice": True}})
        self.assertEqual(descargar.call_args.args[1].media_id, "MEDIA1")
        self.assertEqual(interpretar.call_args.kwargs["adjunto"].tipo, "audio")
        enviar.assert_called_once()
        self.assertEqual(enviar.call_args.args[2], "¡Hola!")

    @patch("comandas.views.whatsapp.enviar_texto")
    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_sticker_no_soportado(self, interpretar, enviar):
        self.post({"type": "sticker", "sticker": {"id": "S1", "mime_type": "image/webp"}})
        interpretar.assert_not_called()
        self.assertIn("notas de voz, fotos y PDF", enviar.call_args.args[2])


@override_settings(WHATSAPP_SEND_REPLIES=False, MEDIA_ROOT=MEDIA_TEST)
class AtencionHumanaTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user("cajero", password="x")
        self.local.usuarios.add(self.user)
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def mensaje(self, texto, **ia):
        parser = FakeParser(respuesta_ia(**ia))
        return procesar_mensaje_entrante(self.local, "56911", texto, parser=parser), parser

    def test_pide_humano_pausa_el_bot_y_avisa(self):
        r, _ = self.mensaje("quiero hablar con alguien", intencion="otro", atencion_humana="solicitada",
                            motivo_atencion="Quiere hablar con el encargado")
        self.assertIn("Una persona te responderá", r.respuesta)
        cliente = self.local.clientes.get(telefono="56911")
        self.assertTrue(cliente.necesita_humano)
        self.assertTrue(cliente.bot_pausado)
        self.assertEqual(cliente.motivo_atencion, "Quiere hablar con el encargado")
        # Mientras está pausado el bot no llama a la IA ni responde
        r2, parser = self.mensaje("hola?")
        self.assertIsNone(r2.respuesta)
        self.assertTrue(r2.para_humano)
        self.assertEqual(parser.llamadas, [])

    def test_consulta_sin_respuesta_avisa_pero_no_pausa(self):
        r, _ = self.mensaje("tienen opciones sin gluten?", intencion="consulta",
                            atencion_humana="consulta_sin_respuesta", motivo_atencion="Pregunta por sin gluten")
        cliente = self.local.clientes.get(telefono="56911")
        self.assertTrue(cliente.necesita_humano)
        self.assertFalse(cliente.bot_pausado)
        self.assertIn("ya le avisé al equipo", r.respuesta)

    def test_aviso_se_agrega_al_resumen_del_codigo(self):
        r, _ = self.mensaje("listo, y tienen sin gluten?", listo_para_confirmar=True, atencion_humana="consulta_sin_respuesta",
                            items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}])
        self.assertIn("*Total: $8.000*", r.respuesta)
        self.assertIn("ya le avisé al equipo", r.respuesta)

    def test_falla_de_gemini_pide_atencion(self):
        procesar_mensaje_entrante(self.local, "56911", "hola", parser=FakeParser(error=GeminiError("x")))
        self.assertTrue(self.local.clientes.get(telefono="56911").necesita_humano)

    def test_api_atencion_responder_y_resolver(self):
        self.mensaje("quiero hablar con alguien", atencion_humana="solicitada")
        cliente = self.local.clientes.get(telefono="56911")
        pendientes = self.api.get(f"/api/conversaciones/atencion/?local={self.local.id}").json()
        self.assertEqual([c["id"] for c in pendientes], [cliente.id])

        with patch("comandas.views.whatsapp.enviar_texto") as enviar:
            from .whatsapp import ResultadoEnvio
            enviar.return_value = ResultadoEnvio(ok=True, wamid="wamid.HUMANO")
            r = self.api.post(f"/api/conversaciones/{cliente.id}/responder/", {"texto": "Hola, soy Ana del local"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["autor"], "cajero")
        cliente.refresh_from_db()
        self.assertFalse(cliente.necesita_humano)
        self.assertTrue(cliente.bot_pausado)  # sigue en manos de la persona

        hilo = self.api.get(f"/api/conversaciones/{cliente.id}/mensajes/").json()
        self.assertEqual([m["autor"] for m in hilo], ["cliente", "bot", "cajero"])

        self.api.post(f"/api/conversaciones/{cliente.id}/resolver/")
        cliente.refresh_from_db()
        self.assertFalse(cliente.bot_pausado)

    def test_error_de_envio_se_informa(self):
        self.mensaje("hola")
        cliente = self.local.clientes.get(telefono="56911")
        r = self.api.post(f"/api/conversaciones/{cliente.id}/responder/", {"texto": "hola"}, format="json")
        self.assertEqual(r.status_code, 502)
        self.assertIn("deshabilitado", r.json()["error_envio"])

    def test_no_leidos_y_aislamiento(self):
        self.mensaje("hola")
        self.mensaje("sigo aquí")
        lista = self.api.get(f"/api/conversaciones/?local={self.local.id}").json()
        self.assertEqual(lista[0]["no_leidos"], 2)
        self.api.post(f"/api/conversaciones/{lista[0]['id']}/leido/")
        self.assertEqual(self.api.get(f"/api/conversaciones/?local={self.local.id}").json()[0]["no_leidos"], 0)
        # Conversación de otro local: invisible
        procesar_mensaje_entrante(self.otro, "56922", "hola", parser=FakeParser(respuesta_ia()))
        ajena = self.otro.clientes.get()
        self.assertEqual(self.api.get(f"/api/conversaciones/{ajena.id}/mensajes/").status_code, 404)

    def test_adjunto_queda_en_el_chat(self):
        adjunto = Adjunto(datos=b"OggS-audio", mime_type="audio/ogg", tipo="audio", nombre="a.ogg")
        procesar_mensaje_entrante(self.local, "56911", "", adjunto=adjunto,
                                  parser=FakeParser(respuesta_ia(transcripcion="hola")))
        m = Mensaje.objects.get(tipo="audio")
        r = self.api.get(f"/api/mensajes/{m.id}/archivo/")
        self.assertEqual(b"".join(r.streaming_content), b"OggS-audio")


class HorarioTests(BaseTest):
    def momento(self, texto):
        """'2026-11-03 20:00' (martes) en la zona horaria del sistema."""
        return timezone.make_aware(datetime.strptime(texto, "%Y-%m-%d %H:%M"))

    def test_horario_normal_y_cruce_de_medianoche(self):
        self.local.horario_semanal = {
            "lun": {"abierto": False, "desde": "19:00", "hasta": "00:00"},
            "mar": {"abierto": True, "desde": "19:00", "hasta": "02:00"},
            "mie": {"abierto": True, "desde": "12:00", "hasta": "15:00"},
        }
        abierto = lambda t: self.local.esta_abierto(self.momento(t))
        self.assertFalse(abierto("2026-11-02 20:00"))  # lunes cerrado
        self.assertTrue(abierto("2026-11-03 20:00"))  # martes 20:00
        self.assertTrue(abierto("2026-11-04 01:30"))  # turno del martes que sigue el miércoles
        self.assertFalse(abierto("2026-11-04 02:00"))
        self.assertTrue(abierto("2026-11-04 13:00"))  # miércoles mediodía
        self.assertFalse(abierto("2026-11-04 16:00"))

    def test_horario_texto_agrupa_dias(self):
        self.local.horario_semanal = {d: {"abierto": True, "desde": "19:00", "hasta": "00:00"} for d in
                                      ["mar", "mie", "jue", "vie", "sab", "dom"]}
        self.local.horario_semanal["lun"] = {"abierto": False, "desde": "19:00", "hasta": "00:00"}
        self.assertEqual(self.local.horario_texto(), "Lunes: cerrado · Martes a Domingo: 19:00 a 00:00")

    def test_cerrado_no_confirma_pedidos(self):
        self.local.horario_semanal = {d: {"abierto": False, "desde": "12:00", "hasta": "13:00"} for d in
                                      ["lun", "mar", "mie", "jue", "vie", "sab", "dom"]}
        self.local.save()
        ia = respuesta_ia(pedido_confirmado=True, items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}])
        r = procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia))
        self.assertIsNone(r.orden)
        self.assertIn("Ahora estamos cerrados", r.respuesta)

    def test_bot_apagado_deriva_todo(self):
        self.local.bot_activo = False
        self.local.save()
        parser = FakeParser(respuesta_ia())
        r = procesar_mensaje_entrante(self.local, "5491111", "hola", parser=parser)
        self.assertIsNone(r.respuesta)
        self.assertEqual(parser.llamadas, [])
        self.assertTrue(self.local.clientes.get().necesita_humano)

    def test_personalidad_editable_en_el_prompt(self):
        self.local.instrucciones_bot = "Habla como pirata."
        self.assertIn("Habla como pirata.", GeminiOrderParser.construir_system_prompt(self.local))


class ConfiguracionTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.dueño = User.objects.create_user("dueña_a", password="x")
        self.local.usuarios.add(self.dueño)
        self.api = APIClient()
        self.api.force_authenticate(self.dueño)
        token = self.api.post("/api/auth/desbloquear-config/", {"password": "x"}, format="json").json()["token"]
        self.api.credentials(HTTP_X_CONFIG_TOKEN=token)

    def test_dueño_edita_su_local_pero_no_lo_tecnico(self):
        r = self.api.patch(f"/api/locales/{self.local.id}/", {
            "nombre": "Pizzería A2", "instrucciones_bot": "Sé muy formal.", "hace_delivery": False,
            "whatsapp_phone_number_id": "HACKEADO", "slug": "otro",
        }, format="json")
        self.assertEqual(r.status_code, 200)
        self.local.refresh_from_db()
        self.assertEqual(self.local.nombre, "Pizzería A2")
        self.assertEqual(self.local.instrucciones_bot, "Sé muy formal.")
        self.assertFalse(self.local.hace_delivery)
        self.assertEqual(self.local.whatsapp_phone_number_id, "111")  # ignorado
        self.assertEqual(self.local.slug, "a")
        self.assertNotIn("whatsapp_access_token", r.json())

    def test_no_puede_ver_ni_editar_otro_local(self):
        self.assertEqual(self.api.get(f"/api/locales/{self.otro.id}/").status_code, 404)
        self.assertEqual(self.api.patch(f"/api/locales/{self.otro.id}/", {"nombre": "x"}, format="json").status_code, 404)
        self.assertEqual(self.api.get(f"/api/productos/?local={self.otro.id}").json(), [])

    def test_validaciones(self):
        url = f"/api/locales/{self.local.id}/"
        sin_pagos = {"acepta_efectivo": False, "acepta_transferencia": False, "acepta_tarjeta": False}
        self.assertEqual(self.api.patch(url, sin_pagos, format="json").status_code, 400)
        mal_horario = {"horario_semanal": {"lun": {"abierto": True, "desde": "25:00", "hasta": "02:00"}}}
        self.assertEqual(self.api.patch(url, mal_horario, format="json").status_code, 400)
        self.assertEqual(self.api.patch(url, {"costo_envio": "-1"}, format="json").status_code, 400)

    def test_crud_de_productos(self):
        r = self.api.post("/api/productos/", {"local": self.local.id, "nombre": " Calzone ", "precio": "9500"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["nombre"], "Calzone")
        self.assertEqual(self.api.get(f"/api/productos/?local={self.local.id}").status_code, 200)
        repetido = self.api.post("/api/productos/", {"local": self.local.id, "nombre": "calzone", "precio": "1"}, format="json")
        self.assertEqual(repetido.status_code, 400)
        self.assertEqual(self.api.post("/api/productos/", {"local": self.local.id, "nombre": "X", "precio": "-5"}, format="json").status_code, 400)
        pid = r.json()["id"]
        self.assertEqual(self.api.patch(f"/api/productos/{pid}/", {"disponible": False}, format="json").status_code, 200)
        self.assertEqual(self.api.delete(f"/api/productos/{pid}/").status_code, 204)
        # Producto ajeno: no se puede tocar
        self.assertEqual(self.api.delete(f"/api/productos/{self.burger.id}/").status_code, 404)

    def test_local_nuevo_trae_valores_por_defecto(self):
        from io import StringIO

        from django.core.management import call_command

        salida = StringIO()
        call_command("crear_local", nombre="Sushi Nuevo", usuario="sushi", stdout=salida)
        local = Local.objects.get(slug="sushi-nuevo")
        self.assertIn("español de Chile", local.instrucciones_bot)
        self.assertTrue(local.reglas)
        self.assertEqual(len(local.horario_semanal), 7)
        self.assertTrue(local.usuarios.filter(username="sushi", is_staff=False).exists())
        self.assertIn("Contraseña:", salida.getvalue())


class BloqueoConfiguracionTests(BaseTest):
    def setUp(self):
        super().setUp()
        cache.clear()  # contador del límite de intentos
        self.empleado_con_sesion = User.objects.create_user("tablet", password="clave-dueño")
        self.local.usuarios.add(self.empleado_con_sesion)
        self.api = APIClient()
        self.api.force_authenticate(self.empleado_con_sesion)

    def test_sin_contraseña_no_se_modifica_nada(self):
        r = self.api.patch(f"/api/locales/{self.local.id}/", {"nombre": "Hackeado"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "config_bloqueada")
        self.assertEqual(self.api.post("/api/productos/", {"local": self.local.id, "nombre": "X", "precio": "1"}, format="json").status_code, 403)
        self.assertEqual(self.api.delete(f"/api/productos/{self.muzza.id}/").status_code, 403)
        # Leer y operar el día a día sí se puede
        self.assertEqual(self.api.get(f"/api/locales/{self.local.id}/").status_code, 200)
        self.assertEqual(self.api.get(f"/api/ordenes/?estado=activos").status_code, 200)

    def test_contraseña_incorrecta_y_token_ajeno_o_vencido(self):
        r = self.api.post("/api/auth/desbloquear-config/", {"password": "adivinando"}, format="json")
        self.assertEqual(r.status_code, 400)
        # Token de otro usuario no sirve
        from .permisos import generar_token_config
        otro = User.objects.create_user("otro", password="x")
        self.api.credentials(HTTP_X_CONFIG_TOKEN=generar_token_config(otro))
        self.assertEqual(self.api.patch(f"/api/locales/{self.local.id}/", {"nombre": "x"}, format="json").status_code, 403)
        # Token vencido
        token = generar_token_config(self.empleado_con_sesion)
        self.api.credentials(HTTP_X_CONFIG_TOKEN=token)
        with override_settings(CONFIG_DESBLOQUEO_MINUTOS=0):
            import time
            time.sleep(1)
            self.assertEqual(self.api.patch(f"/api/locales/{self.local.id}/", {"nombre": "x"}, format="json").status_code, 403)
        self.assertEqual(self.api.patch(f"/api/locales/{self.local.id}/", {"nombre": "Ok"}, format="json").status_code, 200)

    def test_limite_de_intentos(self):
        codigos = [self.api.post("/api/auth/desbloquear-config/", {"password": "mal"}, format="json").status_code for _ in range(6)]
        self.assertEqual(codigos[-1], 429)


class RecuperacionBotTests(BaseTest):
    def test_aviso_por_falla_se_retira_cuando_el_bot_responde(self):
        procesar_mensaje_entrante(self.local, "56911", "hola", parser=FakeParser(error=GeminiError("429")))
        cliente = self.local.clientes.get()
        self.assertTrue(cliente.necesita_humano)
        procesar_mensaje_entrante(self.local, "56911", "hola", parser=FakeParser(respuesta_ia(respuesta="¡Hola!")))
        cliente.refresh_from_db()
        self.assertFalse(cliente.necesita_humano)

    def test_pedido_de_persona_no_se_retira_solo(self):
        procesar_mensaje_entrante(self.local, "56911", "quiero consultar algo raro",
                                  parser=FakeParser(respuesta_ia(atencion_humana="consulta_sin_respuesta", motivo_atencion="Pregunta X")))
        procesar_mensaje_entrante(self.local, "56911", "y el menú?", parser=FakeParser(respuesta_ia(enviar_menu=True)))
        self.assertTrue(self.local.clientes.get().necesita_humano)


PNG_1x1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


@override_settings(MEDIA_ROOT=MEDIA_TEST, WHATSAPP_SEND_REPLIES=True)
class MenuDesdeFotosTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.dueño = User.objects.create_user("dueño_menu", password="x")
        self.local.usuarios.add(self.dueño)
        self.api = APIClient()
        self.api.force_authenticate(self.dueño)
        from .permisos import generar_token_config
        self.token = generar_token_config(self.dueño)

    def desbloquear(self):
        self.api.credentials(HTTP_X_CONFIG_TOKEN=self.token)

    def subir_foto(self, nombre="carta.png", contenido=PNG_1x1, tipo="image/png"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(nombre, contenido, content_type=tipo)

    @patch("comandas.views.GeminiOrderParser.extraer_menu")
    def test_importar_muestra_vista_previa_sin_guardar(self, extraer):
        extraer.return_value = {"productos": [
            {"nombre": "muzzarella", "precio": 8500, "categoria": "Pizzas", "descripcion": ""},  # existe a $8.000
            {"nombre": "Calzone", "precio": 9900, "categoria": "Pizzas", "descripcion": "Relleno"},
        ], "advertencias": ["Precio de la fugazzeta ilegible"]}
        url = f"/api/locales/{self.local.id}/importar_menu/"
        self.assertEqual(self.api.post(url, {"archivos": self.subir_foto()}, format="multipart").status_code, 403)
        self.desbloquear()
        r = self.api.post(url, {"archivos": self.subir_foto()}, format="multipart").json()
        estados = {p["nombre"]: p["estado"] for p in r["productos"]}
        self.assertEqual(estados, {"muzzarella": "actualiza_precio", "Calzone": "nuevo"})
        self.assertEqual(r["advertencias"], ["Precio de la fugazzeta ilegible"])
        self.assertFalse(Producto.objects.filter(nombre="Calzone").exists())  # todavía no se guarda

    def test_aplicar_importacion(self):
        self.desbloquear()
        url = f"/api/locales/{self.local.id}/aplicar_importacion/"
        r = self.api.post(url, {"productos": [
            {"nombre": "Muzzarella", "precio": "8500", "categoria": "Pizzas"},
            {"nombre": "Calzone", "precio": "9900", "categoria": "Pizzas", "descripcion": "Relleno"},
        ]}, format="json")
        self.assertEqual(r.json(), {"creados": 1, "actualizados": 1})
        self.muzza.refresh_from_db()
        self.assertEqual(self.muzza.precio, Decimal("8500"))
        self.assertTrue(Producto.objects.filter(local=self.local, nombre="Calzone").exists())
        repetidos = {"productos": [{"nombre": "X", "precio": "1"}, {"nombre": "x", "precio": "2"}]}
        self.assertEqual(self.api.post(url, repetidos, format="json").status_code, 400)

    def test_imagenes_del_menu_validacion_y_aislamiento(self):
        self.desbloquear()
        pdf = self.subir_foto("carta.pdf", b"%PDF", "application/pdf")
        self.assertEqual(self.api.post("/api/imagenes-menu/", {"local": self.local.id, "archivo": pdf}, format="multipart").status_code, 400)
        r = self.api.post("/api/imagenes-menu/", {"local": self.local.id, "archivo": self.subir_foto()}, format="multipart")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.api.post("/api/imagenes-menu/", {"local": self.otro.id, "archivo": self.subir_foto()}, format="multipart").status_code, 400)
        self.assertEqual(len(self.api.get(f"/api/imagenes-menu/?local={self.local.id}").json()), 1)

    @patch("comandas.whatsapp.enviar_texto")
    @patch("comandas.whatsapp.enviar_imagen")
    @patch("comandas.whatsapp.subir_media", return_value="MEDIA-123")
    def test_bot_envia_las_imagenes_del_menu(self, subir, enviar_imagen, enviar_texto):
        from django.core.files.base import ContentFile
        from .models import ImagenMenu
        from .whatsapp import ResultadoEnvio
        enviar_imagen.return_value = ResultadoEnvio(ok=True)
        imagen = ImagenMenu(local=self.local, mime_type="image/png")
        imagen.archivo.save("carta.png", ContentFile(PNG_1x1))
        self.local.envio_menu = "imagenes"
        self.local.save()

        r = procesar_mensaje_entrante(self.local, "56911", "el menú?", parser=FakeParser(respuesta_ia(enviar_menu=True)))
        self.assertEqual(r.imagenes, [imagen])
        self.assertIn("Este es el menú de Pizzería A 👆", r.respuesta)
        self.assertNotIn("Muzzarella —", r.respuesta)  # solo imágenes: sin la lista de texto

        from .services import enviar_imagenes_menu
        enviar_imagenes_menu(self.local, "56911", r.imagenes)
        enviar_imagenes_menu(self.local, "56911", r.imagenes)
        subir.assert_called_once()  # el media_id se reutiliza
        self.assertEqual(enviar_imagen.call_count, 2)
        self.assertEqual(enviar_imagen.call_args.args[2], "MEDIA-123")

        # Modo "ambos": imágenes + lista de texto
        self.local.envio_menu = "ambos"
        self.local.save()
        r = procesar_mensaje_entrante(self.local, "56911", "menú", parser=FakeParser(respuesta_ia(enviar_menu=True)))
        self.assertIn("• Muzzarella — $8.000", r.respuesta)


class NotasPedidoTests(TestCase):
    def test_notas_no_piden_repetir_el_medio_de_pago(self):
        # El medio de pago tiene su propio campo: si las notas lo piden, sale dos veces en el pedido
        from .services import RESPUESTA_SCHEMA
        descripcion = RESPUESTA_SCHEMA["properties"]["notas"]["description"]
        self.assertIn("NO repitas medio de pago", descripcion)
        self.assertNotIn("(medio de pago", descripcion)


class UnificarCategoriaTests(TestCase):
    def test_unifica_con_existentes(self):
        from .services import _unificar_categoria
        self.assertEqual(_unificar_categoria("ROLLS (10 piezas)", {"Rolls"}), "Rolls")
        self.assertEqual(_unificar_categoria("pizzas", {"Pizzas"}), "Pizzas")
        self.assertEqual(_unificar_categoria("HANDROLLS", {"Rolls"}), "Handrolls")
        self.assertEqual(_unificar_categoria("", {"Rolls"}), "")


@override_settings(MEDIA_ROOT=MEDIA_TEST)
class MenuAlSaludarTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.local.menu_al_saludar = True
        self.local.save()

    def hablar(self, texto, **ia):
        parser = FakeParser(respuesta_ia(**{"intencion": "saludo", "respuesta": "¡Hola! Soy el bot de Pizzería A.", **ia}))
        return procesar_mensaje_entrante(self.local, "56977", texto, parser=parser), parser

    def test_conversacion_nueva_saluda_y_manda_el_menu(self):
        r, parser = self.hablar("hola")
        self.assertTrue(parser.primera_vez)
        self.assertTrue(r.respuesta.startswith("¡Hola! Soy el bot de Pizzería A."))
        self.assertIn("• Muzzarella — $8.000", r.respuesta)
        # Segundo mensaje de la misma conversación: ya no
        r, parser = self.hablar("hola de nuevo")
        self.assertFalse(parser.primera_vez)
        self.assertNotIn("Muzzarella", r.respuesta)

    def test_no_si_ya_pide_algo_concreto_o_reclama(self):
        r, _ = self.hablar("2 muzzas", intencion="pedido", items=[{"producto_id": self.muzza.id, "cantidad": 2, "notas": ""}])
        self.assertNotIn("• Muzzarella —", r.respuesta)
        Mensaje.objects.all().delete()
        r, _ = self.hablar("quiero hablar con el dueño", intencion="otro", atencion_humana="solicitada")
        self.assertNotIn("Muzzarella", r.respuesta)

    def test_vuelve_a_mandarlo_tras_varias_horas(self):
        self.hablar("hola")
        Mensaje.objects.update(creado=timezone.now() - timezone.timedelta(hours=13))
        r, _ = self.hablar("hola, buenas")
        self.assertIn("• Muzzarella —", r.respuesta)

    def test_si_el_primer_mensaje_fallo_igual_manda_el_menu(self):
        from .services import RESPUESTA_ERROR_IA
        cliente = Cliente.objects.create(local=self.local, telefono="56977")
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="in", texto="hola")
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="out", texto=RESPUESTA_ERROR_IA)
        # Una persona respondió desde Chats: tampoco cuenta como saludo del bot
        persona = User.objects.create_user("cajero", password="x")
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="out", texto="hola!", usuario=persona)
        r, parser = self.hablar("hola que tal")
        self.assertTrue(parser.primera_vez)
        self.assertIn("• Muzzarella — $8.000", r.respuesta)

    def test_opcion_desactivada(self):
        self.local.menu_al_saludar = False
        self.local.save()
        r, parser = self.hablar("hola")
        self.assertFalse(parser.primera_vez)
        self.assertEqual(r.respuesta, "¡Hola! Soy el bot de Pizzería A.")

    def test_con_imagenes_saluda_antes(self):
        from django.core.files.base import ContentFile
        from .models import ImagenMenu
        imagen = ImagenMenu(local=self.local, mime_type="image/png")
        imagen.archivo.save("c.png", ContentFile(PNG_1x1))
        self.local.envio_menu = "imagenes"
        self.local.save()
        r, _ = self.hablar("hola")
        self.assertEqual(r.respuesta_previa, "¡Hola! Soy el bot de Pizzería A.")
        self.assertEqual(r.imagenes, [imagen])
        self.assertIn("Este es el menú", r.respuesta)


@override_settings(MEDIA_ROOT=MEDIA_TEST)
class BienvenidaConMenuPedidoTests(BaseTest):
    def test_si_gemini_ya_pidio_el_menu_igual_saluda(self):
        self.local.menu_al_saludar = True
        self.local.save()
        ia = respuesta_ia(intencion="pedido", enviar_menu=True, respuesta="¡Hola! Soy el bot de Pizzería A 🍕")
        r = procesar_mensaje_entrante(self.local, "56988", "quiero pedir", parser=FakeParser(ia))
        self.assertTrue(r.respuesta.startswith("¡Hola! Soy el bot de Pizzería A 🍕"))
        self.assertIn("• Muzzarella — $8.000", r.respuesta)


class PedidosPorEncargoTests(BaseTest):
    """Locales por encargo: fecha de entrega con días hábiles de anticipación y abono opcional."""

    HORARIO = {d: {"abierto": d not in ("lun", "dom"), "desde": "10:00", "hasta": "19:00"} for d in ("lun", "mar", "mie", "jue", "vie", "sab", "dom")}

    def setUp(self):
        super().setUp()
        self.local.tipo_pedidos = Local.TipoPedidos.ENCARGO
        self.local.dias_anticipacion = 2
        self.local.porcentaje_abono = 50
        self.local.datos_transferencia = "Banco Estado · Cuenta RUT 11.111.111-1"
        self.local.horario_semanal = self.HORARIO
        self.local.save()

    def pedir(self, fecha, **ia):
        datos = {"items": [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}], "listo_para_confirmar": True,
                 "metodo_pago": "efectivo", "fecha_entrega": fecha.isoformat() if hasattr(fecha, "isoformat") else fecha, **ia}
        texto = "sí" if datos.get("pedido_confirmado") else "quiero una torta"
        return procesar_mensaje_entrante(self.local, "56922", texto, parser=FakeParser(respuesta_ia(**datos)))

    def test_primera_fecha_cuenta_solo_dias_que_abre(self):
        from datetime import date
        lunes = date(2026, 11, 9)
        self.assertEqual(self.local.primera_fecha_encargo(lunes), date(2026, 11, 11))  # mar(1), mié(2)
        viernes = date(2026, 11, 13)
        self.assertEqual(self.local.primera_fecha_encargo(viernes), date(2026, 11, 17))  # sáb(1), dom/lun cerrado, mar(2)
        self.local.dias_anticipacion = 0
        self.assertEqual(self.local.primera_fecha_encargo(lunes), date(2026, 11, 10))  # hoy cerrado: el próximo hábil

    def test_sin_fecha_la_pregunta_y_ofrece_la_primera(self):
        r = self.pedir(None)
        self.assertIsNone(r.orden)
        self.assertIn("¿Para qué fecha lo necesitas?", r.respuesta)
        self.assertIn(self.local.primera_fecha_encargo().strftime("%d/%m"), r.respuesta)

    def test_rechaza_fecha_sin_anticipacion_o_dia_cerrado(self):
        from datetime import timedelta
        primera = self.local.primera_fecha_encargo()
        r = self.pedir(primera - timedelta(days=1))
        self.assertIn("anticipación", r.respuesta)
        lunes = primera + timedelta(days=(7 - primera.weekday()) % 7 or 7)
        r = self.pedir(lunes)
        self.assertIn("no atendemos", r.respuesta)

    def test_resumen_y_orden_con_fecha_y_abono(self):
        primera = self.local.primera_fecha_encargo()
        r = self.pedir(primera)
        self.assertIn(f"📅 Entrega: ", r.respuesta)
        self.assertIn("🏦 Abono para reservar: $4.000 por transferencia (ahora)", r.respuesta)
        self.assertIn("💵 Saldo al retirar: $4.000 en efectivo", r.respuesta)
        self.assertNotIn("Pago: efectivo", r.respuesta)
        r = self.pedir(primera, listo_para_confirmar=False, pedido_confirmado=True)
        self.assertEqual(r.orden.fecha_entrega, primera)
        self.assertEqual(r.orden.abono, Decimal("4000"))
        self.assertIn("transfiere el abono", r.respuesta)
        self.assertIn("*Abono: $4.000*", r.respuesta)
        self.assertNotIn("Tiempo estimado", r.respuesta)

    def test_sin_transferencia_no_hay_abono(self):
        self.local.acepta_transferencia = False
        self.local.save()
        r = self.pedir(self.local.primera_fecha_encargo(), listo_para_confirmar=False, pedido_confirmado=True)
        self.assertEqual(r.orden.abono, Decimal("0"))
        self.assertNotIn("Abono", r.respuesta)

    def test_comprobante_coincide_con_el_abono_o_el_total(self):
        r = self.pedir(self.local.primera_fecha_encargo(), listo_para_confirmar=False, pedido_confirmado=True)
        for monto, esperado in ((Decimal("4000"), True), (Decimal("8000"), True), (Decimal("3000"), False)):
            self.assertEqual(Comprobante(orden=r.orden, monto_detectado=monto).coincide_monto, esperado)

    def test_encargo_se_toma_con_el_local_cerrado(self):
        self.local.horario_semanal = {d: {"abierto": d == "mar", "desde": "10:00", "hasta": "10:01"} for d in self.HORARIO}
        self.local.save()
        r = self.pedir(self.local.primera_fecha_encargo())
        self.assertNotIn("cerrados", r.respuesta)
        self.assertIn("📅 Entrega", r.respuesta)

    def test_local_al_momento_ignora_la_fecha(self):
        self.local.tipo_pedidos = Local.TipoPedidos.AL_MOMENTO
        self.local.horario_semanal = {}
        self.local.save()
        r = self.pedir("2030-01-01", listo_para_confirmar=False, pedido_confirmado=True)
        self.assertIsNone(r.orden.fecha_entrega)
        self.assertEqual(r.orden.abono, Decimal("0"))

    def test_prompt_explica_el_encargo(self):
        prompt = GeminiOrderParser.construir_system_prompt(self.local)
        self.assertIn("SOLO POR ENCARGO", prompt)
        self.assertIn("abono del 50%", prompt)
        self.assertIn(self.local.primera_fecha_encargo().isoformat(), prompt)

    def test_ticket_y_orden_de_activos(self):
        from datetime import timedelta
        from .views import _ticket
        primera = self.local.primera_fecha_encargo()
        tarde = self.pedir(primera + timedelta(days=7), listo_para_confirmar=False, pedido_confirmado=True).orden
        pronto = procesar_mensaje_entrante(
            self.local, "56933", "sí", parser=FakeParser(respuesta_ia(
                items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}], pedido_confirmado=True, fecha_entrega=primera.isoformat()))
        ).orden
        ticket = _ticket(pronto)
        self.assertIn("PARA EL", ticket)
        self.assertIn("Saldo", ticket)
        user = User.objects.create_user("pastelera", password="x")
        self.local.usuarios.add(user)
        api = APIClient()
        api.force_authenticate(user)
        ids = [o["id"] for o in api.get(f"/api/ordenes/?local={self.local.id}&estado=activos").json()["results"]]
        self.assertEqual(ids, [pronto.id, tarde.id])

    def test_sin_delivery_es_retiro_sin_preguntar(self):
        self.local.hace_delivery = False
        self.local.save()
        r = self.pedir(self.local.primera_fecha_encargo(), tipo_entrega="indefinido")
        self.assertNotIn("delivery", r.respuesta)
        self.assertIn("🏪 Retiro en", r.respuesta)

    def test_con_abono_pregunta_por_el_saldo(self):
        r = self.pedir(self.local.primera_fecha_encargo(), metodo_pago="indefinido")
        self.assertIn("El abono del 50% se paga por transferencia", r.respuesta)
        self.assertIn("El saldo, ¿cómo lo pagas al retirar?", r.respuesta)

    def test_abono_completo_no_pregunta_el_pago(self):
        self.local.porcentaje_abono = 100
        self.local.save()
        r = self.pedir(self.local.primera_fecha_encargo(), metodo_pago="indefinido")
        self.assertIn("🏦 Abono para reservar: $8.000 por transferencia", r.respuesta)
        self.assertNotIn("Saldo al retirar", r.respuesta)

    def test_sin_abono_el_pago_sigue_igual(self):
        self.local.porcentaje_abono = 0
        self.local.save()
        r = self.pedir(self.local.primera_fecha_encargo(), metodo_pago="indefinido")
        self.assertEqual(r.respuesta, "¿Cómo vas a pagar? Aceptamos efectivo, transferencia o tarjeta de débito/crédito.")


class MenuYaEnviadoTests(BaseTest):
    def test_avisa_si_el_menu_ya_se_envio(self):
        from .services import _describir_menu_enviado
        cliente = Cliente.objects.create(local=self.local, telefono="56944")
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="in", texto="📋 *Menú de* lo pegó el cliente")
        self.assertIn("todavía no se le ha enviado", _describir_menu_enviado(self.local, cliente))
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="out", texto="📋 *Menú de Pizzería A*\n...")
        self.assertIn("YA se le envió hace 1 min", _describir_menu_enviado(self.local, cliente))
        # El de otro local no cuenta
        otro_cliente = Cliente.objects.create(local=self.otro, telefono="56944")
        self.assertIn("todavía no", _describir_menu_enviado(self.otro, otro_cliente))

    def test_envio_por_imagenes_tambien_cuenta(self):
        from .services import _describir_menu_enviado
        cliente = Cliente.objects.create(local=self.local, telefono="56955")
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="out", texto="🖼️ (envió 2 imagen(es) del menú)")
        self.assertIn("YA se le envió", _describir_menu_enviado(self.local, cliente))

    def test_el_menu_generado_empieza_con_la_marca(self):
        # Si cambia el encabezado del menú, el aviso dejaría de funcionar sin que nadie lo note
        from .services import MARCAS_MENU_ENVIADO, formatear_menu, formatear_pie_menu
        self.assertTrue(formatear_menu(self.local).startswith(MARCAS_MENU_ENVIADO))
        self.assertTrue(formatear_pie_menu(self.local).startswith(MARCAS_MENU_ENVIADO))

    def test_prompt_distingue_menu_completo_de_una_parte(self):
        prompt = GeminiOrderParser.construir_system_prompt(self.local)
        self.assertIn("UNA PARTE del menú", prompt)
        self.assertIn("nómbralas en la misma pregunta", prompt)


class NotasVaciasYNombreTests(TestCase):
    def test_notas_que_dicen_nada_quedan_vacias(self):
        from .services import _limpiar_nota
        for nota in ("Sin mensaje", "sin notas.", "Ninguna", "N/A", "-", "normal"):
            self.assertEqual(_limpiar_nota(nota), "", nota)
        for nota in ("Feliz cumpleaños Ana", "sin cebolla", "Paga con $20.000", "sin azúcar extra"):
            self.assertEqual(_limpiar_nota(nota), nota)

    def test_normalizar_limpia_notas_de_items_y_del_pedido(self):
        data = GeminiOrderParser._normalizar(
            {"items": [{"producto_id": 1, "cantidad": 1, "notas": "Sin mensaje"}], "notas": "ninguna", "respuesta": "ok"}
        )
        self.assertEqual(data["items"][0]["notas"], "")
        self.assertEqual(data["notas"], "")

    def test_prompt_pide_el_nombre_si_el_perfil_no_parece_nombre(self):
        local = Local.objects.create(nombre="X", slug="x", whatsapp_phone_number_id="999")
        prompt = GeminiOrderParser.construir_system_prompt(local)
        self.assertIn("¿A nombre de quién dejo el\n   pedido?", prompt)


class NombreDelClienteTests(BaseTest):
    def test_parece_nombre(self):
        from .services import parece_nombre
        for nombre in ("Marcelo", "Ana Pérez", "José-Luis", "O'Higgins", "Ma. José"):
            self.assertTrue(parece_nombre(nombre), nombre)
        for nombre in ("", ".", "🔥JP🔥", "Mami ❤️", "J", "🧪 Prueba panel", "123"):
            self.assertFalse(parece_nombre(nombre), nombre)

    def test_sin_nombre_valido_lo_pide_antes_del_resumen(self):
        items = [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}]
        r = procesar_mensaje_entrante(
            self.local, "56966", "eso", parser=FakeParser(respuesta_ia(items=items, listo_para_confirmar=True, cliente_nombre="🔥JP🔥"))
        )
        self.assertEqual(r.respuesta, "¿A nombre de quién dejo el pedido?")
        self.assertIsNone(r.orden)

    def test_la_ia_no_recibe_el_apodo_como_nombre(self):
        from .services import _nombre_para_ia
        self.assertEqual(_nombre_para_ia("Ana"), "Ana")
        self.assertIn("pregúntaselo", _nombre_para_ia("🔥JP🔥"))
        self.assertEqual(_nombre_para_ia(""), "desconocido")


class ConfirmacionTests(BaseTest):
    def test_es_confirmacion(self):
        from .services import es_confirmacion
        for t in ("sí", "Si", "SIIII", "dale!", "ok gracias", "sipo 👍", "confirmo", "sí, confirmo", "ya po",
                  "perfecto, muchas gracias", "listo", "👍", "de una", "sí por favor", "está bien", "okk"):
            self.assertTrue(es_confirmacion(t), t)
        for t in ("sin mensaje", "sí pero sin cebolla", "y que sea de chocolate", "no", "espera", "", "quiero otra torta",
                  "cuánto es el total?", "hola"):
            self.assertFalse(es_confirmacion(t), t)

    def test_si_no_es_un_si_claro_reenvia_el_resumen_sin_crear_el_pedido(self):
        items = [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}]
        r = procesar_mensaje_entrante(self.local, "56977", "sin mensaje", parser=FakeParser(respuesta_ia(items=items, pedido_confirmado=True)))
        self.assertIsNone(r.orden)
        self.assertIn("¿Confirmas el pedido?", r.respuesta)
        self.assertFalse(Orden.objects.exists())

    def test_nota_de_voz_confirma_por_su_transcripcion(self):
        items = [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}]
        ia = respuesta_ia(items=items, pedido_confirmado=True, transcripcion="sí, dale")
        r = procesar_mensaje_entrante(self.local, "56988", "", parser=FakeParser(ia))
        self.assertIsNotNone(r.orden)


class NotasEnResumenTests(BaseTest):
    def test_resumen_y_comprobante_muestran_la_nota_sin_duplicarla(self):
        items = [{"producto_id": self.muzza.id, "cantidad": 1, "notas": "Retira a las 15:00"}]
        ia = dict(items=items, notas="Retira a las 15:00")
        r = procesar_mensaje_entrante(self.local, "56911", "a las 3", parser=FakeParser(respuesta_ia(listo_para_confirmar=True, **ia)))
        self.assertIn("📝 Retira a las 15:00", r.respuesta)
        self.assertEqual(r.respuesta.count("Retira a las 15:00"), 1)
        r = procesar_mensaje_entrante(self.local, "56911", "sí", parser=FakeParser(respuesta_ia(pedido_confirmado=True, **ia)))
        self.assertIn("📝 Retira a las 15:00", r.respuesta)
        self.assertEqual(r.orden.notas, "Retira a las 15:00")
        self.assertEqual(r.orden.items.get().notas, "")

    def test_nota_del_producto_distinta_se_mantiene(self):
        items = [{"producto_id": self.muzza.id, "cantidad": 1, "notas": "sin cebolla"}]
        r = procesar_mensaje_entrante(
            self.local, "56912", "eso", parser=FakeParser(respuesta_ia(items=items, notas="Paga con $20.000", listo_para_confirmar=True))
        )
        self.assertIn("(sin cebolla)", r.respuesta)
        self.assertIn("📝 Paga con $20.000", r.respuesta)


class HoraEntregaTests(BaseTest):
    HORARIO = PedidosPorEncargoTests.HORARIO  # mar a sáb 10:00-19:00

    def setUp(self):
        super().setUp()
        self.local.tipo_pedidos = Local.TipoPedidos.ENCARGO
        self.local.horario_semanal = self.HORARIO
        self.local.save()
        self.fecha = self.local.primera_fecha_encargo()
        self.items = [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}]

    def pedir(self, hora, texto="a esa hora", tel="56977", **ia):
        datos = {"items": self.items, "listo_para_confirmar": True, "fecha_entrega": self.fecha.isoformat(), "hora_entrega": hora, **ia}
        return procesar_mensaje_entrante(self.local, tel, texto, parser=FakeParser(respuesta_ia(**datos)))

    def test_rechaza_hora_fuera_del_horario(self):
        r = self.pedir("08:00")
        self.assertIsNone(r.orden)
        self.assertIn("atendemos de 10:00 a 19:00", r.respuesta)

    def test_hora_valida_va_en_resumen_orden_y_ticket(self):
        from datetime import time
        from .views import _ticket
        r = self.pedir("15:00")
        self.assertIn(" a las 15:00", r.respuesta)
        r = self.pedir("15:00", texto="sí", listo_para_confirmar=False, pedido_confirmado=True)
        self.assertEqual(r.orden.hora_entrega, time(15, 0))
        self.assertIn("15:00", _ticket(r.orden))

    def test_turno_que_pasa_la_medianoche(self):
        from datetime import date, time
        self.local.horario_semanal = {"vie": {"abierto": True, "desde": "19:00", "hasta": "02:00"}}
        viernes = date(2026, 11, 13)
        self.assertTrue(self.local.atiende_a_esa_hora(viernes, time(23, 30)))
        self.assertTrue(self.local.atiende_a_esa_hora(viernes, time(1, 0)))
        self.assertFalse(self.local.atiende_a_esa_hora(viernes, time(15, 0)))
        self.assertFalse(self.local.atiende_a_esa_hora(date(2026, 11, 14), time(20, 0)))  # sábado sin horario

    def test_al_momento_rechaza_una_hora_que_ya_paso(self):
        self.local.tipo_pedidos = Local.TipoPedidos.AL_MOMENTO
        self.local.horario_semanal = {}
        self.local.save()
        with patch("comandas.services.timezone.localtime") as localtime:
            from datetime import datetime
            localtime.return_value = timezone.make_aware(datetime(2026, 11, 5, 20, 0))
            r = self.pedir("13:00")
        self.assertIn("ya pasaron", r.respuesta)

    def test_activos_se_ordenan_por_hora_dentro_del_dia(self):
        tarde = self.pedir("17:00", texto="sí", tel="56901", listo_para_confirmar=False, pedido_confirmado=True).orden
        temprano = self.pedir("11:00", texto="sí", tel="56902", listo_para_confirmar=False, pedido_confirmado=True).orden
        user = User.objects.create_user("p2", password="x")
        self.local.usuarios.add(user)
        api = APIClient()
        api.force_authenticate(user)
        ids = [o["id"] for o in api.get(f"/api/ordenes/?local={self.local.id}&estado=activos").json()["results"]]
        self.assertEqual(ids, [temprano.id, tarde.id])

    def test_pregunta_sin_cambios_no_repite_el_resumen(self):
        primero = self.pedir("15:00")
        self.assertIn("Este es el resumen", primero.respuesta)
        r = self.pedir("15:00", texto="anotaste la hora?", respuesta="Sí, quedó a las 15:00 👍")
        self.assertEqual(r.respuesta, "Sí, quedó a las 15:00 👍\n\n¿Confirmas el pedido? Responde *sí* para confirmar.")
        r = self.pedir("15:00", texto="y la hora?", respuesta="Sí, quedó a las 15:00. ¿Confirmas el pedido?")
        self.assertEqual(r.respuesta.count("¿Confirmas"), 1)
        # Si cambia algo, vuelve el resumen completo
        r = self.pedir("16:00", texto="mejor a las 4")
        self.assertIn("Este es el resumen", r.respuesta)
        self.assertIn("a las 16:00", r.respuesta)


class SitioPublicoTests(TestCase):
    @override_settings(SOPORTE_TELEFONO="+56 9 1111 2222", EMPRESA_NOMBRE_LEGAL="Juan Pérez", EMPRESA_NOMBRE_FANTASIA="", EMPRESA_RUT="11.111.111-1", CONTACTO_EMAIL="hola@x.cl")
    def test_paginas_publicas_cargan_con_los_datos_de_la_empresa(self):
        for url in ("/", "/privacidad/", "/terminos/", "/cookies/"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertContains(r, "Juan Pérez")
            self.assertContains(r, "11.111.111-1")
            self.assertContains(r, "https://wa.me/56911112222?text=")
        self.assertContains(self.client.get("/privacidad/"), 'id="eliminar-datos"')

    @override_settings(EMPRESA_NOMBRE_LEGAL="Juan Pérez E.I.R.L.", EMPRESA_NOMBRE_FANTASIA="Fantasía E.I.R.L.")
    def test_pie_con_nombre_de_fantasia_y_razon_social_en_los_legales(self):
        portada = self.client.get("/")
        self.assertContains(portada, "Fantasía E.I.R.L.")
        self.assertNotContains(portada, "Juan Pérez")
        self.assertContains(self.client.get("/terminos/"), "Juan Pérez E.I.R.L.")

    @override_settings(EMPRESA_NOMBRE_LEGAL="", EMPRESA_NOMBRE_FANTASIA="", SOPORTE_TELEFONO="")
    def test_si_faltan_datos_se_marcan_y_no_hay_boton_de_whatsapp(self):
        r = self.client.get("/")
        self.assertContains(r, "Falta EMPRESA_NOMBRE_LEGAL")
        self.assertNotContains(r, "wa.me")

    def test_el_panel_sigue_en_su_ruta(self):
        self.assertNotEqual(self.client.get("/panel/").status_code, 404)


class TicketImpresoTests(TestCase):
    def setUp(self):
        cache.clear()  # el desbloqueo de config tiene límite de intentos
        self.local = Local.objects.create(nombre="Fuente de Soda Demo", slug="fuente-ticket")
        cliente = Cliente.objects.create(local=self.local, telefono="56911111111", nombre="Josefina Antonieta de las Mercedes Pérez")
        self.orden = Orden.objects.create(
            local=self.local, cliente=cliente, numero=1, total=Decimal("12990"),
            direccion_entrega="Pasaje Los Aromos 1234, depto 56, Villa Esperanza, Maipú",
            notas="Tocar el timbre dos veces, el perro ladra pero no muerde",
        )
        self.orden.items.create(
            nombre_producto="Completo italiano XL con doble palta extra", precio_unitario=Decimal("4990"), cantidad=2,
            notas="sin mayonesa, la palta aparte y el pan bien tostado por favor",
        )

    def test_ninguna_linea_se_pasa_de_32_y_no_se_pierde_texto(self):
        from .views import _ticket
        ticket = _ticket(self.orden)
        self.assertTrue(all(len(l) <= 32 for l in ticket.splitlines()), ticket)
        corrido = " ".join(ticket.split())
        for texto in ["el pan bien tostado por favor", "no muerde", "Villa Esperanza, Maipú", "de las Mercedes Pérez",
                      "doble palta extra", formatear_precio(Decimal("9980"))]:
            self.assertIn(texto, corrido)

    def test_ancho_papel_se_configura_y_llega_al_panel(self):
        user = User.objects.create_user("cocina", password="x")
        self.local.usuarios.add(user)
        api = APIClient()
        api.force_authenticate(user)
        self.assertEqual(api.get("/api/me/").json()["locales"][0]["ancho_papel"], 80)
        token = api.post("/api/auth/desbloquear-config/", {"password": "x"}, format="json").json()["token"]
        api.credentials(HTTP_X_CONFIG_TOKEN=token)
        self.assertEqual(api.patch(f"/api/locales/{self.local.id}/", {"ancho_papel": 58}, format="json").status_code, 200)
        self.assertEqual(api.get("/api/me/").json()["locales"][0]["ancho_papel"], 58)
        self.assertEqual(api.patch(f"/api/locales/{self.local.id}/", {"ancho_papel": 70}, format="json").status_code, 400)


@override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True, WHATSAPP_SEND_REPLIES=False, WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False)
class ColaTests(BaseTest):
    """Cola de mensajes: orden por conversación, reintentos de Meta, reinicios y fallas."""

    def payload(self, wamid, texto, telefono="5491155"):
        return {"entry": [{"changes": [{"value": {
            "metadata": {"phone_number_id": "111"},
            "contacts": [{"wa_id": telefono, "profile": {"name": "Juan"}}],
            "messages": [{"from": telefono, "id": wamid, "type": "text", "text": {"body": texto}}],
        }}]}]}

    def post(self, wamid, texto, telefono="5491155"):
        return self.client.post("/webhooks/whatsapp/", json.dumps(self.payload(wamid, texto, telefono)), content_type="application/json")

    def entrantes(self, telefono="5491155"):
        return list(Mensaje.objects.filter(cliente__telefono=telefono, direccion="in").values_list("texto", flat=True))

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_reintento_de_meta_no_se_encola_dos_veces(self, _):
        self.post("wamid.1", "hola")
        self.post("wamid.1", "hola")
        self.assertEqual(EntradaCola.objects.count(), 1)
        self.assertEqual(self.entrantes(), ["hola"])

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_con_el_turno_ocupado_espera_y_luego_procesa_en_orden(self, interpretar):
        # Otro proceso está atendiendo a este cliente: los mensajes nuevos quedan en la cola, sin pisarse
        interpretar.side_effect = lambda *a, **k: respuesta_ia(respuesta=f"resp {a[1]}")
        TurnoConversacion.objects.create(local=self.local, contacto="5491155", ocupado_hasta=timezone.now() + timezone.timedelta(minutes=1))
        for i, texto in enumerate(["hola", "quiero 2 muzza", "y una bebida"]):
            self.post(f"wamid.{i}", texto)
        interpretar.assert_not_called()
        self.assertEqual(EntradaCola.objects.filter(estado="pendiente").count(), 3)

        TurnoConversacion.objects.update(ocupado_hasta=None)  # el otro proceso terminó
        cola.procesar_conversacion(self.local.id, "5491155")
        # Cada mensaje queda en el chat, en orden...
        self.assertEqual(self.entrantes(), ["hola", "quiero 2 muzza", "y una bebida"])
        # ...pero como llegaron seguidos se responden juntos: UNA consulta a la IA y UNA respuesta
        interpretar.assert_called_once()
        self.assertEqual(interpretar.call_args.args[1], "hola\nquiero 2 muzza\ny una bebida")
        self.assertEqual(interpretar.call_args.kwargs["historial"], [])  # los del grupo no se repiten como historial
        self.assertEqual(Mensaje.objects.filter(direccion="out").count(), 1)
        self.assertFalse(EntradaCola.objects.exclude(estado="hecho").exists())
        # Para el plan cuenta como UN mensaje atendido por el bot
        self.assertEqual(self.local.uso_del_ciclo()["mensajes_bot"], 1)

    def post_con_hora(self, wamid, texto, escrito_en, telefono="5491155"):
        payload = self.payload(wamid, texto, telefono)
        payload["entry"][0]["changes"][0]["value"]["messages"][0]["timestamp"] = str(int(escrito_en.timestamp()))
        return self.client.post("/webhooks/whatsapp/", json.dumps(payload), content_type="application/json")

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_mensaje_que_llega_con_atraso_se_guarda_sin_responder(self, interpretar):
        # Meta entregó con minutos de atraso algo que el cliente escribió ANTES de la última respuesta del bot
        self.post_con_hora("wamid.1", "hola", timezone.now())
        self.assertEqual(interpretar.call_count, 1)
        antes = timezone.now() - timezone.timedelta(minutes=4)
        self.post_con_hora("wamid.2", "tarjeta", antes)
        self.assertEqual(interpretar.call_count, 1)  # no pasó por la IA
        self.assertEqual(self.entrantes(), ["hola", "tarjeta"])  # pero quedó en el chat
        self.assertEqual(Mensaje.objects.filter(direccion="out").count(), 1)  # sin respuesta nueva

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_mensaje_escrito_mientras_el_bot_respondia_se_atiende(self, interpretar):
        # Escrito pocos segundos antes de la respuesta (el cliente seguía tipeando): es normal y se responde
        self.post_con_hora("wamid.1", "hola", timezone.now())
        self.post_con_hora("wamid.2", "y una bebida", timezone.now() - timezone.timedelta(seconds=5))
        self.assertEqual(interpretar.call_count, 2)

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_mensaje_sin_hora_de_meta_se_atiende(self, interpretar):
        self.post("wamid.1", "hola")
        self.post("wamid.2", "hola otra vez")
        self.assertEqual(interpretar.call_count, 2)

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_otra_conversacion_no_espera(self, interpretar):
        TurnoConversacion.objects.create(local=self.local, contacto="5491155", ocupado_hasta=timezone.now() + timezone.timedelta(minutes=1))
        self.post("wamid.a", "hola", telefono="5491155")
        self.post("wamid.b", "hola", telefono="5491166")
        self.assertEqual(self.entrantes("5491166"), ["hola"])
        self.assertEqual(self.entrantes("5491155"), [])

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_reinicio_a_mitad_de_camino_se_retoma(self, interpretar):
        # Simula un servidor que se cayó: entrada "procesando" y turno vencido
        hace_rato = timezone.now() - timezone.timedelta(minutes=10)
        entrada = EntradaCola.objects.create(
            local=self.local, contacto="5491155", wamid="wamid.r", estado="procesando", intentos=1,
            datos={"phone_number_id": "111", "telefono": "5491155", "wamid": "wamid.r", "tipo": "text", "texto": "hola"},
        )
        EntradaCola.objects.filter(pk=entrada.pk).update(creado=hace_rato, actualizado=hace_rato)
        TurnoConversacion.objects.create(local=self.local, contacto="5491155", ocupado_hasta=hace_rato)

        self.assertEqual(cola.recuperar_abandonadas(), 1)
        entrada.refresh_from_db()
        self.assertEqual((entrada.estado, entrada.intentos), ("hecho", 2))
        self.assertEqual(self.entrantes(), ["hola"])

    @patch("comandas.cola.procesar_mensaje_entrante")
    def test_falla_se_reintenta_y_luego_queda_en_error(self, procesar):
        procesar.side_effect = RuntimeError("se cayó la base")
        with patch("comandas.cola.time.sleep"):
            self.post("wamid.e", "hola")
        entrada = EntradaCola.objects.get()
        self.assertEqual((entrada.estado, entrada.intentos), ("error", 3))
        self.assertIn("se cayó la base", entrada.error)
        self.assertFalse(TurnoConversacion.objects.exclude(ocupado_hasta=None).exists())  # el turno se soltó

    @override_settings(SIMULACION_HABILITADA=False)
    def test_simular_apagado_responde_404_y_el_panel_oculta_la_pestana(self):
        user = User.objects.create_user("dueno", password="x")
        user.locales.add(self.local)
        api = APIClient()
        api.force_authenticate(user)
        r = api.post(f"/api/locales/{self.local.id}/simular/", {"telefono": "56900000001", "texto": "hola"})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(EntradaCola.objects.exists())
        self.assertIs(api.get("/api/me/").json()["meta"]["simulacion"], False)

    @override_settings(SIMULACION_HABILITADA=True)
    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_simular_pasa_por_la_cola(self, interpretar):
        interpretar.return_value = respuesta_ia(
            items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}], pedido_confirmado=True
        )
        user = User.objects.create_user("dueno", password="x")
        user.locales.add(self.local)
        api = APIClient()
        api.force_authenticate(user)
        r = api.post(f"/api/locales/{self.local.id}/simular/", {"telefono": "56900000001", "texto": "sí"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIsNotNone(r.json()["orden"])
        entrada = EntradaCola.objects.get()
        self.assertTrue(entrada.simulado)
        self.assertEqual(entrada.estado, "hecho")

    def _entrada_interrumpida(self, wamid, texto):
        """Entrada que un proceso caído dejó 'procesando' con el turno vencido."""
        hace_rato = timezone.now() - timezone.timedelta(minutes=10)
        entrada = EntradaCola.objects.create(
            local=self.local, contacto="5491155", wamid=wamid, estado="procesando", intentos=1,
            datos={"phone_number_id": "111", "telefono": "5491155", "wamid": wamid, "tipo": "text", "texto": texto},
        )
        EntradaCola.objects.filter(pk=entrada.pk).update(creado=hace_rato, actualizado=hace_rato)
        TurnoConversacion.objects.update_or_create(local=self.local, contacto="5491155", defaults={"ocupado_hasta": hace_rato})
        return entrada

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="¡Hola de nuevo!"))
    def test_caida_esperando_a_gemini_igual_responde(self, interpretar):
        # El mensaje alcanzó a registrarse, pero el proceso murió antes de responder
        cliente = Cliente.objects.create(local=self.local, telefono="5491155")
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="in", texto="hola", wamid="wamid.c")
        entrada = self._entrada_interrumpida("wamid.c", "hola")
        cola.recuperar_abandonadas()
        entrada.refresh_from_db()
        self.assertEqual(entrada.estado, "hecho")
        self.assertEqual(entrada.resultado["respuesta"], "¡Hola de nuevo!")
        self.assertEqual(list(cliente.mensajes.values_list("direccion", "texto")), [("in", "hola"), ("out", "¡Hola de nuevo!")])

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_caida_despues_de_responder_no_duplica_el_pedido(self, interpretar):
        # El pedido ya se creó y se respondió; el proceso murió justo antes de marcar la entrada como hecha
        interpretar.return_value = respuesta_ia(items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}], pedido_confirmado=True)
        procesar_mensaje_entrante(self.local, "5491155", "sí", wamid="wamid.d", parser=FakeParser(interpretar.return_value))
        self.assertEqual(Orden.objects.count(), 1)
        entrada = self._entrada_interrumpida("wamid.d", "sí")
        cola.recuperar_abandonadas()
        entrada.refresh_from_db()
        self.assertEqual(entrada.estado, "hecho")
        self.assertTrue(entrada.resultado["duplicado"])
        self.assertEqual(Orden.objects.count(), 1)
        interpretar.assert_not_called()


@override_settings(GEMINI_MODEL="principal", GEMINI_FALLBACK_MODEL="respaldo", GEMINI_MAX_REINTENTOS=3)
class ReintentosGeminiTests(TestCase):
    """Qué hace el bot cuando Gemini se cae: reintenta, cambia al modelo de respaldo o se rinde (GeminiError)."""

    def setUp(self):
        self.llamadas = []
        self.respuestas = []
        parser = self

        class Modelos:
            def generate_content(self_, model, contents, config):
                parser.llamadas.append(model)
                r = parser.respuestas.pop(0)
                if isinstance(r, Exception):
                    raise r
                return r

        self.anterior = GeminiOrderParser._client
        GeminiOrderParser._client = type("Cliente", (), {"models": Modelos()})()
        self.addCleanup(setattr, GeminiOrderParser, "_client", self.anterior)
        sleep = patch("comandas.services.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def generar(self, *respuestas):
        self.respuestas = list(respuestas)
        return GeminiOrderParser()._generar_con_reintentos("hola", config=None)

    def api_error(self, code):
        from google.genai import errors
        return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "X"}})

    def test_timeout_pasa_directo_al_respaldo(self):
        import httpx2
        self.assertEqual(self.generar(httpx2.ReadTimeout("lento"), "ok"), "ok")
        self.assertEqual(self.llamadas, ["principal", "respaldo"])

    def test_red_caida_reintenta_el_mismo_modelo(self):
        import httpx2
        self.assertEqual(self.generar(httpx2.ConnectError("sin red"), "ok"), "ok")
        self.assertEqual(self.llamadas, ["principal", "principal"])

    def test_429_pasa_al_respaldo(self):
        self.assertEqual(self.generar(self.api_error(429), "ok"), "ok")
        self.assertEqual(self.llamadas, ["principal", "respaldo"])

    def test_503_reintenta_y_luego_respaldo(self):
        e = self.api_error
        self.assertEqual(self.generar(e(503), e(503), e(503), "ok"), "ok")
        self.assertEqual(self.llamadas, ["principal"] * 3 + ["respaldo"])

    def test_todo_caido_lanza_gemini_error(self):
        import httpx2
        with self.assertRaises(GeminiError):
            self.generar(httpx2.ReadTimeout("a"), httpx2.ReadTimeout("b"))
        self.assertEqual(self.llamadas, ["principal", "respaldo"])

    def test_error_de_la_peticion_no_se_reintenta(self):
        with self.assertRaises(GeminiError):
            self.generar(self.api_error(400))
        self.assertEqual(self.llamadas, ["principal"])


@override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True, WHATSAPP_SEND_REPLIES=False, WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False)
class EcosTests(BaseTest):
    """Coexistencia: lo que el dueño escribe desde la app de su teléfono llega como echo (smb_message_echoes)."""

    def eco(self, **campos):
        # Formato del ejemplo oficial de Meta (webhooks/reference/smb_message_echoes)
        eco = {"from": "15550783881", "to": "5491155", "to_user_id": "CL.123", "id": "wamid.ECO1",
               "timestamp": "1739321024", "type": "text", "text": {"body": "Hola, te lo tengo listo a las 8"}}
        eco.update(campos)
        return {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "smb_message_echoes", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "15550783881", "phone_number_id": "111"},
            "contacts": [{"wa_id": "5491155", "user_id": "CL.123"}],
            "message_echoes": [eco],
        }}]}]}

    def post(self, payload):
        return self.client.post("/webhooks/whatsapp/", json.dumps(payload), content_type="application/json")

    def test_eco_queda_en_el_chat_y_pausa_el_bot(self):
        cliente = Cliente.objects.create(local=self.local, telefono="5491155", necesita_humano=True)
        self.assertEqual(self.post(self.eco()).status_code, 200)
        m = Mensaje.objects.get(wamid="wamid.ECO1")
        self.assertEqual((m.direccion, m.texto, m.desde_telefono, m.usuario_id), ("out", "Hola, te lo tengo listo a las 8", True, None))
        cliente.refresh_from_db()
        self.assertTrue(cliente.bot_pausado)
        self.assertFalse(cliente.necesita_humano)
        self.assertEqual(cliente.whatsapp_user_id, "CL.123")

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_despues_del_eco_el_bot_no_responde(self, interpretar):
        self.post(self.eco())
        r = procesar_mensaje_entrante(self.local, "5491155", "ok gracias")
        self.assertTrue(r.para_humano)
        interpretar.assert_not_called()

    def test_reintento_de_meta_no_duplica(self):
        self.post(self.eco())
        self.post(self.eco())
        self.assertEqual(Mensaje.objects.filter(wamid="wamid.ECO1").count(), 1)

    def test_sin_numero_se_reconoce_por_user_id(self):
        Cliente.objects.create(local=self.local, telefono="5491155", whatsapp_user_id="CL.123")
        payload = self.eco()
        del payload["entry"][0]["changes"][0]["value"]["message_echoes"][0]["to"]
        payload["entry"][0]["changes"][0]["value"]["contacts"] = [{"user_id": "CL.123"}]
        self.post(payload)
        self.assertEqual(Mensaje.objects.get(wamid="wamid.ECO1").cliente.telefono, "5491155")

    def test_foto_con_texto(self):
        self.post(self.eco(type="image", image={"caption": "así quedó tu torta", "id": "M1", "mime_type": "image/jpeg"}))
        self.assertEqual(Mensaje.objects.get(wamid="wamid.ECO1").texto, "📷 (foto) así quedó tu torta")

    def test_borrar_y_editar_desde_el_telefono(self):
        self.post(self.eco())
        self.post(self.eco(id="wamid.E2", type="edit", edit={"original_message_id": "wamid.ECO1", "message": {"type": "text", "text": {"body": "Listo a las 9"}}}))
        self.assertEqual(Mensaje.objects.get(wamid="wamid.ECO1").texto, "Listo a las 9 (editado)")
        self.post(self.eco(id="wamid.E3", type="revoke", revoke={"original_message_id": "wamid.ECO1"}))
        self.assertIn("eliminado", Mensaje.objects.get(wamid="wamid.ECO1").texto)
        self.assertEqual(Mensaje.objects.filter(local=self.local).count(), 1)

    def test_no_cuenta_como_mensaje_del_bot(self):
        # Un saludo del dueño desde el teléfono no hace que el bot crea que ya saludó (sigue mandando el menú)
        from .services import _ultimo_mensaje_bot
        self.post(self.eco())
        cliente = Cliente.objects.get(telefono="5491155")
        self.assertIsNone(_ultimo_mensaje_bot(self.local, cliente))

    def test_autor_en_el_panel(self):
        from .serializers import MensajeSerializer
        self.post(self.eco())
        self.assertEqual(MensajeSerializer(Mensaje.objects.get(wamid="wamid.ECO1")).data["autor"], "Desde el teléfono")

    def test_local_desconocido_se_ignora(self):
        payload = self.eco()
        payload["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "999"
        self.assertEqual(self.post(payload).status_code, 200)
        self.assertFalse(Mensaje.objects.exists())

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_mensaje_normal_guarda_user_id(self, _):
        payload = {"entry": [{"changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": "111"},
            "contacts": [{"wa_id": "5491177", "user_id": "CL.777", "profile": {"name": "Ana"}}],
            "messages": [{"from": "5491177", "from_user_id": "CL.777", "id": "wamid.N1", "type": "text", "text": {"body": "hola"}}],
        }}]}]}
        self.post(payload)
        self.assertEqual(Cliente.objects.get(telefono="5491177").whatsapp_user_id, "CL.777")


class UsoDelMesTests(BaseTest):
    """Contador del panel: mensajes de clientes contra el tope del plan, y respuestas por la API (Meta)."""

    def msg(self, local, direccion, creado=None, **extra):
        cliente, _ = Cliente.objects.get_or_create(local=local, telefono="569001")
        m = Mensaje.objects.create(local=local, cliente=cliente, direccion=direccion, texto="x", **extra)
        if creado:
            Mensaje.objects.filter(pk=m.pk).update(creado=creado)

    def test_cuenta_solo_el_mes_actual_y_el_local(self):
        ahora = timezone.localtime()
        mes_pasado = ahora.replace(day=1) - timezone.timedelta(days=1)
        for _ in range(3):
            self.msg(self.local, "in")
        self.msg(self.local, "in", creado=mes_pasado)
        self.msg(self.otro, "in")
        self.msg(self.local, "out")  # bot
        self.msg(self.local, "out", desde_telefono=True)  # dueño desde el teléfono: Meta no lo cobra
        self.msg(self.local, "out", error_envio="falló")  # no salió
        self.msg(self.local, "out", usuario=User.objects.create_user("persona"))  # desde el panel
        uso = self.local.uso_del_ciclo()
        self.assertEqual((uso["mensajes_clientes"], uso["respuestas_api"]), (3, 2))
        self.assertEqual((uso["respuestas_bot"], uso["respuestas_panel"], uso["respuestas_telefono"]), (1, 1, 1))
        self.assertEqual([p["id"] for p in uso["planes"]], ["unico"])
        self.assertEqual((uso["plan"], uso["tope_plan"], uso["gratis_meta"]), ("unico", 3000, 1000))

    def test_plan_unico_con_precio(self):
        self.assertEqual(PLANES["unico"]["precio"], 44990)

    def test_endpoint_solo_para_usuarios_del_local(self):
        dueno = User.objects.create_user("dueno", password="x")
        dueno.locales.add(self.local)
        api = APIClient()
        api.force_authenticate(dueno)
        self.assertEqual(api.get(f"/api/locales/{self.local.id}/uso/").json()["plan_nombre"], "ComandaBot")
        self.assertEqual(api.get(f"/api/locales/{self.otro.id}/uso/").status_code, 404)


@override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True, WHATSAPP_SEND_REPLIES=True, WHATSAPP_ACCESS_TOKEN="tok", WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False)
class ClienteSinNumeroTests(BaseTest):
    """Nombres de usuario de WhatsApp: Meta puede omitir el número y mandar solo el user_id (BSUID)."""

    BSUID = "CL.13491208655302741918"

    def webhook(self, mensajes, contactos, field="messages"):
        payload = {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": field, "value": {
            "messaging_product": "whatsapp", "metadata": {"display_phone_number": "56911111111", "phone_number_id": "111"},
            "contacts": contactos, "messages": mensajes}}]}]}
        return self.client.post("/webhooks/whatsapp/", json.dumps(payload), content_type="application/json")

    def msg_sin_numero(self, wamid="wamid.U1", texto="hola"):
        # Formato de la doc de Meta: sin "from" ni "wa_id"; con from_user_id y profile.username
        return ([{"from_user_id": self.BSUID, "id": wamid, "timestamp": "1", "type": "text", "text": {"body": texto}}],
                [{"user_id": self.BSUID, "profile": {"name": "", "username": "anita.pasteles"}}])

    def enviados(self, post):
        return [c.kwargs["json"] for c in post.call_args_list]

    @patch("comandas.whatsapp.requests.post")
    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="¡Hola!"))
    def test_cliente_sin_numero_se_registra_y_se_le_responde_por_user_id(self, _, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"messages": [{"id": "wamid.OUT"}]}
        self.webhook(*self.msg_sin_numero())
        cliente = Cliente.objects.get()
        self.assertEqual((cliente.telefono, cliente.whatsapp_user_id, cliente.nombre), ("", self.BSUID, "anita.pasteles"))
        envio = self.enviados(post)[0]
        self.assertEqual(envio["recipient"], self.BSUID)
        self.assertNotIn("to", envio)

    @patch("comandas.whatsapp.requests.post")
    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_cuando_llega_el_numero_se_completa_el_mismo_cliente(self, _, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"messages": [{"id": "x"}]}
        self.webhook(*self.msg_sin_numero())
        self.webhook([{"from": "56922222222", "from_user_id": self.BSUID, "id": "wamid.U2", "type": "text", "text": {"body": "sigo"}}],
                     [{"wa_id": "56922222222", "user_id": self.BSUID, "profile": {"name": "Ana"}}])
        cliente = Cliente.objects.get()
        self.assertEqual(cliente.telefono, "56922222222")
        self.assertEqual(cliente.mensajes.filter(direccion="in").count(), 2)
        self.assertEqual(self.enviados(post)[-1]["to"], "56922222222")  # con número, se usa el número

    @patch("comandas.whatsapp.requests.post")
    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_cliente_antiguo_con_numero_se_reconoce_por_user_id(self, _, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"messages": [{"id": "wamid.OUT9"}]}
        Cliente.objects.create(local=self.local, telefono="56922222222", whatsapp_user_id=self.BSUID)
        self.webhook(*self.msg_sin_numero())
        self.assertEqual(Cliente.objects.count(), 1)
        self.assertEqual(self.enviados(post)[0]["to"], "56922222222")

    def test_dos_clientes_sin_numero_no_chocan(self):
        from .services import obtener_cliente
        a = obtener_cliente(self.local, user_id="CL.1")
        b = obtener_cliente(self.local, user_id="CL.2")
        self.assertNotEqual(a.pk, b.pk)
        self.assertEqual(obtener_cliente(self.local, user_id="CL.1").pk, a.pk)

    def test_numero_de_otro_cliente_no_rompe(self):
        # El número ya es de otro cliente registrado antes por separado: se atiende igual, sin fusionar solo
        from .services import obtener_cliente
        Cliente.objects.create(local=self.local, telefono="56922222222")
        b = obtener_cliente(self.local, user_id=self.BSUID)
        self.assertEqual(obtener_cliente(self.local, telefono="56922222222", user_id=self.BSUID).pk, b.pk)
        self.assertEqual(Cliente.objects.count(), 2)

    @patch("comandas.whatsapp.requests.post")
    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_aviso_de_sistema_no_recibe_respuesta_y_actualiza_el_cliente(self, interpretar, post):
        cliente = Cliente.objects.create(local=self.local, telefono="56922222222", whatsapp_user_id="CL.viejo")
        self.webhook([{"from": "56922222222", "from_user_id": "CL.nuevo", "id": "wamid.S1", "type": "system",
                       "system": {"type": "user_changed_user_id", "previous_user_id": "CL.viejo", "body": "x"}}], [])
        interpretar.assert_not_called()
        post.assert_not_called()  # antes se le respondía "Por ahora puedo leer mensajes de texto…"
        cliente.refresh_from_db()
        self.assertEqual(cliente.whatsapp_user_id, "CL.nuevo")
        self.assertFalse(EntradaCola.objects.exists())

    def test_cambio_de_numero(self):
        cliente = Cliente.objects.create(local=self.local, telefono="56922222222", whatsapp_user_id="CL.viejo")
        self.webhook([{"from": "56922222222", "from_user_id": "CL.nuevo", "id": "wamid.S2", "type": "system",
                       "system": {"type": "user_changed_number", "wa_id": "56933333333", "previous_user_id": "CL.viejo",
                                  "body": "User A changed from 56922222222 to 56933333333"}}], [])
        cliente.refresh_from_db()
        self.assertEqual((cliente.telefono, cliente.whatsapp_user_id), ("56933333333", "CL.nuevo"))

    @patch("comandas.whatsapp.requests.post")
    def test_responder_desde_el_panel_a_cliente_sin_numero(self, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"messages": [{"id": "wamid.P1"}]}
        cliente = Cliente.objects.create(local=self.local, whatsapp_user_id=self.BSUID)
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="in", texto="hola")
        user = User.objects.create_user("dueno", password="x")
        user.locales.add(self.local)
        api = APIClient()
        api.force_authenticate(user)
        r = api.post(f"/api/conversaciones/{cliente.id}/responder/", {"texto": "hola Ana"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.enviados(post)[0]["recipient"], self.BSUID)

    def test_echo_a_cliente_sin_numero(self):
        payload = {"entry": [{"changes": [{"field": "smb_message_echoes", "value": {
            "metadata": {"phone_number_id": "111"}, "contacts": [{"user_id": self.BSUID}],
            "message_echoes": [{"from": "56911111111", "to_user_id": self.BSUID, "id": "wamid.E9", "type": "text", "text": {"body": "hola!"}}]}}]}]}
        self.client.post("/webhooks/whatsapp/", json.dumps(payload), content_type="application/json")
        self.assertEqual(Mensaje.objects.get(wamid="wamid.E9").cliente.whatsapp_user_id, self.BSUID)


@override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True, WHATSAPP_SEND_REPLIES=True, WHATSAPP_ACCESS_TOKEN="tok", WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False)
class EntregaFallidaTests(BaseTest):
    """Meta acepta el envío y después avisa (estado `failed`) que no lo entregó: debe verse en el chat."""

    def post(self, payload):
        return self.client.post("/webhooks/whatsapp/", json.dumps(payload), content_type="application/json")

    def mensaje_cliente(self):
        return {"entry": [{"changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": "111"}, "contacts": [{"wa_id": "56959214978", "user_id": "CL.1137763772308978"}],
            "messages": [{"from": "56959214978", "id": "wamid.IN1", "type": "text", "text": {"body": "hola"}}]}}]}]}

    def estado_fallido(self, wamid):
        # Copia del aviso real recibido el 2026-11-09 (cuenta bloqueada)
        return {"object": "whatsapp_business_account", "entry": [{"id": "29421134664186563", "changes": [{"value": {
            "messaging_product": "whatsapp", "metadata": {"display_phone_number": "15551742043", "phone_number_id": "111"},
            "contacts": [{"wa_id": "56959214978", "user_id": "CL.1137763772308978"}],
            "statuses": [{"id": wamid, "status": "failed", "timestamp": "1794265632", "recipient_id": "56959214978",
                          "recipient_user_id": "CL.1137763772308978",
                          "errors": [{"code": 131031, "title": "Business Account locked", "message": "Business Account locked",
                                      "error_data": {"details": "Business account has been locked."}}]}]}, "field": "messages"}]}]}

    @patch("comandas.whatsapp.requests.post")
    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="¡Hola Marcelo!"))
    def test_respuesta_del_bot_queda_marcada_si_meta_no_la_entrega(self, _, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"messages": [{"id": "wamid.OUT1"}]}
        self.post(self.mensaje_cliente())
        respuesta = Mensaje.objects.get(direccion="out")
        self.assertEqual((respuesta.wamid, respuesta.error_envio), ("wamid.OUT1", ""))

        self.post(self.estado_fallido("wamid.OUT1"))
        respuesta.refresh_from_db()
        self.assertIn("bloqueada", respuesta.error_envio)
        self.assertEqual(self.local.uso_del_ciclo()["respuestas_bot"], 0)  # no se entregó: no cuenta
        from .serializers import MensajeSerializer
        self.assertIn("bloqueada", MensajeSerializer(respuesta).data["error_envio"])  # el panel lo muestra

    @patch("comandas.whatsapp.requests.post")
    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="¡Hola!"))
    def test_error_inmediato_al_enviar_queda_marcado(self, _, post):
        post.return_value.status_code = 400
        post.return_value.json.return_value = {"error": {"code": 131047, "message": "Re-engagement message"}}
        self.post(self.mensaje_cliente())
        self.assertIn("24 h", Mensaje.objects.get(direccion="out").error_envio)

    @override_settings(WHATSAPP_SEND_REPLIES=False)
    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="¡Hola!"))
    def test_con_envio_desactivado_no_se_marca(self, _):
        self.post(self.mensaje_cliente())
        self.assertEqual(Mensaje.objects.get(direccion="out").error_envio, "")

    def test_aviso_de_un_mensaje_desconocido_no_rompe(self):
        self.assertEqual(self.post(self.estado_fallido("wamid.QUE.NO.EXISTE")).status_code, 200)

    def test_otros_estados_se_ignoran(self):
        cliente = Cliente.objects.create(local=self.local, telefono="56959214978")
        m = Mensaje.objects.create(local=self.local, cliente=cliente, direccion="out", texto="x", wamid="wamid.OK")
        payload = self.estado_fallido("wamid.OK")
        payload["entry"][0]["changes"][0]["value"]["statuses"][0].update(status="delivered", errors=[])
        self.post(payload)
        m.refresh_from_db()
        self.assertEqual(m.error_envio, "")


class ParserConUso(FakeParser):
    """FakeParser que además informa los tokens, como GeminiOrderParser tras una consulta exitosa."""

    ultimo_uso = {"modelo": "gemini-3.5-flash-lite", "tokens_entrada": 2800, "tokens_salida": 150}


@override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True, WHATSAPP_SEND_REPLIES=False, WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False)
class ConsumoYPlanTests(BaseTest):
    """El plan cuenta lo que atendió el bot; cada consulta a Gemini queda registrada con sus tokens."""

    def test_mensaje_atendido_por_la_ia_cuenta_y_registra_tokens(self):
        procesar_mensaje_entrante(self.local, "569001", "hola", parser=ParserConUso(respuesta_ia(respuesta="hola")))
        entrante = Mensaje.objects.get(direccion="in")
        self.assertTrue(entrante.atendido_por_bot)
        consumo = ConsumoIA.objects.get()
        self.assertEqual((consumo.mensaje, consumo.tokens_entrada, consumo.tokens_salida), (entrante, 2800, 150))
        self.assertEqual(self.local.uso_del_ciclo()["mensajes_bot"], 1)

    def test_lo_que_atiende_una_persona_no_consume_el_plan(self):
        cliente = Cliente.objects.create(local=self.local, telefono="569001", bot_pausado_hasta=timezone.now() + timezone.timedelta(hours=1))
        procesar_mensaje_entrante(self.local, cliente.telefono, "hola", parser=ParserConUso(respuesta_ia()))
        uso = self.local.uso_del_ciclo()
        self.assertEqual((uso["mensajes_bot"], uso["mensajes_clientes"]), (0, 1))
        self.assertFalse(ConsumoIA.objects.exists())

    def test_si_gemini_falla_no_cuenta(self):
        procesar_mensaje_entrante(self.local, "569001", "hola", parser=ParserConUso(error=GeminiError("caído")))
        self.assertEqual(self.local.uso_del_ciclo()["mensajes_bot"], 0)

    def test_tokens_se_leen_de_la_respuesta_de_gemini(self):
        uso = type("U", (), {"prompt_token_count": 3000, "candidates_token_count": 140, "thoughts_token_count": 10})()
        self.assertEqual(
            GeminiOrderParser._uso("gemini-3.5-flash-lite", type("R", (), {"usage_metadata": uso})()),
            {"modelo": "gemini-3.5-flash-lite", "tokens_entrada": 3000, "tokens_salida": 150},
        )

    def payload(self, tipo, wamid, **contenido):
        return {"entry": [{"changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": "111"}, "contacts": [{"wa_id": "569001", "profile": {"name": "Ana"}}],
            "messages": [{"from": "569001", "id": wamid, "type": tipo, **contenido}]}}]}]}

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_sticker_queda_en_el_chat_y_no_cuenta(self, interpretar):
        self.client.post("/webhooks/whatsapp/", json.dumps(self.payload("sticker", "wamid.S1", sticker={"id": "x"})), content_type="application/json")
        interpretar.assert_not_called()
        textos = list(Mensaje.objects.order_by("id").values_list("direccion", "texto", "atendido_por_bot"))
        self.assertEqual(textos[0], ("in", "🙂 (sticker)", False))
        self.assertEqual(textos[1][0], "out")
        self.assertIn("notas de voz", textos[1][1])

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_despues_del_sticker_la_conversacion_sigue_siendo_nueva(self, interpretar):
        # El aviso automático no cuenta como "el bot ya respondió": el primer "hola" igual recibe el menú
        self.local.menu_al_saludar = True
        self.local.save()
        self.client.post("/webhooks/whatsapp/", json.dumps(self.payload("sticker", "wamid.S2", sticker={"id": "x"})), content_type="application/json")
        interpretar.return_value = respuesta_ia(intencion="saludo", respuesta="¡Hola!")
        self.client.post("/webhooks/whatsapp/", json.dumps(self.payload("text", "wamid.T2", text={"body": "hola"})), content_type="application/json")
        self.assertTrue(interpretar.call_args.kwargs["primera_vez"])

    @patch("comandas.views.whatsapp.descargar_media", side_effect=__import__("comandas.whatsapp", fromlist=["MediaError"]).MediaError("x"))
    def test_archivo_que_no_se_pudo_abrir_queda_en_el_chat(self, _):
        self.client.post("/webhooks/whatsapp/", json.dumps(self.payload("image", "wamid.I1", image={"id": "M1", "mime_type": "image/jpeg"})), content_type="application/json")
        textos = list(Mensaje.objects.order_by("id").values_list("texto", flat=True))
        self.assertEqual(textos[0], "📎 (archivo que no se pudo abrir)")
        self.assertIn("No pude abrir tu archivo", textos[1])


class AdministracionTests(BaseTest):
    """Sección Administración: métricas internas por local, solo para superusuarios."""

    def api(self, superusuario=True):
        user = User.objects.create_user("u" + str(User.objects.count()), password="x", is_superuser=superusuario)
        if not superusuario:
            user.locales.add(self.local)
        c = APIClient()
        c.force_authenticate(user)
        return c

    def test_solo_superusuarios(self):
        self.assertEqual(self.api(superusuario=False).get("/api/admin/resumen/").status_code, 403)
        self.assertEqual(APIClient().get("/api/admin/resumen/").status_code, 401)

    @override_settings(DOLAR_CLP=1000, GEMINI_PRECIOS_USD={"gemini-3.5-flash-lite": (0.30, 2.50)})
    def test_costo_uso_y_pedidos(self):
        cliente = Cliente.objects.create(local=self.local, telefono="569001")
        m = Mensaje.objects.create(local=self.local, cliente=cliente, direccion="in", texto="x", atendido_por_bot=True)
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="in", texto="y")  # lo atendió una persona
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="out", texto="r", error_envio="bloqueada")
        ConsumoIA.objects.create(local=self.local, mensaje=m, modelo="gemini-3.5-flash-lite", tokens_entrada=1_000_000, tokens_salida=100_000)
        ConsumoIA.objects.create(local=self.local, modelo="modelo-raro", tokens_entrada=10, tokens_salida=10)
        Orden.objects.create(local=self.local, cliente=cliente, numero=1, total=Decimal("8000"))
        Orden.objects.create(local=self.local, cliente=cliente, numero=2, total=Decimal("5000"), estado="cancelado")

        datos = self.api().get("/api/admin/resumen/").json()
        fila = next(f for f in datos["locales"] if f["id"] == self.local.id)
        # 1M × 0,30 + 0,1M × 2,50 = US$0,55 → $550 con dólar a 1.000
        self.assertEqual(fila["costo_ia_clp"], 550)
        self.assertEqual(fila["modelos_sin_precio"], ["modelo-raro"])
        self.assertEqual((fila["mensajes_bot"], fila["mensajes_clientes"], fila["no_entregados"]), (1, 2, 1))
        self.assertEqual((fila["pedidos"], fila["ventas"]), (1, 8000))
        self.assertEqual(fila["costo_ia_por_pedido_clp"], 550)  # $550 de IA entre 1 pedido (el cancelado no cuenta)
        self.assertEqual(datos["totales"]["costo_ia_por_pedido_clp"], 550)
        self.assertEqual(datos["totales"]["consultas_ia"], 2)
        otro = next(f for f in datos["locales"] if f["id"] == self.otro.id)
        self.assertEqual((otro["mensajes_bot"], otro["costo_ia_clp"]), (0, 0))
        self.assertIsNone(otro["costo_ia_por_pedido_clp"])  # sin pedidos no se divide

    def test_otro_mes_y_formato_invalido(self):
        cliente = Cliente.objects.create(local=self.local, telefono="569001")
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="in", texto="x", atendido_por_bot=True)
        api = self.api()
        self.assertEqual(api.get("/api/admin/resumen/", {"mes": "2020-01"}).json()["totales"]["mensajes_bot"], 0)
        self.assertEqual(api.get("/api/admin/resumen/", {"mes": "enero"}).status_code, 400)

    def test_me_indica_si_es_admin(self):
        self.assertTrue(self.api().get("/api/me/").json()["es_admin"])
        self.assertFalse(self.api(superusuario=False).get("/api/me/").json()["es_admin"])


class CicloDelLocalTests(BaseTest):
    """Cada local se renueva el mismo día del mes en que empezó (opción B)."""

    def ciclo(self, inicio, hoy):
        self.local.inicio_servicio = inicio
        return self.local.ciclo(hoy)

    def test_entra_el_16(self):
        from datetime import date as d
        self.assertEqual(self.ciclo(d(2026, 11, 16), d(2026, 11, 20)), (d(2026, 11, 16), d(2026, 12, 16)))
        self.assertEqual(self.ciclo(d(2026, 11, 16), d(2026, 12, 15)), (d(2026, 11, 16), d(2026, 12, 16)))
        self.assertEqual(self.ciclo(d(2026, 11, 16), d(2026, 12, 16)), (d(2026, 12, 16), d(2027, 1, 16)))  # cambio de año

    def test_entra_un_31(self):
        from datetime import date as d
        # En meses más cortos se renueva el último día; en los de 31, vuelve al 31
        self.assertEqual(self.ciclo(d(2027, 1, 31), d(2027, 2, 15)), (d(2027, 1, 31), d(2027, 2, 28)))
        self.assertEqual(self.ciclo(d(2027, 1, 31), d(2027, 2, 28)), (d(2027, 2, 28), d(2027, 3, 31)))
        self.assertEqual(self.ciclo(d(2028, 1, 31), d(2028, 2, 29)), (d(2028, 2, 29), d(2028, 3, 31)))  # bisiesto

    def test_aun_no_empieza(self):
        from datetime import date as d
        self.assertEqual(self.ciclo(d(2026, 12, 1), d(2026, 11, 20)), (d(2026, 12, 1), d(2027, 1, 1)))

    def test_el_plan_cuenta_su_ciclo_y_meta_el_mes_calendario(self):
        from datetime import date as d, datetime as dt
        self.local.inicio_servicio = d(2026, 10, 16)
        self.local.save()
        cliente = Cliente.objects.create(local=self.local, telefono="569001")

        def msg(direccion, dia, mes, **extra):
            m = Mensaje.objects.create(local=self.local, cliente=cliente, direccion=direccion, texto="x", **extra)
            Mensaje.objects.filter(pk=m.pk).update(creado=timezone.make_aware(dt(2026, mes, dia, 12)))

        msg("in", 20, 10, atendido_por_bot=True)  # ciclo 16/10–16/11
        msg("in", 3, 11, atendido_por_bot=True)  # mismo ciclo
        msg("in", 17, 11, atendido_por_bot=True)  # ciclo siguiente
        msg("out", 30, 10)  # Meta: octubre
        msg("out", 5, 11)  # Meta: noviembre
        uso = self.local.uso_del_ciclo(d(2026, 11, 10))
        self.assertEqual((uso["desde"], uso["renovacion"], uso["mensajes_bot"]), ("2026-10-16", "2026-11-16", 2))
        self.assertEqual((uso["meta_desde"], uso["respuestas_bot"]), ("2026-11-01", 1))


class PeriodosAdministracionTests(BaseTest):
    def api(self):
        c = APIClient()
        c.force_authenticate(User.objects.create_user("root", password="x", is_superuser=True))
        return c

    def test_mes_calendario(self):
        from datetime import date as d
        from .administracion import periodo_del_mes
        self.assertEqual(periodo_del_mes(2026, 11), (d(2026, 11, 1), d(2026, 11, 30)))
        self.assertEqual(periodo_del_mes(2026, 12), (d(2026, 12, 1), d(2026, 12, 31)))
        self.assertEqual(periodo_del_mes(2028, 2), (d(2028, 2, 1), d(2028, 2, 29)))

    def test_rango_a_mano_y_validaciones(self):
        cliente = Cliente.objects.create(local=self.local, telefono="569001")
        Mensaje.objects.create(local=self.local, cliente=cliente, direccion="in", texto="x", atendido_por_bot=True)
        hoy = timezone.localdate()
        api = self.api()
        r = api.get("/api/admin/resumen/", {"desde": hoy.isoformat(), "hasta": hoy.isoformat()}).json()
        self.assertEqual((r["desde"], r["totales"]["mensajes_bot"]), (hoy.isoformat(), 1))
        ayer = (hoy - timezone.timedelta(days=1)).isoformat()
        self.assertEqual(api.get("/api/admin/resumen/", {"desde": ayer, "hasta": ayer}).json()["totales"]["mensajes_bot"], 0)
        self.assertEqual(api.get("/api/admin/resumen/", {"desde": hoy.isoformat(), "hasta": ayer}).status_code, 400)
        self.assertEqual(api.get("/api/admin/resumen/", {"desde": "ayer", "hasta": ayer}).status_code, 400)

    def test_renovaciones_proximas(self):
        hoy = timezone.localdate()
        # Empezó hace casi un mes: se renueva en pocos días
        self.local.inicio_servicio = hoy - timezone.timedelta(days=27)
        self.local.save()
        self.otro.inicio_servicio = hoy
        self.otro.save()
        r = self.api().get("/api/admin/resumen/").json()
        nombres = [x["nombre"] for x in r["totales"]["renuevan_pronto"]]
        self.assertIn(self.local.nombre, nombres)
        self.assertNotIn(self.otro.nombre, nombres)
        fila = next(f for f in r["locales"] if f["id"] == self.local.id)
        self.assertLessEqual(fila["dias_para_renovar"], 7)


@override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True, WHATSAPP_SEND_REPLIES=False, WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False)
class AgruparMensajesTests(BaseTest):
    """Mensajes seguidos del mismo cliente se responden juntos: una consulta a la IA, una respuesta."""

    def encolar(self, *textos, adjunto_en=None):
        entradas = []
        for i, texto in enumerate(textos):
            adj = Adjunto(datos=b"OggS", mime_type="audio/ogg", tipo="audio", nombre="a.ogg") if i == adjunto_en else None
            entradas.append(cola.encolar_simulado(self.local, "569001", texto, adjunto=adj))
        return entradas

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="¿Efectivo o transferencia?"))
    def test_emm_nose_transferencia_una_sola_consulta(self, interpretar):
        primera, segunda, tercera = self.encolar("emm", "nose", "transferencia")
        cola.procesar_conversacion(self.local.id, "569001")
        interpretar.assert_called_once()
        self.assertEqual(interpretar.call_args.args[1], "emm\nnose\ntransferencia")
        primera.refresh_from_db()
        tercera.refresh_from_db()
        self.assertEqual(primera.resultado, {"agrupado_en": tercera.pk})
        self.assertEqual(tercera.resultado["respuesta"], "¿Efectivo o transferencia?")
        self.assertEqual(ConsumoIA.objects.count(), 0)  # FakeParser de Gemini parcheado: no informa tokens

    @patch("comandas.services.GeminiOrderParser.interpretar", return_value=respuesta_ia(respuesta="ok"))
    def test_un_audio_no_se_mezcla_con_textos(self, interpretar):
        self.encolar("hola", "te mando un audio", "y algo más", adjunto_en=1)
        cola.procesar_conversacion(self.local.id, "569001")
        # "hola" solo, el audio solo (la IA lo escucha como adjunto) y "y algo más" solo
        self.assertEqual(interpretar.call_count, 3)
        self.assertEqual(interpretar.call_args_list[1].kwargs["adjunto"].tipo, "audio")

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_confirmacion_en_dos_mensajes(self, interpretar):
        pedido = {"items": [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}], "pedido_confirmado": True}
        interpretar.return_value = respuesta_ia(**pedido)
        self.encolar("sí", "confirmo")
        cola.procesar_conversacion(self.local.id, "569001")
        self.assertEqual(Orden.objects.count(), 1)

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_si_pero_con_un_cambio_no_confirma(self, interpretar):
        # Aunque la IA lo marque confirmado, "sí" + un cambio no es un sí claro: se reenvía el resumen
        pedido = {"items": [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}], "pedido_confirmado": True}
        interpretar.return_value = respuesta_ia(**pedido)
        self.encolar("sí", "pero agrégale otra muzza")
        cola.procesar_conversacion(self.local.id, "569001")
        self.assertFalse(Orden.objects.exists())

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_confirmacion_descartada_no_dice_que_ya_se_prepara(self, interpretar):
        # La IA toma "Con fir mo" por un sí y escribe un agradecimiento; el código lo descarta y no debe repetir ese texto
        pedido = {"items": [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}]}
        interpretar.return_value = respuesta_ia(listo_para_confirmar=True, **pedido)
        self.encolar("quiero una muzza")
        cola.procesar_conversacion(self.local.id, "569001")
        interpretar.return_value = respuesta_ia(
            pedido_confirmado=True, respuesta="¡Muchas gracias por tu pedido! Ya lo estamos preparando.", **pedido
        )
        self.encolar("Con fir mo")
        cola.procesar_conversacion(self.local.id, "569001")
        self.assertFalse(Orden.objects.exists())
        ultimo = Mensaje.objects.filter(direccion="out").order_by("-creado").first().texto
        self.assertNotIn("preparando", ultimo)
        self.assertIn("No me quedó claro", ultimo)

    @override_settings(WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=True, COLA_ESPERA_SEGUNDOS=4)
    def test_espera_mientras_el_cliente_sigue_escribiendo(self):
        entrada = cola.encolar_simulado(self.local, "569001", "hola")
        turno = TurnoConversacion.objects.create(local=self.local, contacto="569001")
        esperas = []

        def dormir(segundos):  # simula que pasó el tiempo
            esperas.append(segundos)
            EntradaCola.objects.filter(pk=entrada.pk).update(creado=timezone.now() - timezone.timedelta(seconds=10))

        with patch("comandas.cola.time.sleep", side_effect=dormir):
            cola._esperar_que_termine_de_escribir(self.local.id, "569001", turno)
        self.assertEqual(len(esperas), 1)
        self.assertGreater(esperas[0], 3)


class OrdenPedidosActivosTests(BaseTest):
    """Tablero de activos: encargos por fecha/hora de entrega; los "al momento", por orden de llegada."""

    def test_orden(self):
        from datetime import date as d, time as t
        cliente = Cliente.objects.create(local=self.local, telefono="569001")
        ahora = timezone.now()

        def orden(numero, minutos, **campos):
            o = Orden.objects.create(local=self.local, cliente=cliente, numero=numero, **campos)
            Orden.objects.filter(pk=o.pk).update(creado=ahora - timezone.timedelta(minutes=minutos))

        orden(1, 30)  # al momento, el que lleva más esperando
        orden(2, 5, hora_entrega=t(13, 30))  # hora de retiro sin fecha: NO se adelanta
        orden(3, 15)
        orden(4, 1, fecha_entrega=d(2026, 12, 2), hora_entrega=t(10, 0))  # encargos: por fecha y hora
        orden(5, 2, fecha_entrega=d(2026, 12, 1), hora_entrega=t(18, 0))
        orden(6, 3, fecha_entrega=d(2026, 12, 1), hora_entrega=t(9, 0))
        user = User.objects.create_user("dueno", password="x")
        user.locales.add(self.local)
        api = APIClient()
        api.force_authenticate(user)
        numeros = [o["numero"] for o in api.get("/api/ordenes/", {"estado": "activos", "local": self.local.id}).json()["results"]]
        self.assertEqual(numeros, [6, 5, 4, 1, 3, 2])


@override_settings(WHATSAPP_SEND_REPLIES=True, WHATSAPP_ACCESS_TOKEN="tok")
class AvisoPedidoTests(BaseTest):
    """"Pedido listo" / "Va en camino": aviso por WhatsApp con texto fijo (sin IA) antes de cerrar el pedido."""

    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(local=self.local, telefono="569001", nombre="Camila Rojas")
        self.user = User.objects.create_user("dueno", password="x")
        self.user.locales.add(self.local)
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def orden(self, **campos):
        from .models import crear_orden
        return crear_orden(local=self.local, cliente=self.cliente, items=[{"producto": self.muzza, "cantidad": 1}], **campos)

    def avisar(self, orden):
        return self.api.post(f"/api/ordenes/{orden.id}/avisar/")

    @patch("comandas.whatsapp.requests.post")
    def test_pedido_listo_para_retirar(self, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"messages": [{"id": "wamid.AV1"}]}
        self.local.direccion = "Av. Providencia 1234"
        self.local.save()
        orden = self.orden(metodo_pago="efectivo")
        r = self.avisar(orden)
        self.assertEqual(r.status_code, 200, r.content)
        texto = post.call_args.kwargs["json"]["text"]["body"]
        self.assertIn("¡Hola Camila!", texto)
        self.assertIn(f"#{orden.numero} está listo para retirar en Av. Providencia 1234", texto)
        self.assertIn("Total a pagar: $8.000", texto)
        orden.refresh_from_db()
        self.assertIsNotNone(orden.avisado_en)
        self.assertEqual(orden.estado, "pendiente")  # se cierra después, con Retirado
        m = Mensaje.objects.get(wamid="wamid.AV1")
        self.assertEqual((m.direccion, m.usuario), ("out", self.user))
        self.assertFalse(self.cliente.bot_pausado)  # el bot sigue atendiendo si el cliente responde

    @patch("comandas.whatsapp.requests.post")
    def test_delivery_va_en_camino_pagado_por_transferencia(self, post):
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"messages": [{"id": "wamid.AV2"}]}
        orden = self.orden(tipo_entrega="delivery", direccion_entrega="Los Leones 220", metodo_pago="transferencia")
        self.avisar(orden)
        texto = post.call_args.kwargs["json"]["text"]["body"]
        self.assertIn("va en camino", texto)
        self.assertIn("📍 Los Leones 220", texto)
        self.assertNotIn("pagar", texto)  # ya pagó por transferencia

    @patch("comandas.whatsapp.requests.post")
    def test_si_no_sale_no_se_marca_avisado(self, post):
        post.return_value.status_code = 400
        post.return_value.json.return_value = {"error": {"code": 131047, "message": "Re-engagement"}}
        orden = self.orden()
        r = self.avisar(orden)
        self.assertEqual(r.status_code, 502)
        self.assertIn("24 h", r.json()["detail"])
        orden.refresh_from_db()
        self.assertIsNone(orden.avisado_en)

    def test_pedido_cerrado_no_se_avisa(self):
        orden = self.orden()
        orden.estado = "retirado"
        orden.save()
        self.assertEqual(self.avisar(orden).status_code, 400)

    def test_pedido_de_otro_local(self):
        otro_cliente = Cliente.objects.create(local=self.otro, telefono="569002")
        from .models import crear_orden
        ajena = crear_orden(local=self.otro, cliente=otro_cliente, items=[{"producto": self.burger, "cantidad": 1}])
        self.assertEqual(self.avisar(ajena).status_code, 404)


@override_settings(WHATSAPP_SEND_REPLIES=True, WHATSAPP_ACCESS_TOKEN="tok")
class LocalSinWhatsAppTests(BaseTest):
    @patch("comandas.whatsapp.requests.post")
    def test_aviso_queda_en_el_chat_sin_llamar_a_meta(self, post):
        self.local.whatsapp_phone_number_id = "pendiente-a"
        self.local.save()
        self.assertFalse(self.local.whatsapp_conectado)
        cliente = Cliente.objects.create(local=self.local, telefono="569001")
        from .models import crear_orden
        orden = crear_orden(local=self.local, cliente=cliente, items=[{"producto": self.muzza, "cantidad": 1}])
        user = User.objects.create_user("dueno", password="x")
        user.locales.add(self.local)
        api = APIClient()
        api.force_authenticate(user)
        r = api.post(f"/api/ordenes/{orden.id}/avisar/")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["solo_en_chat"])
        post.assert_not_called()
        self.assertEqual(Mensaje.objects.get(direccion="out").error_envio, "")


class TarjetaSoloEnLocalTests(BaseTest):
    """Locales cuya máquina de tarjeta no viaja con el delivery."""

    def setUp(self):
        super().setUp()
        self.local.hace_delivery = True
        self.local.tarjeta_solo_en_local = True
        self.local.save()

    def pedido(self, **ia):
        base = {"items": [{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}], "listo_para_confirmar": True,
                "cliente_nombre": "Ana"}
        base.update(ia)
        return procesar_mensaje_entrante(self.local, "569001", "x", parser=FakeParser(respuesta_ia(**base)))

    def test_delivery_con_tarjeta_se_rechaza_con_alternativas(self):
        r = self.pedido(tipo_entrega="delivery", direccion_entrega="Los Leones 220", metodo_pago="tarjeta")
        self.assertIn("no podemos llevar la máquina de tarjeta", r.respuesta)
        self.assertIn("efectivo", r.respuesta)
        self.assertIn("retirarlo y pagar con tarjeta en el local", r.respuesta)

    def test_retiro_con_tarjeta_se_acepta(self):
        r = self.pedido(tipo_entrega="retiro", metodo_pago="tarjeta")
        self.assertIn("¿Confirmas el pedido?", r.respuesta)

    def test_delivery_en_efectivo_se_acepta(self):
        r = self.pedido(tipo_entrega="delivery", direccion_entrega="Los Leones 220", metodo_pago="efectivo")
        self.assertIn("¿Confirmas el pedido?", r.respuesta)

    def test_el_prompt_explica_la_diferencia(self):
        prompt = GeminiOrderParser.construir_system_prompt(self.local)
        self.assertIn("para delivery solo", prompt)
        self.assertIn("no va con el delivery", prompt)

    def test_sin_la_opcion_todo_sigue_igual(self):
        self.local.tarjeta_solo_en_local = False
        self.local.save()
        r = self.pedido(tipo_entrega="delivery", direccion_entrega="Los Leones 220", metodo_pago="tarjeta")
        self.assertIn("¿Confirmas el pedido?", r.respuesta)

    def test_configuracion_no_deja_delivery_sin_medio_de_pago(self):
        from .serializers import LocalSerializer
        s = LocalSerializer(self.local, data={"acepta_efectivo": False, "acepta_transferencia": False, "acepta_tarjeta": True}, partial=True)
        self.assertFalse(s.is_valid())
        self.assertIn("tarjeta_solo_en_local", s.errors)


class OrdenAdjuntoGeminiTests(BaseTest):
    """La nota de voz va después del texto (antes, con contexto largo, Gemini a veces la ignoraba)."""

    def contenido_enviado(self, adjunto):
        capturado = {}

        class Resp:
            text = json.dumps(respuesta_ia(respuesta="ok"))

        def falso(contenido, config):
            capturado["contenido"] = contenido
            return Resp()

        parser = GeminiOrderParser()
        with patch.object(parser, "_generar_con_reintentos", side_effect=falso):
            parser.interpretar(self.local.id, "", adjunto=adjunto)
        return capturado["contenido"]

    def test_audio_va_despues_del_texto(self):
        contenido = self.contenido_enviado(Adjunto(datos=b"OggS", mime_type="audio/ogg", tipo="audio"))
        self.assertIsInstance(contenido[0], str)
        self.assertEqual(contenido[1].inline_data.mime_type, "audio/ogg")

    def test_imagen_y_pdf_siguen_antes_del_texto(self):
        for tipo, mime in (("imagen", "image/jpeg"), ("documento", "application/pdf")):
            contenido = self.contenido_enviado(Adjunto(datos=b"x", mime_type=mime, tipo=tipo))
            self.assertEqual(contenido[0].inline_data.mime_type, mime)
            self.assertIsInstance(contenido[1], str)


class LocalCerradoSinIATests(BaseTest):
    """Local al momento y cerrado: un aviso fijo sin IA y después silencio hasta que abra."""

    def setUp(self):
        super().setUp()
        # Martes a domingo 19:00 a 00:00, lunes cerrado
        self.local.horario_semanal = {d: {"abierto": True, "desde": "19:00", "hasta": "00:00"}
                                      for d in ["mar", "mie", "jue", "vie", "sab", "dom"]}
        self.local.horario_semanal["lun"] = {"abierto": False, "desde": "19:00", "hasta": "00:00"}
        self.local.save()

    def en(self, texto):
        return patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime.strptime(texto, "%Y-%m-%d %H:%M")))

    def mandar(self, cuando, texto="hola", parser=None):
        parser = parser or FakeParser(respuesta_ia(intencion="saludo", respuesta="¡Hola!"))
        with self.en(cuando):
            return procesar_mensaje_entrante(self.local, "5491111", texto, parser=parser), parser

    def test_avisa_una_vez_y_despues_no_responde(self):
        r, parser = self.mandar("2026-11-03 10:00")  # martes de mañana: cerrado
        self.assertTrue(r.respuesta.startswith("Ahora estamos cerrados"))
        self.assertIn("Martes a Domingo: 19:00 a 00:00", r.respuesta)
        self.assertEqual(parser.llamadas, [])
        r, parser = self.mandar("2026-11-03 10:05", "quiero una pizza")
        self.assertIsNone(r.respuesta)
        self.assertEqual(parser.llamadas, [])
        # Todo queda en el chat; nada cuenta para el plan ni gasta IA
        cliente = self.local.clientes.get()
        self.assertEqual(cliente.mensajes.filter(direccion="in").count(), 2)
        self.assertEqual(cliente.mensajes.filter(direccion="out").count(), 1)
        self.assertFalse(cliente.mensajes.filter(atendido_por_bot=True).exists())
        self.assertFalse(ConsumoIA.objects.exists())

    def test_al_abrir_vuelve_a_atender_con_bienvenida(self):
        self.local.menu_al_saludar = True
        self.local.save()
        self.mandar("2026-11-03 10:00")
        r, parser = self.mandar("2026-11-03 19:30")  # ya abrió
        self.assertEqual(len(parser.llamadas), 1)
        self.assertTrue(parser.primera_vez)  # el aviso de cerrado no cuenta como "ya respondió"

    def test_nuevo_cierre_avisa_de_nuevo(self):
        self.mandar("2026-11-03 10:00")
        self.mandar("2026-11-03 20:00")  # abierto: lo atiende la IA
        r, parser = self.mandar("2026-11-04 01:00")  # cerró de nuevo
        self.assertTrue(r.respuesta.startswith("Ahora estamos cerrados"))
        self.assertEqual(parser.llamadas, [])

    def test_con_pedido_en_curso_se_atiende_normal(self):
        with self.en("2026-11-03 23:50"):
            ia = respuesta_ia(pedido_confirmado=True, items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}])
            procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia))
        r, parser = self.mandar("2026-11-04 00:10", "te mando el comprobante")
        self.assertEqual(len(parser.llamadas), 1)

    def test_no_aplica_a_encargos(self):
        self.local.tipo_pedidos = Local.TipoPedidos.ENCARGO
        self.local.save()
        r, parser = self.mandar("2026-11-03 10:00")
        self.assertEqual(len(parser.llamadas), 1)

    def test_con_pedido_en_curso_no_confirma_otro_con_el_local_cerrado(self):
        with self.en("2026-11-03 23:50"):
            ia = respuesta_ia(pedido_confirmado=True, items=[{"producto_id": self.muzza.id, "cantidad": 1, "notas": ""}])
            procesar_mensaje_entrante(self.local, "5491111", "sí", parser=FakeParser(ia))
        ia = respuesta_ia(pedido_confirmado=True, items=[{"producto_id": self.muzza.id, "cantidad": 2, "notas": ""}])
        r, parser = self.mandar("2026-11-04 00:10", "y otra más", parser=FakeParser(ia))
        self.assertIsNone(r.orden)
        self.assertTrue(r.respuesta.startswith("Ahora estamos cerrados"))

    def test_abrio_entre(self):
        m = lambda t: timezone.make_aware(datetime.strptime(t, "%Y-%m-%d %H:%M"))
        self.assertFalse(self.local.abrio_entre(m("2026-11-03 01:00"), m("2026-11-03 18:55")))
        self.assertTrue(self.local.abrio_entre(m("2026-11-03 01:00"), m("2026-11-04 01:00")))
        self.assertFalse(self.local.abrio_entre(m("2026-11-02 00:30"), m("2026-11-03 18:00")))  # lunes entero cerrado
        self.assertTrue(self.local.abrio_entre(m("2026-10-01 10:00"), m("2026-11-03 10:00")))  # semanas después


class RespuestaMeta:
    """Respuesta falsa de requests para la Graph API."""

    def __init__(self, datos, status_code=200):
        self._datos, self.status_code = datos, status_code
        self.text = json.dumps(datos)

    def json(self):
        return self._datos


def meta_falsa(llamadas, fallar=()):
    """Simula la Graph API: responde según la ruta y anota cada llamada (método, ruta, kwargs)."""

    def request(metodo, url, headers=None, timeout=None, **kwargs):
        ruta = url.split("/v", 1)[1].split("/", 1)[1]
        llamadas.append((metodo, ruta, kwargs))
        if any(f in ruta for f in fallar):
            return RespuestaMeta({"error": {"code": 100, "message": "falló"}}, 400)
        if ruta == "oauth/access_token":
            return RespuestaMeta({"access_token": "TOKEN-LOCAL", "token_type": "bearer"})
        if ruta == "55500011":
            return RespuestaMeta({"display_phone_number": "+56 9 1234 5678", "verified_name": "Pizzería A", "is_on_biz_app": True})
        return RespuestaMeta({"success": True})

    return request


@override_settings(WHATSAPP_APP_SECRET="appsecret", WHATSAPP_APP_ID="999", WHATSAPP_API_VERSION="v27.0")
class ConectarWhatsAppTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.local.whatsapp_phone_number_id = "pendiente-a"
        self.local.save()
        self.dueño = User.objects.create_user("dueño_wa", password="x")
        self.local.usuarios.add(self.dueño)
        self.api = APIClient()
        self.api.force_authenticate(self.dueño)
        from .permisos import generar_token_config
        self.api.credentials(HTTP_X_CONFIG_TOKEN=generar_token_config(self.dueño))
        self.datos = {"code": "CODIGO", "phone_number_id": "55500011", "waba_id": "77700022", "business_id": "88800033"}
        aceptar_documentos(self.api, self.local)

    def conectar(self, llamadas, fallar=(), **extra):
        with patch("comandas.conexion_whatsapp.requests.request", side_effect=meta_falsa(llamadas, fallar)):
            return self.api.post(f"/api/locales/{self.local.id}/conectar_whatsapp/", {**self.datos, **extra}, format="json")

    def test_coexistencia_conecta_suscribe_y_sincroniza_sin_registrar(self):
        llamadas = []
        r = self.conectar(llamadas)
        self.assertEqual(r.status_code, 200, r.content)
        rutas = [(m, ruta) for m, ruta, _ in llamadas]
        self.assertEqual(rutas, [
            ("GET", "oauth/access_token"),
            ("POST", "77700022/subscribed_apps"),
            ("GET", "55500011"),
            ("POST", "55500011/smb_app_data"),
            ("POST", "55500011/smb_app_data"),
        ])
        self.assertEqual(llamadas[0][2]["params"], {"client_id": "999", "client_secret": "appsecret", "code": "CODIGO"})
        self.assertEqual([c[2]["json"]["sync_type"] for c in llamadas[3:]], ["smb_app_state_sync", "history"])
        self.local.refresh_from_db()
        self.assertTrue(self.local.whatsapp_conectado)
        self.assertTrue(self.local.whatsapp_coexistencia)
        self.assertEqual(self.local.whatsapp_phone_number_id, "55500011")
        self.assertEqual(self.local.whatsapp_waba_id, "77700022")
        self.assertEqual(self.local.token_whatsapp, "TOKEN-LOCAL")
        self.assertNotIn("TOKEN-LOCAL", self.local.whatsapp_access_token)  # en la base queda cifrado
        self.assertEqual(self.local.whatsapp_numero, "+56 9 1234 5678")
        self.assertEqual(self.local.whatsapp_pin, "")
        self.assertTrue(r.json()["local"]["whatsapp_conectado"])
        self.assertNotIn("whatsapp_access_token", r.json()["local"])

    def test_numero_solo_api_se_registra_con_pin(self):
        self.datos["phone_number_id"] = "55500099"  # consultar_numero no trae is_on_biz_app
        llamadas = []
        r = self.conectar(llamadas, coexistencia=False)
        self.assertEqual(r.status_code, 200, r.content)
        registro = [c for c in llamadas if c[1] == "55500099/register"]
        self.assertEqual(len(registro), 1)
        self.local.refresh_from_db()
        self.assertEqual(registro[0][2]["json"]["pin"], self.local.whatsapp_pin)
        self.assertEqual(len(self.local.whatsapp_pin), 6)
        self.assertFalse(self.local.whatsapp_coexistencia)
        self.assertFalse(any("smb_app_data" in c[1] for c in llamadas))

    def test_falla_de_meta_no_deja_al_local_a_medias(self):
        r = self.conectar([], fallar=("subscribed_apps",))
        self.assertEqual(r.status_code, 400)
        self.assertIn("recibir los mensajes", r.json()["detail"])
        self.local.refresh_from_db()
        self.assertEqual(self.local.whatsapp_phone_number_id, "pendiente-a")
        self.assertFalse(self.local.whatsapp_conectado)

    def test_falla_de_sincronizacion_se_informa_pero_conecta(self):
        r = self.conectar([], fallar=("smb_app_data",))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(set(r.json()["errores_sincronizacion"]), {"contactos", "historial"})
        self.local.refresh_from_db()
        self.assertTrue(self.local.whatsapp_conectado)

    def test_numero_de_otro_local_se_rechaza(self):
        self.otro.whatsapp_phone_number_id = "55500011"
        self.otro.save()
        llamadas = []
        r = self.conectar(llamadas)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(llamadas, [])

    def test_exige_configuracion_desbloqueada(self):
        self.api.credentials()
        r = self.conectar([])
        self.assertEqual(r.status_code, 403)

    def test_me_entrega_ids_de_meta(self):
        with override_settings(WHATSAPP_ES_CONFIG_ID="1758", SIMULACION_HABILITADA=False):
            meta = self.api.get("/api/me/").json()["meta"]
        self.assertEqual(meta, {"app_id": "999", "config_id": "1758", "simulacion": False})


@override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True, WHATSAPP_SEND_REPLIES=False, WHATSAPP_PROCESAR_EN_SEGUNDO_PLANO=False)
class AvisosDeCuentaTests(BaseTest):
    def post(self, field, value, entry_id="77700022"):
        payload = {"object": "whatsapp_business_account", "entry": [{"id": entry_id, "changes": [{"field": field, "value": value}]}]}
        return self.client.post("/webhooks/whatsapp/", json.dumps(payload), content_type="application/json")

    def setUp(self):
        super().setUp()
        self.local.whatsapp_waba_id = "77700022"
        self.local.save()

    def test_desconexion_desde_la_app_y_reconexion(self):
        r = self.post("account_update", {"event": "PARTNER_REMOVED", "disconnection_info": {"reason": "ACCOUNT_DISCONNECTED", "initiated_by": "USER"}})
        self.assertEqual(r.status_code, 200)
        self.local.refresh_from_db()
        self.assertEqual(self.local.whatsapp_desconexion, "ACCOUNT_DISCONNECTED")
        self.assertFalse(self.local.whatsapp_conectado)
        self.otro.refresh_from_db()
        self.assertTrue(self.otro.whatsapp_conectado)

        self.post("account_update", {"event": "ACCOUNT_RECONNECTED"})
        self.local.refresh_from_db()
        self.assertTrue(self.local.whatsapp_conectado)

    def test_otros_eventos_y_waba_vacia_no_tocan_locales(self):
        self.post("account_update", {"event": "VERIFIED_ACCOUNT"})
        self.post("account_update", {"event": "PARTNER_REMOVED"}, entry_id="")
        self.assertEqual(Local.objects.exclude(whatsapp_desconexion="").count(), 0)

    @patch("comandas.services.GeminiOrderParser.interpretar")
    def test_historial_no_se_procesa_como_mensajes_nuevos(self, mock_ia):
        value = {
            "messaging_product": "whatsapp",
            "metadata": {"phone_number_id": "111"},
            "history": [{"metadata": {"phase": 0, "chunk_order": 1, "progress": 100}, "threads": [
                {"id": "5491155", "messages": [{"from": "5491155", "id": "wamid.H1", "type": "text", "text": {"body": "hola"}}]},
            ]}],
        }
        self.assertEqual(self.post("history", value).status_code, 200)
        mock_ia.assert_not_called()
        self.assertEqual(Mensaje.objects.count(), 0)


class CifradoTokensTests(TestCase):
    @override_settings(TOKENS_CLAVE="", DEBUG=True)  # en desarrollo basta SECRET_KEY
    def test_token_queda_cifrado_y_se_lee_descifrado(self):
        local = Local.objects.create(nombre="X", slug="x", whatsapp_phone_number_id="333", whatsapp_access_token="SECRETO")
        local.refresh_from_db()
        self.assertTrue(local.whatsapp_access_token.startswith("enc:"))
        self.assertNotIn("SECRETO", local.whatsapp_access_token)
        self.assertEqual(local.token_whatsapp, "SECRETO")
        local.save()  # guardar de nuevo no lo cifra dos veces
        local.refresh_from_db()
        self.assertEqual(local.token_whatsapp, "SECRETO")

    def test_rotacion_de_clave_y_texto_plano_antiguo(self):
        from cryptography.fernet import Fernet
        from django.core.management import call_command
        from . import cifrado
        vieja, nueva = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        with override_settings(TOKENS_CLAVE=vieja):
            local = Local.objects.create(nombre="X", slug="x", whatsapp_phone_number_id="333", whatsapp_access_token="SECRETO")
            Local.objects.filter(pk=local.pk).update(whatsapp_access_token="PLANO")  # dato antiguo sin cifrar
            Local.objects.create(nombre="Y", slug="y", whatsapp_phone_number_id="444", whatsapp_access_token="OTRO")
        with override_settings(TOKENS_CLAVE=f"{nueva},{vieja}"):
            call_command("recifrar_tokens", stdout=open("/dev/null", "w"))
        with override_settings(TOKENS_CLAVE=nueva):  # ya sin la clave vieja
            self.assertEqual(Local.objects.get(slug="x").token_whatsapp, "PLANO")
            self.assertEqual(Local.objects.get(slug="y").token_whatsapp, "OTRO")
        with override_settings(TOKENS_CLAVE=vieja):  # clave equivocada: "" y no revienta
            self.assertEqual(cifrado.descifrar(Local.objects.get(slug="y").whatsapp_access_token), "")

    @override_settings(TOKENS_CLAVE="", DEBUG=False)
    def test_produccion_sin_clave_falla_claro(self):
        from django.core.exceptions import ImproperlyConfigured
        with self.assertRaises(ImproperlyConfigured):
            Local.objects.create(nombre="X", slug="x", whatsapp_phone_number_id="333", whatsapp_access_token="SECRETO")


def aceptar_documentos(api, local, **cambios):
    from . import legal
    datos = {
        "razon_social": "Pizzería A SpA", "rut": "76.086.428-5", "representante": "Ana Pérez", "email": "ana@a.cl",
        "acepta_terminos": True, "acepta_encargo": True, "declara_facultado": True,
        "versiones": {d["tipo"]: d["version"] for d in legal.documentos_vigentes()},
        **cambios,
    }
    return api.post(f"/api/locales/{local.id}/aceptar_legal/", datos, format="json", HTTP_X_FORWARDED_FOR="200.1.2.3, 10.0.0.1")


class AceptacionLegalTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.dueño = User.objects.create_user("dueño_legal", password="x")
        self.local.usuarios.add(self.dueño)
        self.api = APIClient()
        self.api.force_authenticate(self.dueño)
        from .permisos import generar_token_config
        self.api.credentials(HTTP_X_CONFIG_TOKEN=generar_token_config(self.dueño))

    def test_aceptar_registra_evidencia_de_ambos_documentos(self):
        from .models import AceptacionLegal
        from . import legal
        antes = self.api.get(f"/api/locales/{self.local.id}/legal/").json()
        self.assertEqual(antes["pendientes"], ["terminos", "encargo"])
        self.assertIsNone(antes["ultima"])

        r = aceptar_documentos(self.api, self.local)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["pendientes"], [])
        self.assertEqual(r.json()["ultima"]["rut"], "76086428-5")
        registros = AceptacionLegal.objects.filter(local=self.local)
        self.assertEqual(set(registros.values_list("documento", flat=True)), {"terminos", "encargo"})
        enc = registros.get(documento="encargo")
        self.assertEqual(enc.ip, "200.1.2.3")
        self.assertEqual(enc.usuario, self.dueño)
        self.assertEqual(enc.hash_texto, legal.huella("encargo"))
        self.assertEqual(len(enc.hash_texto), 64)

    def test_rut_invalido_casillas_y_versiones_viejas_se_rechazan(self):
        self.assertIn("RUT", str(aceptar_documentos(self.api, self.local, rut="76.086.428-1").json()))
        self.assertEqual(aceptar_documentos(self.api, self.local, acepta_encargo=False).status_code, 400)
        self.assertEqual(aceptar_documentos(self.api, self.local, declara_facultado=False).status_code, 400)
        r = aceptar_documentos(self.api, self.local, versiones={"terminos": "1 de enero de 2020", "encargo": "x"})
        self.assertIn("Recarga", str(r.json()))
        self.assertEqual(self.local.aceptaciones_legales.count(), 0)

    def test_conectar_sin_aceptar_se_bloquea_sin_llamar_a_meta(self):
        with patch("comandas.conexion_whatsapp.requests.request") as meta:
            r = self.api.post(f"/api/locales/{self.local.id}/conectar_whatsapp/",
                              {"code": "C", "phone_number_id": "55500011", "waba_id": "77700022"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["code"], "legal_pendiente")
        meta.assert_not_called()

    def test_aceptar_exige_configuracion_desbloqueada(self):
        self.api.credentials()
        self.assertEqual(aceptar_documentos(self.api, self.local).status_code, 403)

    def test_normalizar_rut(self):
        from .legal import normalizar_rut
        self.assertEqual(normalizar_rut("12.345.678-5"), "12345678-5")
        self.assertEqual(normalizar_rut("76.086.428-5"), "76086428-5")
        self.assertIsNone(normalizar_rut("abc"))
        self.assertIsNone(normalizar_rut("12.345.678-9"))

    def test_paginas_publicas_de_los_documentos(self):
        for ruta in ("/terminos/", "/encargo-de-datos/"):
            r = self.client.get(ruta)
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, "16 de diciembre de 2026")
        self.assertContains(self.client.get("/encargo-de-datos/"), "15 bis")


@override_settings(SITIO_URL="https://comandabot.cl", WHATSAPP_SEND_REPLIES=False)
class AvisoPrivacidadTests(BaseTest):
    def aceptar(self, local):
        from . import legal
        from .models import AceptacionLegal
        for tipo in legal.DOCUMENTOS:
            AceptacionLegal.objects.create(
                local=local, documento=tipo, version=legal.version(tipo), hash_texto="x" * 64,
                razon_social="Pizzería A SpA", rut="76086428-5", representante="Ana", email="ana@a.cl",
            )

    def test_primera_respuesta_lleva_el_aviso_una_sola_vez(self):
        self.aceptar(self.local)
        r1 = procesar_mensaje_entrante(self.local, "5491111", "hola", parser=FakeParser(respuesta_ia(respuesta="¡Hola!")))
        self.assertTrue(r1.respuesta.startswith("¡Hola!"))
        self.assertIn("asistente automático de Pizzería A", r1.respuesta)
        self.assertIn("https://comandabot.cl/privacidad/a/", r1.respuesta)
        self.assertEqual(r1.registro_respuesta.texto, r1.respuesta)  # el chat muestra lo mismo que se envía
        r2 = procesar_mensaje_entrante(self.local, "5491111", "una muzza", parser=FakeParser(respuesta_ia(respuesta="Dale")))
        self.assertEqual(r2.respuesta, "Dale")
        self.assertIsNotNone(Cliente.objects.get(local=self.local, telefono="5491111").aviso_privacidad_en)

    def test_sin_condiciones_aceptadas_no_hay_aviso(self):
        r = procesar_mensaje_entrante(self.local, "5491111", "hola", parser=FakeParser(respuesta_ia(respuesta="¡Hola!")))
        self.assertEqual(r.respuesta, "¡Hola!")
        self.assertIsNone(Cliente.objects.get(local=self.local, telefono="5491111").aviso_privacidad_en)

    def test_error_de_la_ia_no_gasta_el_aviso(self):
        self.aceptar(self.local)

        class Falla:
            ultimo_uso = None

            def interpretar(self, *a, **k):
                raise GeminiError("caído")

        r = procesar_mensaje_entrante(self.local, "5491111", "hola", parser=Falla())
        self.assertEqual(r.respuesta, RESPUESTA_ERROR_IA)
        self.assertIsNone(Cliente.objects.get(local=self.local, telefono="5491111").aviso_privacidad_en)

    def test_pagina_de_privacidad_del_local(self):
        self.assertEqual(self.client.get("/privacidad/a/").status_code, 404)  # sin condiciones aceptadas
        self.aceptar(self.local)
        r = self.client.get("/privacidad/a/")
        self.assertContains(r, "Aviso de privacidad de Pizzería A")
        self.assertContains(r, "76086428-5")
        self.assertContains(r, "ana@a.cl")
        self.assertEqual(self.client.get("/privacidad/no-existe/").status_code, 404)


class LoginPanelConSesionAbiertaTests(TestCase):
    """El login del panel (/api/auth/token/) no debe exigir CSRF aunque el navegador tenga sesión del admin."""

    def test_token_con_sesion_de_admin_abierta(self):
        from django.contrib.auth import get_user_model
        from django.test import Client

        User = get_user_model()
        User.objects.create_superuser("admin", "a@a.cl", "clave-admin-123")
        User.objects.create_user("dueno", password="clave-dueno-123")
        c = Client(enforce_csrf_checks=True)
        self.assertTrue(c.login(username="admin", password="clave-admin-123"))
        r = c.post("/api/auth/token/", {"username": "dueno", "password": "clave-dueno-123"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("token", r.json())


class RespaldosTests(TestCase):
    """Respaldo de la base a R2 (cliente falso: sin red)."""

    class FakeR2:
        def __init__(self):
            self.objetos = {}

        def put_object(self, Bucket, Key, Body, ContentType=None):
            self.objetos[Key] = Body

        def delete_object(self, Bucket, Key):
            self.objetos.pop(Key, None)

        def list_objects_v2(self, Bucket, Prefix="", **kw):
            return {"Contents": [{"Key": k} for k in sorted(self.objetos) if k.startswith(Prefix)], "IsTruncated": False}

    def setUp(self):
        from comandas.models import Local

        Local.objects.create(nombre="Local R", slug="local-r", whatsapp_phone_number_id="123")

    @override_settings(R2_BUCKET_RESPALDOS="b", RESPALDOS_DIAS=30)
    def test_respaldo_contiene_la_base_y_rota_los_antiguos(self):
        import gzip
        import json
        from datetime import datetime, timedelta, timezone as tz

        from comandas import respaldos

        r2 = self.FakeR2()
        r2.objetos["respaldos/2026-01-01_0300.json.gz"] = b"viejo"  # más de 30 días: se borra
        r2.objetos["respaldos/2026-12-01_0300.json.gz"] = b"reciente"  # se conserva
        ahora = datetime(2026, 12, 11, 12, 0, tzinfo=tz.utc)
        clave = respaldos.respaldar(r2, ahora=ahora)
        datos = json.loads(gzip.decompress(r2.objetos[clave]))
        self.assertTrue(any(d["model"] == "comandas.local" and d["fields"]["slug"] == "local-r" for d in datos))
        self.assertNotIn("respaldos/2026-01-01_0300.json.gz", r2.objetos)
        self.assertIn("respaldos/2026-12-01_0300.json.gz", r2.objetos)
        self.assertTrue(respaldos.hay_respaldo_de_hoy(r2, ahora=ahora))
        self.assertFalse(respaldos.hay_respaldo_de_hoy(r2, ahora=ahora + timedelta(days=1)))

    def test_sin_r2_configurado_no_respalda(self):
        from django.core.management import call_command

        from io import StringIO

        out = StringIO()
        call_command("respaldar_bd", "--si-toca", stdout=out)
        self.assertIn("desactivados", out.getvalue())


class PaginasDeErrorTests(TestCase):
    """Páginas de error con la marca, JSON en /api/ y healthcheck de Railway."""

    def test_404_html_en_el_sitio_y_json_en_la_api(self):
        r = self.client.get("/esta-ruta-no-existe/")
        self.assertEqual(r.status_code, 404)
        self.assertIn("No encontramos esa página", r.content.decode())
        self.assertIn("noindex", r.content.decode())
        r = self.client.get("/api/ruta-que-no-existe/")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r["Content-Type"], "application/json")
        self.assertEqual(r.json(), {"detail": "No encontrado."})

    def test_500_se_renderiza_sin_contexto_ni_base_de_datos(self):
        from django.test import RequestFactory

        from comandas import errores

        r = errores.error_500(RequestFactory().get("/panel/"))
        self.assertEqual(r.status_code, 500)
        self.assertIn("Algo falló de nuestro lado", r.content.decode())
        r = errores.error_500(RequestFactory().post("/webhooks/whatsapp/"))
        self.assertEqual(r["Content-Type"], "application/json")

    def test_400_y_403(self):
        from django.test import RequestFactory

        from comandas import errores

        self.assertIn("No pudimos entender", errores.error_400(RequestFactory().get("/x/")).content.decode())
        self.assertIn("No tienes permiso", errores.error_403(RequestFactory().get("/x/")).content.decode())

    def test_csrf_fallido_muestra_la_pagina_de_seguridad(self):
        from django.test import Client

        r = Client(enforce_csrf_checks=True).post("/admin/login/", {"username": "a", "password": "b"})
        self.assertEqual(r.status_code, 403)
        self.assertIn("sesión de seguridad venció", r.content.decode())

    def test_salud(self):
        r = self.client.get("/salud/")
        self.assertEqual((r.status_code, r.content), (200, b"ok"))


class ExportarSitioTests(TestCase):
    def test_los_enlaces_al_panel_apuntan_al_dominio_del_panel(self):
        from comandas.management.commands.exportar_sitio import con_panel

        html = '<a class="ingresar" href="/panel/">Ingresar</a> <a href="/privacidad/">x</a> <a href="/panel/">panel</a>'
        out = con_panel(html, "https://panel.comandabot.cl/")
        self.assertEqual(out.count('href="https://panel.comandabot.cl/"'), 2)
        self.assertIn('href="/privacidad/"', out)
        self.assertNotIn('href="/panel/"', out)


class SeguridadTests(TestCase):
    """Tope de intentos de login, webhook sin firma, cierre de sesión que revoca el token."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)
        User.objects.create_user("dueno", password="clave-correcta-1")
        User.objects.create_user("otro", password="clave-correcta-2")

    def test_login_del_panel_se_bloquea_tras_5_intentos_por_usuario(self):
        for _ in range(5):
            r = self.client.post("/api/auth/token/", {"username": "dueno", "password": "mala"})
            self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/auth/token/", {"username": "dueno", "password": "clave-correcta-1"})
        self.assertEqual(r.status_code, 429)  # ni la clave correcta pasa mientras dure el bloqueo
        self.assertEqual(r["Retry-After"], "60")
        self.assertIn("Demasiados intentos", r.json()["detail"])
        # otro usuario no se ve afectado
        r = self.client.post("/api/auth/token/", {"username": "otro", "password": "clave-correcta-2"})
        self.assertEqual(r.status_code, 200)

    def test_el_limite_tambien_aplica_con_json_y_con_mayusculas(self):
        for _ in range(5):
            self.client.post("/api/auth/token/", {"username": "dueno", "password": "mala"}, content_type="application/json")
        r = self.client.post("/api/auth/token/", {"username": "DUENO", "password": "x"}, content_type="application/json")
        self.assertEqual(r.status_code, 429)

    def test_login_del_admin_tambien_tiene_tope(self):
        for _ in range(5):
            self.client.post("/admin/login/", {"username": "dueno", "password": "mala"})
        r = self.client.post("/admin/login/", {"username": "dueno", "password": "mala"})
        self.assertEqual(r.status_code, 429)
        self.assertIn("Demasiados intentos", r.content.decode())

    def test_un_login_normal_no_se_ve_afectado(self):
        r = self.client.post("/api/auth/token/", {"username": "dueno", "password": "clave-correcta-1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("token", r.json())

    @override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=False)
    def test_webhook_sin_secreto_en_produccion_rechaza_todo(self):
        r = self.client.post("/webhooks/whatsapp/", {"entry": []}, content_type="application/json")
        self.assertEqual(r.status_code, 403)

    @override_settings(WHATSAPP_APP_SECRET="", WHATSAPP_PERMITIR_SIN_FIRMA=True)
    def test_webhook_sin_secreto_en_desarrollo_acepta(self):
        r = self.client.post("/webhooks/whatsapp/", {"entry": []}, content_type="application/json")
        self.assertEqual(r.status_code, 200)

    def test_cerrar_sesion_revoca_el_token_en_el_servidor(self):
        token = self.client.post("/api/auth/token/", {"username": "dueno", "password": "clave-correcta-1"}).json()["token"]
        cab = {"HTTP_AUTHORIZATION": f"Token {token}"}
        self.assertEqual(self.client.get("/api/me/", **cab).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/logout/", **cab).status_code, 204)
        self.assertEqual(self.client.get("/api/me/", **cab).status_code, 401)  # el token ya no sirve

    def test_cerrar_sesion_exige_estar_autenticado(self):
        self.assertEqual(self.client.post("/api/auth/logout/").status_code, 401)


class EnlacesAlInicioTests(TestCase):
    """En el dominio del panel "/" lleva al panel: el menú de las páginas legales debe ir a la portada real."""

    @override_settings(PANEL_EN_RAIZ=True, PORTADA_URL="https://comandabot.cl")
    def test_en_el_dominio_del_panel_el_menu_va_a_la_portada(self):
        html = self.client.get("/terminos/").content.decode()
        for ancla in ("como-funciona", "para-quien", "preguntas"):
            self.assertIn(f'href="https://comandabot.cl/#{ancla}"', html)
        self.assertIn('class="marca" href="https://comandabot.cl/"', html)
        self.assertNotIn('href="/#para-quien"', html)

    @override_settings(PANEL_EN_RAIZ=False)
    def test_sin_panel_en_raiz_los_enlaces_siguen_relativos(self):
        html = self.client.get("/terminos/").content.decode()
        self.assertIn('href="/#para-quien"', html)
        self.assertNotIn("comandabot.cl/#", html)


class PagoDelLocalTests(BaseTest):
    """Administración marca vencido al local cuya fecha `pagado_hasta` ya pasó (solo avisa, no corta el bot)."""

    def test_pago_al_dia_vencido_y_sin_fecha(self):
        from datetime import date, timedelta

        hoy = date.today()
        self.local.pagado_hasta = hoy - timedelta(days=3)
        self.local.save()
        self.otro.pagado_hasta = hoy + timedelta(days=5)
        self.otro.save()
        user = User.objects.create_user("adm", password="x", is_superuser=True)
        api = APIClient()
        api.force_authenticate(user)
        datos = api.get("/api/admin/resumen/").json()
        fila = next(f for f in datos["locales"] if f["id"] == self.local.id)
        self.assertEqual((fila["dias_pago"], fila["pago_vencido"]), (-3, True))
        al_dia = next(f for f in datos["locales"] if f["id"] == self.otro.id)
        self.assertEqual((al_dia["dias_pago"], al_dia["pago_vencido"]), (5, False))
        self.assertEqual(datos["totales"]["pagos_vencidos"], 1)
        sin = [f for f in datos["locales"] if f["pagado_hasta"] is None]
        self.assertEqual(datos["totales"]["sin_fecha_de_pago"], len([f for f in sin if f["activo"]]))
        # El bot sigue funcionando aunque esté vencido
        self.assertTrue(Local.objects.get(pk=self.local.pk).bot_activo)
