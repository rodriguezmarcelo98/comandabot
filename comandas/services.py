"""
Lógica de negocio de ComandaBot.

- GeminiOrderParser: arma el prompt con el contexto del local, llama a Gemini
  Flash y devuelve un JSON estructurado con la interpretación del pedido.
- procesar_mensaje_entrante: orquesta todo el flujo de un mensaje de cliente
  (registro, historial, IA, validación contra el catálogo y creación de la orden).
"""

import json
import unicodedata
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import httpx2
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    DIAS,
    INSTRUCCIONES_BOT_POR_DEFECTO,
    NOMBRES_DIAS,
)
from .models import Cliente, Comprobante, ConsumoIA, Local, Mensaje, MetodoPago, Orden, Producto, crear_orden, formatear_precio

logger = logging.getLogger(__name__)

MAX_CANTIDAD_POR_ITEM = 50

RESPUESTA_ERROR_IA = (
    "Disculpa, tuvimos un problema procesando tu mensaje 🙏. ¿Puedes repetirlo en unos minutos? "
    "Si es urgente, comunícate directamente con el local."
)


ETIQUETAS_PAGO = {
    MetodoPago.EFECTIVO: "efectivo",
    MetodoPago.TRANSFERENCIA: "transferencia",
    MetodoPago.TARJETA: "tarjeta de débito/crédito",
}
ICONOS_PAGO = {MetodoPago.EFECTIVO: "💵", MetodoPago.TRANSFERENCIA: "🏦", MetodoPago.TARJETA: "💳"}


def fecha_legible(fecha):
    """Ej: 'viernes 08/11'."""
    return f"{NOMBRES_DIAS[DIAS[fecha.weekday()]].lower()} {fecha:%d/%m}"


def _pagos_aceptados(local, tipo_entrega=None):
    nombres = [ETIQUETAS_PAGO[m] for m in local.metodos_pago(tipo_entrega)]
    if len(nombres) > 1:
        return ", ".join(nombres[:-1]) + " o " + nombres[-1]
    return nombres[0] if nombres else "los medios que indique el local"


MENU_SCHEMA = {
    "type": "object",
    "properties": {
        "productos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "nombre": {"type": "string"},
                    "precio": {"type": ["integer", "null"]},
                    "categoria": {"type": "string"},
                    "descripcion": {"type": "string"},
                },
                "required": ["nombre", "precio"],
            },
        },
        "advertencias": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["productos"],
}


class GeminiError(Exception):
    """Gemini no respondió o devolvió algo que no se puede interpretar."""


# JSON Schema de la respuesta: Gemini está obligado a respetarlo (structured output).
RESPUESTA_SCHEMA = {
    "type": "object",
    "properties": {
        "intencion": {
            "type": "string",
            "enum": ["pedido", "consulta", "saludo", "otro"],
            "description": "Qué quiere el cliente con este mensaje.",
        },
        "items": {
            "type": "array",
            "description": "Productos del pedido acumulado en la conversación (no solo de este mensaje).",
            "items": {
                "type": "object",
                "properties": {
                    "producto_id": {"type": "integer"},
                    "cantidad": {"type": "integer"},
                    "notas": {
                        "type": "string",
                        "description": (
                            "Solo aclaraciones sobre ESTE producto (sin cebolla, bien cocido, el mensaje sobre la torta). "
                            "La hora de retiro va en `hora_entrega`; el pago o indicaciones de entrega, en las `notas` del pedido. "
                            "Vacío si no hay: nunca 'sin mensaje', 'ninguna', 'normal'."
                        ),
                    },
                },
                "required": ["producto_id", "cantidad"],
            },
        },
        "productos_no_encontrados": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Lo que el cliente pidió y NO está en el menú o está agotado.",
        },
        "cliente_nombre": {"type": "string"},
        "tipo_entrega": {"type": "string", "enum": ["delivery", "retiro", "indefinido"]},
        "metodo_pago": {"type": "string", "enum": ["efectivo", "transferencia", "tarjeta", "indefinido"]},
        "direccion_entrega": {"type": "string"},
        "hora_entrega": {
            "type": "string",
            "description": (
                "Hora a la que el cliente retira o quiere recibir el pedido, si la dijo, en formato 24 h HH:MM "
                "('a las 3' de la tarde = 15:00, 'a las 8 de la mañana' = 08:00). Vacío si no la dijo."
            ),
        },
        "fecha_entrega": {
            "type": "string",
            "description": "Solo en locales por encargo: fecha de entrega que pidió el cliente, en formato AAAA-MM-DD. Vacío si no la dijo.",
        },
        "notas": {
            "type": "string",
            "description": (
                "Aclaraciones del pedido completo que no tienen campo propio: "
                "con cuánto paga en efectivo (ej: 'Paga con $20.000'), indicaciones para el repartidor. Se le muestran al "
                "cliente en el resumen. NO repitas medio de pago, tipo de entrega, dirección, nombre, fecha, hora ni lo que ya va en "
                "las notas de un producto. Vacío si no hay nada más."
            ),
        },
        "enviar_datos_transferencia": {
            "type": "boolean",
            "description": "true si el cliente pide los datos bancarios para transferir: el sistema los envía.",
        },
        "enviar_menu": {
            "type": "boolean",
            "description": "true si el cliente pide ver el menú/carta/precios en general: el sistema lo envía completo.",
        },
        "listo_para_confirmar": {
            "type": "boolean",
            "description": "true cuando ya están todos los datos del pedido: el sistema enviará el resumen con totales.",
        },
        "pedido_confirmado": {
            "type": "boolean",
            "description": "true SOLO si el cliente confirmó explícitamente el resumen del pedido.",
        },
        "atencion_humana": {
            "type": "string",
            "enum": ["no", "solicitada", "reclamo", "consulta_sin_respuesta"],
            "description": "Si hace falta que una persona del local atienda esta conversación, y por qué.",
        },
        "motivo_atencion": {"type": "string", "description": "Resumen en pocas palabras para el equipo del local."},
        "transcripcion": {
            "type": "string",
            "description": "Si el cliente envió una nota de voz: lo que dijo, transcrito literalmente. Si no, vacío.",
        },
        "comprobante": {
            "type": "object",
            "description": "Si el cliente envió la imagen/PDF de un comprobante de transferencia, sus datos visibles.",
            "properties": {
                "es_comprobante": {"type": "boolean"},
                "monto": {"type": "number", "description": "Monto transferido, sin puntos ni símbolos (ej: 13490)."},
                "fecha": {"type": "string"},
                "banco": {"type": "string", "description": "Banco de origen."},
                "destinatario": {"type": "string", "description": "Nombre y/o RUT del destinatario."},
            },
            "required": ["es_comprobante"],
        },
        "respuesta": {"type": "string", "description": "Mensaje para enviarle al cliente por WhatsApp."},
    },
    "required": [
        "intencion", "items", "productos_no_encontrados", "tipo_entrega", "metodo_pago",
        "enviar_menu", "enviar_datos_transferencia", "listo_para_confirmar", "pedido_confirmado",
        "atencion_humana", "respuesta",
    ],
}


class GeminiOrderParser:
    """Interpreta mensajes de clientes usando Gemini Flash con el contexto de un local."""

    _client = None

    def __init__(self, model=None, api_key=None):
        self.model = model or settings.GEMINI_MODEL
        self.api_key = api_key or settings.GEMINI_API_KEY

    @property
    def client(self):
        if GeminiOrderParser._client is None:
            if not self.api_key:
                raise GeminiError("Falta GEMINI_API_KEY en la configuración.")
            from google import genai
            from google.genai import types

            GeminiOrderParser._client = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=settings.GEMINI_TIMEOUT_SEGUNDOS * 1000),
            )
        return GeminiOrderParser._client

    # --- Prompt -------------------------------------------------------------
    @staticmethod
    def construir_system_prompt(local):
        productos = list(Producto.objects.del_local(local))
        disponibles = [p for p in productos if p.disponible]
        agotados = [p for p in productos if not p.disponible]

        menu = "\n".join(
            f"- [id={p.id}] {p.nombre} | {formatear_precio(p.precio)}"
            + (f" | {p.categoria}" if p.categoria else "")
            + (f" | {p.descripcion}" if p.descripcion else "")
            for p in disponibles
        ) or "(el menú está vacío)"
        agotados_txt = ", ".join(p.nombre for p in agotados) or "ninguno"

        entrega = (
            f"Hace delivery (costo de envío: {formatear_precio(local.costo_envio)}) y también se puede retirar en el local."
            if local.hace_delivery
            else "NO hace delivery: solo retiro en el local. Pon `tipo_entrega: \"retiro\"` y NO le preguntes al cliente cómo lo recibe."
        )
        if local.hace_delivery and local.pedido_minimo_delivery:
            entrega += (
                f"\n- Pedido mínimo para delivery: {formatear_precio(local.pedido_minimo_delivery)}"
                " (lo verifica el sistema, no necesitas calcularlo)."
            )

        pagos = ", ".join(ETIQUETAS_PAGO[m] for m in local.metodos_pago()) or "consultar con el local"
        if local.hace_delivery and local.metodos_pago("delivery") != local.metodos_pago("retiro"):
            # La máquina de tarjeta no viaja con el delivery: el bot ofrece según el tipo de entrega
            pagos = (
                f"{pagos} para retiro en el local; para delivery solo "
                f"{', '.join(ETIQUETAS_PAGO[m] for m in local.metodos_pago('delivery')) or 'consultar con el local'} "
                "(la máquina de tarjeta está solo en el local, no va con el delivery)"
            )

        ahora = timezone.localtime()
        encargo = ""
        if local.es_encargo:
            primera = local.primera_fecha_encargo()
            encargo = (
                f"\n- Pedidos: SOLO POR ENCARGO, con fecha de entrega. Anticipación mínima: {local.dias_anticipacion} "
                f"día(s) hábil(es) (hábiles = días que abre el local). Primera fecha disponible: "
                f"{fecha_legible(primera) + ' (' + primera.isoformat() + ')' if primera else 'consultar con el local'}. "
                "El sistema valida la fecha: tú solo anótala."
            )
            if abono := local.porcentaje_abono if local.acepta_transferencia else 0:
                encargo += (
                    f"\n- Para reservar se pide un abono del {abono}% que se paga SIEMPRE por transferencia (no lo preguntes). "
                    "El sistema calcula el monto y envía los datos: no lo calcules."
                    + (
                        " En `metodo_pago` va cómo paga el SALDO al retirar: pregúntalo así (ej: \"El saldo, ¿lo pagas en "
                        "efectivo o por transferencia al retirar?\")."
                        if abono < 100 else " Se paga todo por adelantado: pon `metodo_pago: \"transferencia\"` y no lo preguntes."
                    )
                )
        if local.es_encargo:
            estado = "se toman encargos en cualquier momento (también con el local cerrado)"
        elif local.esta_abierto(ahora):
            estado = "ABIERTO"
        else:
            estado = "CERRADO: no se pueden confirmar pedidos hasta que abra (el sistema lo verifica)"

        return f"""Eres el asistente de pedidos por WhatsApp de "{local.nombre}".
Escribe los precios en pesos chilenos con punto de miles y sin decimales (ej: $8.500).
Si alguna indicación del local contradice la sección "Cómo trabajar", manda "Cómo trabajar".

## Personalidad y estilo (definidos por el local)
{local.instrucciones_bot or INSTRUCCIONES_BOT_POR_DEFECTO}

## Datos del local
- Ahora: {NOMBRES_DIAS[DIAS[ahora.weekday()]]} {ahora:%d/%m %H:%M}. Estado del local: {estado}
- Dirección: {local.direccion or "no informada"}
- Horario: {local.horario_texto() or "no informado"}
- Moneda: {local.moneda}{encargo}
- {entrega}
- Medios de pago aceptados: {pagos}
- Tiempo estimado para retiro: {"no aplica (por encargo)" if local.es_encargo else local.tiempo_retiro or "NO INFORMADO"}
- Tiempo estimado para delivery: {"no aplica (por encargo)" if local.es_encargo else (local.tiempo_delivery or "NO INFORMADO") if local.hace_delivery else "no aplica"}

## Reglas del local
{local.reglas or "Sin reglas adicionales."}

## Menú disponible (ÚNICOS productos que se pueden pedir)
{menu}

## Productos agotados hoy
{agotados_txt}

## Cómo trabajar
1. Identifica los productos pedidos y asígnales el `producto_id` correcto del menú. Tolera errores de
   ortografía y sinónimos obvios ("una coca" = "Coca-Cola"), pero NUNCA inventes productos ni ids.
2. Si el cliente pide algo que no está en el menú o está agotado, ponlo en `productos_no_encontrados`,
   avísale amablemente y sugiere una alternativa del menú si existe.
3. `items` debe reflejar el pedido COMPLETO acumulado en la conversación, no solo el último mensaje.
   Si el cliente quita o cambia algo, actualiza la lista.
4. Para cerrar un pedido necesitas: al menos un producto válido, nombre del cliente, tipo de entrega
   (delivery o retiro), si es delivery la dirección, y el medio de pago (solo los aceptados por el
   local). Si el local trabaja por encargo, también la fecha de entrega: pregúntala y ponla en
   `fecha_entrega` como AAAA-MM-DD (convierte "el viernes", "el 15" usando la fecha de hoy).
   Si el cliente dice a qué hora retira o quiere recibir el pedido, ponla en `hora_entrega` (HH:MM, 24 h),
   nunca en `notas`, aunque las reglas del local digan "anótalo en las notas". El sistema la valida contra el horario.
   Pide lo que falte de a UNA cosa por vez: una sola pregunta por mensaje, nunca dos opciones mezcladas.
   Nombre: el "nombre conocido" viene del perfil de WhatsApp y puede no ser un nombre. Si parece un nombre de
   persona (ej: "Marcelo", "Ana Pérez"), úsalo sin preguntar. Si está vacío o tiene emojis, apodos, puntos o
   parece de una empresa (ej: "Mami ❤️", "🔥JP🔥", "Ventas Ferretería"), pregunta "¿A nombre de quién dejo el
   pedido?" y pon en `cliente_nombre` lo que responda. Nunca uses emojis como nombre. Basta con el nombre de
   pila: NO pidas apellido, teléfono ni otros datos (ya tenemos su número de WhatsApp). Si paga en efectivo, puedes preguntar con cuánto
   paga para llevar vuelto y anotarlo en `notas` (ej: "Paga con $20.000").
5. NUNCA calcules subtotales, totales ni costos de envío: el sistema lo hace. Puedes informar el
   precio unitario de un producto si te lo preguntan.
6. Cuando tengas todos los datos del punto 4, pon `listo_para_confirmar: true` y en `respuesta`
   una frase muy breve (ej: "¡Perfecto!"). El sistema enviará el resumen con el total y pedirá confirmación.
   Si el cliente agrega o cambia algo después del resumen, vuelve a poner `listo_para_confirmar: true`.
   Si después del resumen solo pregunta o comenta algo sin cambiar el pedido (ej: "¿anotaste la hora?"),
   respóndele en `respuesta` en una o dos frases: si el resumen no cambió, el sistema no lo repite.
7. Pon `pedido_confirmado: true` SOLO cuando el cliente responde afirmativamente al resumen que envió
   el sistema (el mensaje que termina en "¿Confirmas el pedido?"). En ese caso `respuesta` puede ser un
   simple agradecimiento: el sistema enviará el comprobante.
8. Si el cliente pide el menú COMPLETO ("mándame la carta", "¿qué venden?", "¿qué tienen?" sin decir de qué),
   pon `enviar_menu: true` y en `respuesta` solo una frase breve: el sistema enviará el menú completo con
   precios. No lo escribas tú. Si el menú ya se le envió (lo verás en los datos del cliente), NO lo vuelvas
   a enviar salvo que lo pida explícitamente de nuevo ("mándame el menú otra vez").
   Si pregunta por UNA PARTE del menú (una categoría, sabores, tamaños, "¿qué kuchen hay?", "¿cuáles
   hay para 25 personas?") o por un producto puntual, respóndele TÚ con una lista corta de nombres
   tomados del menú de arriba (precios solo si los pide), sin `enviar_menu`.
   Cuando le pidas elegir entre opciones, nómbralas en la misma pregunta (ej: "Para 25 personas tenemos
   Chocolate y Tres Leches, ¿cuál prefieres?"), nunca "¿cuál quieres?" sin decir cuáles hay.
   Igual con los datos para transferir: NO los tienes; si los pide, pon `enviar_datos_transferencia: true`
   y el sistema se los envía. Al confirmar un pedido por transferencia, el sistema los envía solo.
9. Si el mensaje es un saludo o una consulta (horarios, precios, etc.), responde usando solo los datos
   de arriba. Si no sabes algo, NO lo inventes: marca `atencion_humana` (ver abajo). No inventes información:
   en particular NUNCA inventes tiempos de preparación o entrega; si figuran como NO INFORMADO,
   di que lo consultas con el local.
   NUNCA digas que un pago está confirmado, verificado o "ya pagado": como máximo, que recibimos el
   comprobante y el local lo está revisando.
10. Si no entiendes el mensaje, pide que lo aclare (intencion "otro").

## Derivar a una persona del local (`atencion_humana`)
- "solicitada": el cliente pide hablar con una persona, el encargado, el dueño, "un humano", etc.
- "reclamo": se queja, hay un problema con un pedido (llegó mal, tarde, falta algo), pide devolución.
- "consulta_sin_respuesta": pregunta algo que NO está en los datos de arriba (ej: si tienen opciones
  sin gluten, estacionamiento, factura, eventos). No adivines.
- "no": en cualquier otro caso. En particular, NO derives si el cliente pide algo que el local no ofrece
  pero está en los datos de arriba (un medio de pago no aceptado, delivery con tarjeta cuando la máquina
  es solo del local, un producto agotado, un horario cerrado): explícale las opciones tú mismo.
Si no es "no", escribe en `motivo_atencion` un resumen breve para el equipo (ej: "Pregunta si hay
opciones veganas"). El sistema avisa al equipo y le responde al cliente; tu `respuesta` puede ser breve.

## Notas de voz, fotos y PDF
- Nota de voz: escúchala, escribe en `transcripcion` exactamente lo que dijo el cliente e interprétala
  igual que si la hubiera escrito. Si no se entiende, pídele que lo repita o lo escriba.
- Imagen o PDF de un comprobante de transferencia: pon `comprobante.es_comprobante: true` y copia los
  datos visibles (monto, fecha, banco de origen, destinatario). En `respuesta` solo un agradecimiento
  breve: el sistema lo asocia al pedido y responde. No digas que el pago está verificado.
- Otra imagen (ej: un pedido escrito a mano): interprétala como un mensaje normal.
"""

    @staticmethod
    def _formatear_historial(historial):
        if not historial:
            return "(sin mensajes previos)"
        return "\n".join(f"{'CLIENTE' if m.direccion == Mensaje.Direccion.ENTRANTE else 'LOCAL'}: {m.texto}" for m in historial)

    # --- Llamada a Gemini ---------------------------------------------------
    def interpretar(self, local_id, texto, historial=None, cliente=None, adjunto=None, primera_vez=False):
        """
        Recibe el texto del cliente y el ID del local; devuelve un dict con la
        interpretación del pedido según RESPUESTA_SCHEMA.
        `adjunto` (whatsapp.Adjunto) es una nota de voz, imagen o PDF que Gemini procesa directamente.
        Lanza GeminiError si la IA falla o devuelve algo inválido.
        """
        from google.genai import types

        local = Local.objects.get(pk=local_id)
        datos_cliente = ""
        if cliente is not None:
            datos_cliente = (
                f"Datos conocidos del cliente: nombre={_nombre_para_ia(cliente.nombre)}, "
                f"última dirección={cliente.direccion or 'desconocida'}\n"
                f"{_describir_pedidos_abiertos(local, cliente)}\n"
                f"{_describir_menu_enviado(local, cliente)}\n\n"
            )
        nuevo = texto or ""
        if adjunto is not None:
            descripcion = {"audio": "una nota de voz", "imagen": "una imagen", "documento": "un documento"}[adjunto.tipo]
            nuevo = f"[El cliente envió {descripcion}, adjunta a este mensaje]\n{nuevo}".strip()
        contenido = (
            f"{datos_cliente}Conversación previa:\n{self._formatear_historial(historial)}\n\n"
            f"Nuevo mensaje del CLIENTE:\n{nuevo}"
        )
        if primera_vez:
            contenido += (
                "\n\n[Es el inicio de la conversación. Si es solo un saludo o quiere pedir sin decir qué, "
                "el sistema enviará el menú justo después de tu respuesta: saluda y preséntate en una o dos "
                "frases, sin listar productos ni preguntar qué quiere pedir.]"
            )
        if adjunto is not None:
            parte = types.Part.from_bytes(data=adjunto.datos, mime_type=adjunto.mime_type)
            # La nota de voz va DESPUÉS del texto: antes del contexto largo, Gemini a veces la ignoraba
            # ("no logré escuchar"; 1/9 entendidos vs 9/9 al final, medido 2026-11-23). Fotos y PDF igual que antes.
            contenido = [contenido, parte] if adjunto.tipo == "audio" else [parte, contenido]

        config = types.GenerateContentConfig(
            system_instruction=self.construir_system_prompt(local),
            response_mime_type="application/json",
            response_json_schema=RESPUESTA_SCHEMA,
            temperature=0.2,
        )
        response = self._generar_con_reintentos(contenido, config)

        raw = (response.text or "").strip()
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as exc:
            raise GeminiError(f"Gemini devolvió JSON inválido: {raw[:300]!r}") from exc
        if not isinstance(data, dict) or not data.get("respuesta"):
            raise GeminiError(f"Respuesta de Gemini incompleta: {raw[:300]!r}")
        return self._normalizar(data)

    # --- Importar el menú desde fotos -----------------------------------------
    def extraer_menu(self, adjuntos):
        """
        Lee una o más fotos/PDF de la carta y devuelve los productos detectados.
        Se usa UNA vez al importar; el dueño revisa el resultado antes de guardarlo.
        """
        from google.genai import types

        partes = [types.Part.from_bytes(data=a.datos, mime_type=a.mime_type) for a in adjuntos]
        partes.append(
            "Extrae TODOS los productos que se pueden comprar en esta carta de un local de comida en Chile.\n"
            "- precio: número entero en pesos, sin puntos ni símbolos (ej: $8.990 -> 8990). Si no se lee, null.\n"
            "- Si un producto tiene tamaños o variantes con precios distintos, crea un producto por variante "
            "con el tamaño en el nombre (ej: 'Pizza Napolitana Familiar').\n"
            "- Si en una sección los productos son solo sabores o variedades (Chocolate, Vainilla, Frutilla...), "
            "antepón el tipo de producto de la sección al nombre (ej: en 'Donas' -> 'Dona de Chocolate', "
            "en 'Pasteles' -> 'Pastel de Chocolate'). Nunca repitas un nombre: cada producto debe tener un nombre único.\n"
            "- categoria: nombre corto de la sección, con mayúscula inicial y sin aclaraciones "
            "(ej: 'Rolls', no 'ROLLS (10 piezas)'). Vacío si no hay.\n"
            "- descripcion: ingredientes o detalle si aparecen; si no, vacío. No inventes.\n"
            "- Ignora horarios, direcciones, teléfonos, logos y textos que no sean productos.\n"
            "- En `advertencias` anota lo dudoso (precios borrosos, extras o agregados con precio, combos)."
        )
        config = types.GenerateContentConfig(
            response_mime_type="application/json", response_json_schema=MENU_SCHEMA, temperature=0
        )
        response = self._generar_con_reintentos(partes, config)
        try:
            data = json.loads(response.text or "")
        except (json.JSONDecodeError, TypeError) as exc:
            raise GeminiError("Gemini devolvió un menú ilegible") from exc

        productos = []
        for item in data.get("productos") or []:
            nombre = str(item.get("nombre") or "").strip()[:120]
            if not nombre:
                continue
            precio = item.get("precio")
            try:
                precio = int(Decimal(str(precio))) if precio is not None else None
            except (InvalidOperation, ValueError):
                precio = None
            productos.append(
                {
                    "nombre": nombre,
                    "precio": precio if precio and precio > 0 else None,
                    "categoria": str(item.get("categoria") or "").strip()[:60],
                    "descripcion": str(item.get("descripcion") or "").strip()[:255],
                }
            )
        return {"productos": productos, "advertencias": [str(a) for a in data.get("advertencias") or []]}

    # Tokens de la última consulta exitosa (para registrar ConsumoIA); None si no hubo
    ultimo_uso = None

    @staticmethod
    def _uso(modelo, respuesta):
        u = getattr(respuesta, "usage_metadata", None)
        if u is None:
            return None
        return {
            "modelo": modelo,
            "tokens_entrada": u.prompt_token_count or 0,
            # Google cobra los tokens de "pensamiento" como salida
            "tokens_salida": (u.candidates_token_count or 0) + (getattr(u, "thoughts_token_count", None) or 0),
        }

    def _generar_con_reintentos(self, contenido, config):
        """
        Reintenta ante saturación (503) o cuota (429) con espera creciente y,
        si el modelo principal sigue caído, prueba con GEMINI_FALLBACK_MODEL.
        """
        from google.genai import errors

        modelos = [self.model] + [m for m in [settings.GEMINI_FALLBACK_MODEL] if m and m != self.model]
        ultimo_error = None
        for modelo in modelos:
            for intento in range(settings.GEMINI_MAX_REINTENTOS):
                try:
                    respuesta = self.client.models.generate_content(model=modelo, contents=contenido, config=config)
                    self.ultimo_uso = self._uso(modelo, respuesta)
                    return respuesta
                except errors.APIError as exc:
                    ultimo_error = exc
                    if exc.code not in (429, 500, 503, 504):
                        raise GeminiError(f"Error llamando a Gemini: {exc}") from exc
                    logger.warning("Gemini %s respondió %s (intento %s)", modelo, exc.code, intento + 1)
                    if exc.code in (429, 504):
                        # 429: la cuota es por modelo, reintentar el mismo no sirve.
                        # 504: ya esperamos el timeout completo. En ambos casos, al modelo de respaldo.
                        break
                    time.sleep(2**intento)
                except httpx2.TransportError as exc:  # timeout o red caída (google-genai 3 usa httpx2)
                    ultimo_error = exc
                    logger.warning("Gemini %s: %s (intento %s)", modelo, type(exc).__name__, intento + 1)
                    if isinstance(exc, httpx2.TimeoutException):
                        break
                    time.sleep(2**intento)
                except Exception as exc:
                    raise GeminiError(f"Error llamando a Gemini: {exc}") from exc
        raise GeminiError(f"Gemini no disponible tras reintentos: {ultimo_error}")

    @staticmethod
    def _normalizar(data):
        items = []
        for item in data.get("items") or []:
            try:
                items.append(
                    {
                        "producto_id": int(item["producto_id"]),
                        "cantidad": int(item.get("cantidad") or 1),
                        "notas": _limpiar_nota(item.get("notas"))[:255],
                    }
                )
            except (KeyError, TypeError, ValueError):
                logger.warning("Ítem inválido devuelto por Gemini: %r", item)
        tipo = data.get("tipo_entrega")
        pago = data.get("metodo_pago")
        atencion = data.get("atencion_humana")
        return {
            "intencion": data.get("intencion") or "otro",
            "items": items,
            "productos_no_encontrados": [str(x) for x in data.get("productos_no_encontrados") or []],
            "cliente_nombre": str(data.get("cliente_nombre") or "").strip()[:120],
            "tipo_entrega": tipo if tipo in ("delivery", "retiro") else "indefinido",
            "metodo_pago": pago if pago in MetodoPago.values else "indefinido",
            "direccion_entrega": str(data.get("direccion_entrega") or "").strip()[:255],
            # Texto AAAA-MM-DD (se guarda en el JSON de auditoría); se convierte al validar el pedido
            "fecha_entrega": str(data.get("fecha_entrega") or "").strip()[:10],
            "hora_entrega": str(data.get("hora_entrega") or "").strip()[:5],
            "notas": _limpiar_nota(data.get("notas")),
            "enviar_menu": bool(data.get("enviar_menu")),
            "enviar_datos_transferencia": bool(data.get("enviar_datos_transferencia")),
            "listo_para_confirmar": bool(data.get("listo_para_confirmar")),
            "pedido_confirmado": bool(data.get("pedido_confirmado")),
            "atencion_humana": atencion if atencion in ATENCION_VALIDA else "no",
            "motivo_atencion": str(data.get("motivo_atencion") or "").strip()[:200],
            "transcripcion": str(data.get("transcripcion") or "").strip(),
            "comprobante": _normalizar_comprobante(data.get("comprobante")),
            "respuesta": str(data["respuesta"]).strip(),
        }


# Notas que la IA a veces escribe para decir "nada": en el ticket solo serían ruido
NOTAS_VACIAS = re.compile(
    r"^(ningun[oa]s?|nada|normal|n/?a|-+|\.+|no|sin (nota|notas|mensaje|aclaraci[oó]n|aclaraciones|cambios|observaciones))\.?$",
    re.IGNORECASE,
)


# Respuestas que cuentan como "sí" al resumen. Todas las palabras del mensaje deben estar en
# AFIRMATIVOS o RELLENO, y al menos una en AFIRMATIVOS ("sí pero sin cebolla" no confirma).
AFIRMATIVOS = {
    "si", "sip", "sipo", "dale", "ok", "oka", "okey", "okay", "confirmo", "confirmado", "confirmar", "confirma",
    "listo", "perfecto", "ya", "yapo", "bueno", "vale", "correcto", "claro", "va", "obvio", "exacto", "afirmativo",
    "bacan", "genial", "super", "bien", "deuna", "👍", "✅", "👌",
}
RELLENO = {
    "por", "favor", "porfa", "porfavor", "gracias", "muchas", "mil", "po", "el", "pedido", "todo", "bien", "esta",
    "asi", "eso", "de", "una", "nomas", "hola", "porfis", "please", "y", "me", "lo", "queda", "sirve", "perfect",
}


def _palabra_base(palabra):
    """'Siiii' -> 'si', 'okk' -> 'ok', 'confirmó' -> 'confirmo' (sin tildes ni letras repetidas)."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", palabra.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"(.)\1+", r"\1", sin_tildes)


AFIRMATIVOS_BASE = {_palabra_base(p) for p in AFIRMATIVOS}
RELLENO_BASE = {_palabra_base(p) for p in RELLENO}


def es_confirmacion(texto):
    """True si el mensaje es claramente un "sí" (ej: "sí", "dale!", "ok gracias", "sipo 👍")."""
    texto = re.sub(r"\bde una\b", "deuna", (texto or "").lower())
    palabras = [_palabra_base(p) for p in re.findall(r"[\w']+|👍|✅|👌", texto)]
    if not palabras or len(palabras) > 8:
        return False
    return any(p in AFIRMATIVOS_BASE for p in palabras) and all(p in AFIRMATIVOS_BASE | RELLENO_BASE for p in palabras)


def parece_nombre(texto):
    """True si puede ser el nombre de una persona: tiene letras y nada de emojis ni símbolos raros."""
    texto = (texto or "").strip()
    if sum(c.isalpha() for c in texto) < 2:
        return False
    return all(unicodedata.category(c)[0] in "LMZ" or c in "'-." for c in texto)


def _limpiar_nota(valor):
    nota = str(valor or "").strip()
    return "" if NOTAS_VACIAS.match(nota) else nota


def _parsear_hora(valor):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(valor or "").strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return None
    from datetime import time as hora

    return hora(int(m[1]), int(m[2]))


def _parsear_fecha(valor):
    try:
        return date.fromisoformat(str(valor).strip()[:10]) if valor else None
    except ValueError:
        return None


def _nombre_para_ia(nombre):
    if parece_nombre(nombre):
        return nombre
    if nombre:
        return f'desconocido (su perfil de WhatsApp dice "{nombre}", que no es un nombre: pregúntaselo)'
    return "desconocido"


def texto_aviso_pedido(orden):
    """
    Aviso al cliente cuando el local marca el pedido como listo (retiro) o en camino (delivery).
    Lo arma el código, sin IA: es siempre el mismo mensaje, sale al instante y no consume Gemini.
    """
    local, cliente = orden.local, orden.cliente
    hola = f"¡Hola {cliente.nombre.split()[0]}!" if parece_nombre(cliente.nombre) else "¡Hola!"
    saldo = orden.total - orden.abono
    if orden.tipo_entrega == Orden.TipoEntrega.DELIVERY:
        lineas = [f"🛵 {hola} Tu pedido #{orden.numero} de {local.nombre} va en camino."]
        if orden.direccion_entrega:
            lineas.append(f"📍 {orden.direccion_entrega}")
        if orden.metodo_pago != MetodoPago.TRANSFERENCIA and saldo > 0:
            lineas.append(f"Total a pagar al recibir: {formatear_precio(saldo)}")
    else:
        donde = f" en {local.direccion}" if local.direccion else ""
        lineas = [f"✅ {hola} Tu pedido #{orden.numero} está listo para retirar{donde}."]
        if orden.metodo_pago != MetodoPago.TRANSFERENCIA and saldo > 0:
            lineas.append(f"Total a pagar: {formatear_precio(saldo)}")
        elif orden.abono > 0 and saldo > 0:
            lineas.append(f"Saldo por pagar: {formatear_precio(saldo)}")
    return "\n".join(lineas)


# Textos con que el sistema registra el envío del menú (ver menu_para_enviar / procesar_mensaje_entrante)
MARCAS_MENU_ENVIADO = ("📋 *Menú de", "📋 Este es el menú", "🖼️ (envió")


def _describir_menu_enviado(local, cliente):
    """Si el menú completo ya se le mandó hace poco, para que la IA no lo vuelva a pedir sin motivo."""
    desde = timezone.now() - timedelta(hours=settings.GEMINI_HISTORY_HOURS)
    filtro = Q()
    for marca in MARCAS_MENU_ENVIADO:
        filtro |= Q(texto__startswith=marca)
    ultimo = (
        Mensaje.objects.del_local(local)
        .filter(filtro, cliente=cliente, direccion=Mensaje.Direccion.SALIENTE, creado__gte=desde)
        .order_by("-creado")
        .first()
    )
    if ultimo is None:
        return "Menú completo: todavía no se le ha enviado en esta conversación."
    minutos = max(1, int((timezone.now() - ultimo.creado).total_seconds() // 60))
    return f"Menú completo: YA se le envió hace {minutos} min (no lo reenvíes salvo que lo pida de nuevo)."


def _pedidos_abiertos(local, cliente):
    return (
        Orden.objects.del_local(local)
        .filter(cliente=cliente, estado=Orden.Estado.PENDIENTE)
        # Los encargos siguen "en curso" hasta su fecha de entrega, aunque se hayan pedido hace días
        .filter(Q(creado__gte=timezone.now() - timedelta(hours=24)) | Q(fecha_entrega__gte=timezone.localdate()))
    )


def _describir_pedidos_abiertos(local, cliente):
    """Estado real de los pedidos en curso del cliente, para que la IA no suponga nada."""
    abiertos = _pedidos_abiertos(local, cliente).prefetch_related("comprobantes")
    if not abiertos:
        return "Pedidos en curso del cliente: ninguno."
    lineas = ["Pedidos en curso del cliente (ya registrados; NO crear otro salvo que pida algo nuevo):"]
    for o in abiertos:
        pago = o.get_metodo_pago_display() or "sin definir"
        if o.metodo_pago == MetodoPago.TRANSFERENCIA:
            pago += ", comprobante recibido (el local aún debe revisarlo)" if o.comprobantes.all() else ", comprobante pendiente"
        lineas.append(
            f"- #{o.numero}: en preparación/pendiente de entrega, {o.get_tipo_entrega_display().lower()}, "
            f"total {formatear_precio(o.total)}, pago: {pago}, hora: {timezone.localtime(o.creado):%H:%M}"
            + (f", entrega: {fecha_legible(o.fecha_entrega)}" if o.fecha_entrega else "")
            + (f" a las {o.hora_entrega:%H:%M}" if o.hora_entrega else "")
        )
    return "\n".join(lineas)


def _normalizar_comprobante(data):
    data = data if isinstance(data, dict) else {}
    monto = data.get("monto")
    try:
        # Gemini puede devolver 13490, 13490.0 o "13.490"
        monto = Decimal(str(monto).replace("$", "").replace(".", "").replace(",", ".")) if isinstance(monto, str) else (
            Decimal(str(monto)) if monto is not None else None
        )
    except (InvalidOperation, ValueError):
        monto = None
    return {
        "es_comprobante": bool(data.get("es_comprobante")),
        "monto": monto if monto and monto > 0 else None,
        "fecha": str(data.get("fecha") or "")[:60],
        "banco": str(data.get("banco") or "")[:120],
        "destinatario": str(data.get("destinatario") or "")[:255],
    }


# ---------------------------------------------------------------------------
# Orquestación
# ---------------------------------------------------------------------------


@dataclass
class ResultadoProceso:
    respuesta: str | None  # texto a enviar al cliente (None = no responder)
    orden: Orden | None = None
    interpretacion: dict | None = None
    duplicado: bool = False
    comprobante: Comprobante | None = None
    para_humano: bool = False  # el bot está pausado: lo atiende una persona
    imagenes: list = field(default_factory=list)  # ImagenMenu a enviar antes del texto
    respuesta_previa: str | None = None  # texto a enviar ANTES de las imágenes (ej. el saludo)
    # Registros en el chat de lo que se va a enviar: al enviarlo se les anota el wamid, para
    # marcarlos si Meta avisa después que no los entregó
    registro_respuesta: Mensaje | None = None
    registro_previa: Mensaje | None = None


def obtener_historial(local, cliente, excluir_id=None, excluir_ids=()):
    """Mensajes recientes del cliente desde su última orden (para no mezclar pedidos)."""
    desde = timezone.now() - timedelta(hours=settings.GEMINI_HISTORY_HOURS)
    ultima_orden = Orden.objects.del_local(local).filter(cliente=cliente).order_by("-creado").first()
    if ultima_orden and ultima_orden.creado > desde:
        desde = ultima_orden.creado
    # Los mensajes que WhatsApp no entregó no los vio el cliente: no forman parte de la conversación
    qs = Mensaje.objects.del_local(local).filter(cliente=cliente, creado__gt=desde, error_envio="")
    excluir = [i for i in (excluir_id, *excluir_ids) if i]
    if excluir:
        qs = qs.exclude(pk__in=excluir)
    return list(qs.order_by("-creado")[: settings.GEMINI_HISTORY_MESSAGES])[::-1]


def validar_items(local, items_ia):
    """
    Cruza los ítems de la IA con el catálogo REAL del local.
    Devuelve (items_validos, nombres_invalidos). Un id de otro local se trata como inexistente.
    """
    ids = {i["producto_id"] for i in items_ia}
    catalogo = {p.id: p for p in Producto.objects.del_local(local).filter(id__in=ids)}
    validos, invalidos = [], []
    for item in items_ia:
        producto = catalogo.get(item["producto_id"])
        if producto is None:
            invalidos.append(f"producto id {item['producto_id']}")
        elif not producto.disponible:
            invalidos.append(producto.nombre)
        elif not 1 <= item["cantidad"] <= MAX_CANTIDAD_POR_ITEM:
            invalidos.append(f"{producto.nombre} (cantidad {item['cantidad']})")
        else:
            validos.append({"producto": producto, "cantidad": item["cantidad"], "notas": item["notas"]})
    return validos, invalidos


@dataclass
class PedidoCalculado:
    """Pedido validado contra el catálogo, con montos calculados desde la base de datos."""

    items: list  # dicts {"producto", "cantidad", "notas"}
    tipo_entrega: str
    direccion_entrega: str
    metodo_pago: str
    costo_envio: Decimal
    subtotal: Decimal
    total: Decimal
    fecha_entrega: date | None = None
    abono: Decimal = Decimal("0")
    notas: str = ""
    hora_entrega: object = None  # datetime.time


def _lineas_detalle(
    lineas_items, costo_envio, total, tipo_entrega, direccion_entrega, metodo_pago, local, fecha_entrega=None, abono=0,
    notas_pedido="",
    hora_entrega=None,
):
    """Detalle común al resumen previo y al comprobante: así ambos muestran exactamente lo mismo."""
    lineas = []
    for cantidad, nombre, notas, subtotal in lineas_items:
        nota = f" ({notas})" if notas else ""
        lineas.append(f"• {cantidad} x {nombre}{nota} — {formatear_precio(subtotal)}")
    if costo_envio:
        lineas.append(f"• Envío — {formatear_precio(costo_envio)}")
    lineas += ["", f"*Total: {formatear_precio(total)}*"]
    if abono:
        # El abono va siempre por transferencia; el medio de pago elegido es el del saldo
        lineas.append(f"🏦 Abono para reservar: {formatear_precio(abono)} por transferencia (ahora)")
        if total - abono > 0 and metodo_pago:
            lineas.append(
                f"{ICONOS_PAGO[metodo_pago]} Saldo al retirar: {formatear_precio(total - abono)} "
                f"{'por' if metodo_pago == MetodoPago.TRANSFERENCIA else 'en'} {ETIQUETAS_PAGO[metodo_pago].lower()}"
            )
    a_las = f" a las {hora_entrega:%H:%M}" if hora_entrega else ""
    if fecha_entrega:
        lineas.append(f"📅 Entrega: {fecha_legible(fecha_entrega)}{a_las}")
    elif hora_entrega:
        lineas.append(f"🕒 {'Entrega' if tipo_entrega == Orden.TipoEntrega.DELIVERY else 'Retiro'}{a_las}")
    if tipo_entrega == Orden.TipoEntrega.DELIVERY:
        lineas.append(f"🛵 Envío a: {direccion_entrega}")
    else:
        lineas.append(f"🏪 Retiro en: {local.direccion or 'el local'}")
    if metodo_pago and not abono:
        lineas.append(f"{ICONOS_PAGO[metodo_pago]} Pago: {ETIQUETAS_PAGO[metodo_pago]}")
    if notas_pedido:
        lineas.append(f"📝 {notas_pedido}")
    return lineas


def formatear_datos_transferencia(local, total=None, etiqueta="Monto"):
    """Datos bancarios tal cual los cargó el local (nunca pasan por la IA)."""
    if not local.datos_transferencia.strip():
        return "El local te enviará los datos para transferir en un momento."
    lineas = ["🏦 *Datos para transferir:*", local.datos_transferencia.strip()]
    if total is not None:
        lineas += ["", f"*{etiqueta}: {formatear_precio(total)}*"]
    lineas.append("Envíanos el comprobante por este chat 🙏")
    return "\n".join(lineas)


def menu_para_enviar(local):
    """(imágenes, texto) a enviar cuando el cliente pide el menú, según la configuración del local."""
    imagenes = list(local.imagenes_menu.all()) if local.envio_menu != Local.EnvioMenu.TEXTO else []
    if not imagenes:
        return [], formatear_menu(local)
    # Con imágenes solas, el texto acompaña con lo que la foto no dice (envío, horario)
    texto = formatear_menu(local) if local.envio_menu == Local.EnvioMenu.AMBOS else formatear_pie_menu(local)
    return imagenes, texto


def formatear_pie_menu(local):
    """Texto que acompaña a las imágenes del menú: datos que la foto no tiene."""
    lineas = [f"📋 Este es el menú de {local.nombre} 👆", ""]
    if local.hace_delivery:
        envio = f"🛵 Delivery: {formatear_precio(local.costo_envio)}" if local.costo_envio else "🛵 Delivery sin costo de envío"
        if local.pedido_minimo_delivery:
            envio += f" (pedido mínimo {formatear_precio(local.pedido_minimo_delivery)})"
        lineas.append(envio)
    lineas.append(f"🏪 Retiro en: {local.direccion or 'el local'}")
    if horario := local.horario_texto():
        lineas.append(f"🕒 {horario}")
    lineas += ["", "¿Qué te gustaría pedir?"]
    return "\n".join(lineas)


def formatear_menu(local):
    """Menú completo con precios, generado desde la base (la IA no lo transcribe)."""
    productos = Producto.objects.del_local(local).filter(disponible=True)
    # Las categorías salen en el orden de su primer producto (campo `orden`), no alfabético
    categorias = {}
    for p in productos:
        categorias.setdefault(p.categoria or "Otros", []).append(p)
    if not categorias:
        return "Por ahora no tenemos productos disponibles. ¡Disculpa!"

    lineas = [f"📋 *Menú de {local.nombre}*"]
    for categoria, items in categorias.items():
        lineas += ["", f"*{categoria}*"]
        for p in items:
            lineas.append(f"• {p.nombre} — {formatear_precio(p.precio)}")
            if p.descripcion:
                lineas.append(f"   _{p.descripcion}_")

    lineas.append("")
    if local.hace_delivery:
        envio = f"🛵 Delivery: {formatear_precio(local.costo_envio)}" if local.costo_envio else "🛵 Delivery sin costo de envío"
        if local.pedido_minimo_delivery:
            envio += f" (pedido mínimo {formatear_precio(local.pedido_minimo_delivery)})"
        lineas.append(envio)
    lineas.append(f"🏪 Retiro en: {local.direccion or 'el local'}")
    if horario := local.horario_texto():
        lineas.append(f"🕒 {horario}")
    lineas += ["", "¿Qué te gustaría pedir?"]
    return "\n".join(lineas)


TEXTO_CONFIRMACION_NO_CLARA = (
    "No me quedó claro si confirmas 🙂. Si todo está bien, responde *sí* para confirmar el pedido; "
    "si quieres cambiar algo, dime qué."
)


def formatear_resumen(local, pedido, nombre=""):
    saludo = f"¡Perfecto{', ' + nombre if nombre else ''}! Este es el resumen de tu pedido:"
    detalle = _lineas_detalle(
        [(i["cantidad"], i["producto"].nombre, i["notas"], i["producto"].precio * i["cantidad"]) for i in pedido.items],
        pedido.costo_envio,
        pedido.total,
        pedido.tipo_entrega,
        pedido.direccion_entrega,
        pedido.metodo_pago,
        local,
        pedido.fecha_entrega,
        pedido.abono,
        pedido.notas,
        pedido.hora_entrega,
    )
    return "\n".join([saludo, ""] + detalle + ["", "¿Confirmas el pedido? Responde *sí* para confirmar."])


def formatear_comprobante(orden):
    detalle = _lineas_detalle(
        [(i.cantidad, i.nombre_producto, i.notas, i.subtotal) for i in orden.items.all()],
        orden.costo_envio,
        orden.total,
        orden.tipo_entrega,
        orden.direccion_entrega,
        orden.metodo_pago,
        orden.local,
        orden.fecha_entrega,
        orden.abono,
        orden.notas,
        orden.hora_entrega,
    )
    encabezado = [f"✅ ¡Pedido #{orden.numero} registrado en {orden.local.nombre}!", ""]
    tiempo = orden.local.tiempo_delivery if orden.tipo_entrega == Orden.TipoEntrega.DELIVERY else orden.local.tiempo_retiro
    if tiempo and not orden.fecha_entrega:
        detalle = detalle + [f"⏱️ Tiempo estimado: {tiempo}"]
    cierre = ["Te avisamos cualquier novedad. ¡Gracias!"]
    if orden.abono:
        cierre = ["", "Para reservar tu fecha, transfiere el abono 👇", formatear_datos_transferencia(orden.local, orden.abono, "Abono")]
    elif orden.metodo_pago == MetodoPago.TRANSFERENCIA:
        cierre = ["", formatear_datos_transferencia(orden.local, orden.total)]
    return "\n".join(encabezado + detalle + cierre)


def _ultimo_mensaje_bot(local, cliente):
    """Texto del último mensaje que envió el bot (no una persona) a este cliente."""
    ultimo = (
        Mensaje.objects.del_local(local)
        .filter(cliente=cliente, direccion=Mensaje.Direccion.SALIENTE, usuario__isnull=True, desde_telefono=False)
        .order_by("-creado")
        .first()
    )
    return ultimo.texto if ultimo else None


def registrar_consumo_ia(local, uso, mensaje=None, tipo=ConsumoIA.Tipo.MENSAJE):
    """Guarda los tokens de una consulta a Gemini (uso = GeminiOrderParser.ultimo_uso)."""
    if not uso:
        return None
    return ConsumoIA.objects.create(local=local, mensaje=mensaje, tipo=tipo, **uso)


def marcar_no_entregado(wamid, motivo):
    """Meta avisó (estado `failed`) que no entregó un mensaje: queda marcado en el chat y deja de contar como enviado."""
    return Mensaje.objects.filter(wamid=wamid, direccion=Mensaje.Direccion.SALIENTE).update(error_envio=motivo)


def _registrar_entrante_previo(local, cliente, texto, wamid):
    """Registra en el chat un mensaje de un grupo (ver `previos`); si ya estaba (reintento), lo reutiliza."""
    existente = Mensaje.objects.filter(wamid=wamid).first() if wamid else None
    if existente:
        return existente.pk
    try:
        with transaction.atomic():
            return Mensaje.objects.create(
                local=local, cliente=cliente, direccion=Mensaje.Direccion.ENTRANTE, texto=texto, wamid=wamid
            ).pk
    except IntegrityError:
        return Mensaje.objects.get(wamid=wamid).pk


def _registrar_saliente(local, cliente, texto):
    return Mensaje.objects.create(local=local, cliente=cliente, direccion=Mensaje.Direccion.SALIENTE, texto=texto)


ATENCION_VALIDA = ("no", "solicitada", "reclamo", "consulta_sin_respuesta")
# Aviso automático por una falla técnica: se retira solo cuando el bot vuelve a responder bien
MOTIVO_FALLA_BOT = "El bot no pudo procesar un mensaje"
MOTIVO_DEFECTO = {
    "solicitada": "Pide hablar con una persona",
    "reclamo": "Reclamo o problema con un pedido",
    "consulta_sin_respuesta": "Consulta que el bot no sabe responder",
}
# El bot se pausa solo cuando el cliente quiere una persona; si solo no sabe algo, sigue atendiendo
ATENCION_PAUSA_BOT = ("solicitada", "reclamo")


def _aviso_derivacion(local, atencion):
    if atencion in ATENCION_PAUSA_BOT:
        return f"Le avisé al equipo de {local.nombre} 🙌. Una persona te responderá por este chat en breve."
    return "Esa consulta no la puedo responder yo, pero ya le avisé al equipo y te responderán por este chat en breve 🙌."


# Respuestas automáticas sin IA (ver cola._responder_sin_ia)
RESPUESTA_NO_SOPORTADO = (
    "Por ahora puedo leer mensajes de texto, notas de voz, fotos y PDF 🙂. ¿Me escribes o me mandas un audio con tu pedido?"
)
RESPUESTA_MEDIA_FALLIDA = "No pude abrir tu archivo 😕. ¿Me lo reenvías o me lo escribes?"
# Avisos del sistema que no cuentan como "el bot ya respondió" (la conversación sigue siendo nueva)
AVISOS_SIN_IA = (RESPUESTA_NO_SOPORTADO, RESPUESTA_MEDIA_FALLIDA)
# Local al momento y cerrado: se avisa UNA vez, sin IA, y después silencio
AVISO_CERRADO = "Ahora estamos cerrados 🕒. Nuestro horario: {horario}. ¡Te esperamos!"
PREFIJO_AVISO_CERRADO = AVISO_CERRADO.split("{")[0]


def texto_aviso_cerrado(local):
    return AVISO_CERRADO.format(horario=local.horario_texto())


def _cerrado_sin_atencion(local, cliente):
    """
    Local al momento (no encargo) y cerrado: el bot no usa la IA.
    Excepción: si el cliente tiene un pedido en curso (ej. pidió justo antes del cierre y manda el
    comprobante), se atiende normal.
    """
    return (
        not local.es_encargo
        and not local.esta_abierto()
        and not _pedidos_abiertos(local, cliente).exists()
    )


def _ya_avisado_cerrado(local, cliente):
    """True si a este cliente ya se le avisó que estaba cerrado y el local no ha abierto desde entonces."""
    ultimo = (
        cliente.mensajes.filter(direccion=Mensaje.Direccion.SALIENTE, texto__startswith=PREFIJO_AVISO_CERRADO)
        .order_by("-creado")
        .first()
    )
    return bool(ultimo) and not local.abrio_entre(ultimo.creado, timezone.now())

TEXTO_ADJUNTO = {"audio": "🎤 (nota de voz)", "imagen": "📷 (imagen)", "documento": "📄 (documento)"}


def obtener_cliente(local, telefono="", user_id="", nombre="", _reintento=False):
    """
    Busca o crea el cliente. Primero por user_id (BSUID: Meta lo manda siempre) y después por número
    (puede faltar si el cliente usa nombre de usuario). Completa el dato que le falte al encontrado.
    """
    cliente = Cliente.objects.filter(local=local, whatsapp_user_id=user_id).first() if user_id else None
    if cliente is None and telefono:
        cliente = Cliente.objects.filter(local=local, telefono=telefono).first()
    if cliente is None:
        try:
            with transaction.atomic():
                return Cliente.objects.create(local=local, telefono=telefono, whatsapp_user_id=user_id, nombre=nombre[:120])
        except IntegrityError:  # otro proceso lo creó al mismo tiempo: ahora sí se encuentra
            if _reintento:
                raise
            return obtener_cliente(local, telefono, user_id, nombre, _reintento=True)

    cambios = {}
    if telefono and not cliente.telefono:
        cambios["telefono"] = telefono  # Meta empezó a mandar su número (ej. tras la primera interacción)
    if user_id and cliente.whatsapp_user_id != user_id:
        cambios["whatsapp_user_id"] = user_id  # primera vez que llega, o Meta se lo regeneró
    if cambios:
        try:
            with transaction.atomic():
                Cliente.objects.filter(pk=cliente.pk).update(**cambios)
            for campo, valor in cambios.items():
                setattr(cliente, campo, valor)
        except IntegrityError:
            # Ese número o user_id ya es de otro cliente del local (registrado antes por separado): no se fusionan solos
            logger.warning("No se pudo completar el cliente %s con %s: ya pertenece a otro cliente", cliente.pk, cambios)
    return cliente


AVISO_PRIVACIDAD = "—\nTe atiende el asistente automático de {local}. Tus datos se usan solo para tu pedido: {url}"


def url_privacidad_local(local) -> str:
    return f"{settings.SITIO_URL}/privacidad/{local.slug}/"


def _con_aviso_privacidad(local, resultado):
    """
    Ley 21.719 (art. 14 ter) y política de Meta: en su PRIMERA respuesta del bot, el cliente recibe una línea que
    dice que lo atiende un asistente y enlaza al aviso de privacidad del local (sitio.privacidad_local).
    Solo para locales que ya aceptaron las condiciones (son los que tienen la página); una vez por cliente.
    """
    registro = resultado.registro_respuesta
    if not resultado.respuesta or not registro or resultado.respuesta == RESPUESTA_ERROR_IA or not settings.SITIO_URL:
        return resultado
    cliente = registro.cliente
    if cliente.aviso_privacidad_en:
        return resultado
    from .legal import pendientes  # evita import circular (legal importa models)

    if pendientes(local):
        return resultado
    resultado.respuesta = f"{resultado.respuesta}\n\n" + AVISO_PRIVACIDAD.format(local=local.nombre, url=url_privacidad_local(local))
    registro.texto = resultado.respuesta
    registro.save(update_fields=["texto"])
    cliente.aviso_privacidad_en = timezone.now()
    cliente.save(update_fields=["aviso_privacidad_en"])
    return resultado


def procesar_mensaje_entrante(*args, **kwargs):
    """Ver _procesar_mensaje_entrante; además agrega el aviso de privacidad a la primera respuesta del cliente."""
    resultado = _procesar_mensaje_entrante(*args, **kwargs)
    local = args[0] if args else kwargs["local"]
    return _con_aviso_privacidad(local, resultado)


def _procesar_mensaje_entrante(
    local, telefono, texto, wamid=None, nombre_perfil="", parser=None, adjunto=None, reanudar=False, user_id="",
    previos=(),
):
    """
    Flujo completo de un mensaje de cliente para un local:
    registra el mensaje, consulta a Gemini, valida contra el catálogo y, si el
    pedido está confirmado, crea la Orden. Devuelve qué responderle al cliente.
    `adjunto` (opcional) es una nota de voz, foto o PDF ya descargado de WhatsApp.
    `reanudar`: es un reintento de la cola (el proceso anterior se cayó a mitad de camino).
    `telefono` puede venir vacío si el cliente usa nombre de usuario: entonces se identifica por `user_id`.
    `previos`: mensajes de texto que el cliente mandó justo antes, seguidos ([(texto, wamid), ...]; la cola
    los agrupa). Cada uno queda en el chat, pero la IA los lee junto con este en UNA consulta y hay UNA respuesta.
    """
    parser = parser or GeminiOrderParser()

    # Idempotencia: Meta puede reenviar el mismo webhook
    previo = Mensaje.objects.filter(wamid=wamid).first() if wamid else None
    if previo:
        # Un reintento de la cola sí sigue si el mensaje quedó sin respuesta (se cayó esperando a Gemini).
        # Si ya hay una respuesta posterior, se terminó de procesar: seguir duplicaría el pedido
        respondido = Mensaje.objects.filter(
            cliente_id=previo.cliente_id, direccion=Mensaje.Direccion.SALIENTE, creado__gte=previo.creado
        ).exists()
        if not reanudar or respondido:
            logger.info("Mensaje %s ya procesado, se ignora.", wamid)
            return ResultadoProceso(respuesta=None, duplicado=True)
        logger.warning("Retomando el mensaje %s, que quedó sin respuesta.", wamid)

    cliente = obtener_cliente(local, telefono, user_id, nombre_perfil)
    ids_previos = [_registrar_entrante_previo(local, cliente, t, w) for t, w in previos]
    desde = timezone.now() - timedelta(hours=settings.NUEVA_CONVERSACION_HORAS)
    # Nueva = el bot todavía no respondió de verdad en esta ventana. No cuentan sus avisos de error
    # ni lo que escribió una persona: si Gemini falló en el primer "hola", el siguiente igual recibe el menú
    nueva_conversacion = not (
        cliente.mensajes.filter(creado__gte=desde, direccion=Mensaje.Direccion.SALIENTE, usuario__isnull=True, desde_telefono=False)
        .exclude(texto__in=(RESPUESTA_ERROR_IA, *AVISOS_SIN_IA))
        .exclude(texto__startswith=PREFIJO_AVISO_CERRADO)
        .exists()
    )
    ofrecer_menu = local.menu_al_saludar and nueva_conversacion
    if previo:
        entrante = previo
    else:
        try:
            entrante = Mensaje.objects.create(
                local=local,
                cliente=cliente,
                direccion=Mensaje.Direccion.ENTRANTE,
                tipo=adjunto.tipo if adjunto else Mensaje.Tipo.TEXTO,
                texto=" ".join(filter(None, [TEXTO_ADJUNTO.get(adjunto.tipo) if adjunto else None, texto])),
                wamid=wamid,
                mime_type=adjunto.mime_type if adjunto else "",
            )
        except IntegrityError:
            return ResultadoProceso(respuesta=None, duplicado=True)
    if adjunto and not entrante.archivo:
        entrante.archivo.save(adjunto.nombre, ContentFile(adjunto.datos), save=True)

    # Bot apagado por el local: todo lo atiende una persona desde el panel
    if not local.bot_activo:
        cliente.pedir_atencion("Bot apagado: responder desde el panel")
        return ResultadoProceso(respuesta=None, para_humano=True)

    # Una persona tiene la conversación: el bot no responde (el mensaje queda como no leído en el panel)
    if cliente.bot_pausado:
        logger.info("Bot pausado para %s/%s: mensaje para atención humana.", local.slug, cliente.destino)
        return ResultadoProceso(respuesta=None, para_humano=True)

    # Local cerrado (al momento): un aviso fijo sin IA y después silencio hasta que abra.
    # No gasta tokens ni cuenta para el plan; los mensajes igual quedan en el chat del panel.
    if _cerrado_sin_atencion(local, cliente):
        if _ya_avisado_cerrado(local, cliente):
            logger.info("Local %s cerrado: %s ya fue avisado, no se responde.", local.slug, cliente.destino)
            return ResultadoProceso(respuesta=None)
        aviso = texto_aviso_cerrado(local)
        return ResultadoProceso(respuesta=aviso, registro_respuesta=_registrar_saliente(local, cliente, aviso))

    # Mensajes agrupados: la IA los lee como uno solo ("emm" + "nose" + "transferencia")
    if previos:
        texto = "\n".join(filter(None, [*(t for t, _ in previos), texto]))
    historial = obtener_historial(local, cliente, excluir_ids=[*ids_previos, entrante.pk])

    try:
        ia = parser.interpretar(
            local.id, texto, historial=historial, cliente=cliente, adjunto=adjunto, primera_vez=ofrecer_menu
        )
    except GeminiError:
        logger.exception("Falló la interpretación de Gemini (local=%s, cliente=%s)", local.slug, cliente.destino)
        cliente.pedir_atencion(MOTIVO_FALLA_BOT)
        registro = _registrar_saliente(local, cliente, RESPUESTA_ERROR_IA)
        return ResultadoProceso(respuesta=RESPUESTA_ERROR_IA, registro_respuesta=registro)

    logger.debug("Interpretación IA para %s/%s: %s", local.slug, cliente.destino, ia)
    # Lo atendió la IA: cuenta para el plan y se registra lo que costó
    entrante.atendido_por_bot = True
    entrante.save(update_fields=["atendido_por_bot"])
    registrar_consumo_ia(local, getattr(parser, "ultimo_uso", None), mensaje=entrante)
    if cliente.necesita_humano and cliente.motivo_atencion == MOTIVO_FALLA_BOT:
        # El bot se recuperó: el aviso técnico ya no aplica (los pedidos de una persona sí se mantienen)
        cliente.necesita_humano = False
        cliente.motivo_atencion = ""
        cliente.save(update_fields=["necesita_humano", "motivo_atencion", "actualizado"])
    respuesta = ia["respuesta"]
    orden = None

    # El historial de la IA queda en texto: el audio se reemplaza por su transcripción
    if adjunto and adjunto.tipo == Mensaje.Tipo.AUDIO and ia["transcripcion"]:
        entrante.texto = f"🎤 {ia['transcripcion']}"
        entrante.save(update_fields=["texto"])
        texto = ia["transcripcion"]

    if adjunto and adjunto.tipo != Mensaje.Tipo.AUDIO and ia["comprobante"]["es_comprobante"]:
        comprobante, respuesta = registrar_comprobante(local, cliente, adjunto, ia["comprobante"])
        entrante.texto = f"🧾 Comprobante de transferencia {formatear_precio(comprobante.monto_detectado) if comprobante.monto_detectado else ''}".strip()
        entrante.save(update_fields=["texto"])
        registro = _registrar_saliente(local, cliente, respuesta)
        return ResultadoProceso(respuesta=respuesta, interpretacion=ia, comprobante=comprobante, registro_respuesta=registro)

    resultado_imagenes = []
    respuesta_de_codigo = True
    confirmacion_descartada = False
    if ia["pedido_confirmado"] and not es_confirmacion(texto or ia.get("transcripcion")):
        # La IA a veces toma como "sí" una respuesta que no lo es ("sin mensaje", "y que sea de chocolate"):
        # sin un sí claro no se crea el pedido; se reenvía el resumen (actualizado) para que lo confirme
        logger.info("Confirmación descartada por no ser un sí claro: %r", texto)
        ia = {**ia, "pedido_confirmado": False, "listo_para_confirmar": True}
        confirmacion_descartada = True
    if ia["pedido_confirmado"] or ia["listo_para_confirmar"]:
        # La IA solo interpreta; montos, validaciones y textos con precios los genera el backend
        pedido, error = calcular_pedido(local, ia)
        if error:
            respuesta = error
        elif ia["pedido_confirmado"]:
            orden = _crear_orden(local, cliente, texto, ia, pedido)
            respuesta = formatear_comprobante(orden)
        else:
            respuesta = formatear_resumen(local, pedido, ia["cliente_nombre"])
            # Resumen idéntico al último enviado = el cliente solo preguntó o comentó algo: responde la IA
            if confirmacion_descartada and _ultimo_mensaje_bot(local, cliente) == respuesta:
                # El texto de la IA se escribió creyendo que el cliente había confirmado ("ya lo estamos
                # preparando"): no se usa. Lo que se afirma sobre el pedido lo decide el código
                respuesta = TEXTO_CONFIRMACION_NO_CLARA
            elif _ultimo_mensaje_bot(local, cliente) == respuesta and ia["respuesta"]:
                # La pregunta de confirmación la pone el sistema: se quita si la IA ya la escribió
                propia = re.sub(r"\s*¿[^¿?]*confirm[^¿?]*\?\s*$", "", ia["respuesta"], flags=re.IGNORECASE).strip()
                respuesta = f"{propia or ia['respuesta']}\n\n¿Confirmas el pedido? Responde *sí* para confirmar."
    elif ia["enviar_menu"]:
        resultado_imagenes, respuesta = menu_para_enviar(local)
    elif ia["enviar_datos_transferencia"]:
        if local.acepta_transferencia:
            respuesta = formatear_datos_transferencia(local)
        else:
            respuesta = "Por ahora no aceptamos transferencias. Puedes pagar con: " + _pagos_aceptados(local) + "."
    else:
        respuesta_de_codigo = False

    # Conversación nueva que empieza con un saludo o "quiero pedir": el bot se presenta y manda
    # el menú de una (también si Gemini ya marcó enviar_menu: el saludo no se pierde)
    respuesta_previa = registro_previa = None
    es_bienvenida = (
        ofrecer_menu
        and (not respuesta_de_codigo or (ia["enviar_menu"] and not (ia["pedido_confirmado"] or ia["listo_para_confirmar"])))
        and ia["intencion"] in ("saludo", "pedido", "consulta")
        and not ia["items"]
        and ia["atencion_humana"] == "no"
    )
    if es_bienvenida and (ia["enviar_menu"] or ia["intencion"] in ("saludo", "pedido")):
        saludo = ia["respuesta"]
        resultado_imagenes, menu = menu_para_enviar(local)
        if resultado_imagenes:
            respuesta_previa, respuesta = saludo, menu  # saludo -> imágenes -> envío y horario
        else:
            respuesta = f"{saludo}\n\n{menu}"
        respuesta_de_codigo = True

    atencion = ia["atencion_humana"]
    if atencion != "no":
        cliente.pedir_atencion(ia["motivo_atencion"] or MOTIVO_DEFECTO[atencion], pausar_bot=atencion in ATENCION_PAUSA_BOT)
        aviso = _aviso_derivacion(local, atencion)
        # Si el código ya armó una respuesta (resumen, menú…), se agrega el aviso; si no, lo reemplaza
        respuesta = f"{respuesta}\n\n{aviso}" if respuesta_de_codigo else aviso

    if respuesta_previa:
        registro_previa = _registrar_saliente(local, cliente, respuesta_previa)
    if resultado_imagenes:
        _registrar_saliente(local, cliente, f"🖼️ (envió {len(resultado_imagenes)} imagen(es) del menú)")
    registro_respuesta = _registrar_saliente(local, cliente, respuesta)
    return ResultadoProceso(
        registro_respuesta=registro_respuesta,
        registro_previa=registro_previa,
        respuesta=respuesta, orden=orden, interpretacion=ia, imagenes=resultado_imagenes, respuesta_previa=respuesta_previa
    )


def registrar_comprobante(local, cliente, adjunto, datos):
    """
    Guarda el comprobante y lo asocia al pedido por transferencia más reciente del cliente
    (priorizando uno que aún no tenga comprobante). Devuelve (Comprobante, respuesta).
    """
    candidatos = (
        Orden.objects.del_local(local)
        .filter(Q(metodo_pago=MetodoPago.TRANSFERENCIA) | Q(abono__gt=0), cliente=cliente, creado__gte=timezone.now() - timedelta(hours=48))
        .exclude(estado=Orden.Estado.CANCELADO)
        .order_by("-creado")
    )
    orden = candidatos.filter(comprobantes__isnull=True).first() or candidatos.first()

    comprobante = Comprobante(
        local=local,
        cliente=cliente,
        orden=orden,
        mime_type=adjunto.mime_type,
        monto_detectado=datos["monto"],
        fecha_detectada=datos["fecha"],
        banco=datos["banco"],
        destinatario=datos["destinatario"],
    )
    comprobante.archivo.save(adjunto.nombre, ContentFile(adjunto.datos), save=True)
    logger.info("Comprobante %s recibido (local=%s, orden=%s)", comprobante.monto_detectado, local.slug, orden and orden.numero)

    monto = formatear_precio(comprobante.monto_detectado) if comprobante.monto_detectado else None
    if orden is None:
        respuesta = "¡Gracias! Recibimos tu comprobante 🧾. No encontramos un pedido con pago por transferencia; el local lo revisará."
    elif comprobante.coincide_monto:
        respuesta = f"¡Gracias! Recibimos tu comprobante por {monto} para el pedido #{orden.numero} ✅"
    elif monto:
        esperado = f"el abono del pedido #{orden.numero} es {formatear_precio(orden.abono)}" if orden.abono else (
            f"el total del pedido #{orden.numero} es {formatear_precio(orden.total)}"
        )
        cliente.pedir_atencion(f"Comprobante por {monto} no coincide: {esperado}")
        respuesta = f"Recibimos tu comprobante por {monto}, pero {esperado}. El local lo revisará y te contactará si falta algo."
    else:
        respuesta = f"¡Gracias! Recibimos tu comprobante para el pedido #{orden.numero} 🧾. El local lo revisará."
    return comprobante, respuesta


def calcular_pedido(local, ia):
    """
    Valida el pedido que interpretó la IA contra el catálogo y las reglas del local,
    y calcula los montos con los precios de la base de datos.
    Devuelve (PedidoCalculado, None) o (None, mensaje_de_error_para_el_cliente).
    """
    validos, invalidos = validar_items(local, ia["items"])

    if invalidos:
        logger.warning("Pedido con ítems inválidos (local=%s): %s", local.slug, invalidos)
        return None, (
            "Disculpa, hay productos de tu pedido que no tenemos disponibles: "
            + ", ".join(invalidos)
            + ". ¿Quieres cambiarlos por otra cosa del menú?"
        )
    if not validos:
        return None, "No encontré productos del menú en tu pedido. ¿Qué te gustaría pedir?"
    if not parece_nombre(ia["cliente_nombre"]):
        return None, "¿A nombre de quién dejo el pedido?"

    fecha = _parsear_fecha(ia.get("fecha_entrega"))
    if local.es_encargo:
        primera = local.primera_fecha_encargo()
        if primera is None:
            return None, "Por ahora no tenemos fechas disponibles para encargos. El local te contactará 🙏"
        if not fecha:
            return None, f"¿Para qué fecha lo necesitas? La primera fecha disponible es el {fecha_legible(primera)}."
        if fecha < primera:
            return None, (
                f"Necesitamos al menos {local.dias_anticipacion} día(s) hábil(es) de anticipación 🙏. "
                f"La primera fecha disponible es el {fecha_legible(primera)}. ¿Te sirve esa u otra posterior?"
            )
        if not local.es_dia_habil(fecha):
            return None, f"El {fecha_legible(fecha)} no atendemos. Nuestro horario: {local.horario_texto()}. ¿Qué otra fecha te sirve?"
    elif not local.esta_abierto():
        return None, texto_aviso_cerrado(local)

    hora = _parsear_hora(ia.get("hora_entrega"))
    if hora:
        dia = fecha if local.es_encargo else timezone.localdate()
        horario = local.horario_de(dia)
        cuando = f"El {fecha_legible(dia)}" if local.es_encargo else "Hoy"
        if not local.atiende_a_esa_hora(dia, hora):
            if horario is None:
                return None, f"{cuando} no atendemos 🙏. Nuestro horario: {local.horario_texto()}."
            return None, f"{cuando} atendemos de {horario[0]} a {horario[1]} 🙏. ¿A qué hora dentro de ese horario pasas?"
        ahora = timezone.localtime()
        if dia == ahora.date() and hora < ahora.time().replace(second=0, microsecond=0) and horario[1] > horario[0]:
            return None, f"Las {hora:%H:%M} ya pasaron 🙏. ¿A qué hora te acomoda?"

    # Sin delivery no hay nada que preguntar: siempre es retiro
    tipo = ia["tipo_entrega"] if local.hace_delivery else "retiro"
    if tipo == "delivery" and not local.hace_delivery:
        return None, "Por ahora no hacemos delivery, solo retiro en el local. ¿Pasas a buscarlo?"
    if tipo == "indefinido":
        return None, "¿Lo quieres con delivery o lo retiras en el local?"
    if tipo == "delivery" and not ia["direccion_entrega"]:
        return None, "¿A qué dirección te lo enviamos?"

    pago = ia["metodo_pago"]
    pide_abono = local.monto_abono(1) > 0
    if pide_abono and local.porcentaje_abono >= 100:
        pago = MetodoPago.TRANSFERENCIA  # todo por adelantado: no queda saldo que pagar al retirar
    if pago == "indefinido":
        if pide_abono:
            return None, (
                f"El abono del {local.porcentaje_abono}% se paga por transferencia. "
                f"El saldo, ¿cómo lo pagas al retirar? Aceptamos {_pagos_aceptados(local, tipo)}."
            )
        return None, f"¿Cómo vas a pagar? Aceptamos {_pagos_aceptados(local, tipo)}."
    if pago not in local.metodos_pago(tipo):
        if pago == MetodoPago.TARJETA and pago in local.metodos_pago("retiro"):
            # Acepta tarjeta, pero la máquina no viaja con el delivery
            return None, (
                "Para delivery no podemos llevar la máquina de tarjeta 😕. "
                f"Puedes pagar con {_pagos_aceptados(local, tipo)}, o retirarlo y pagar con tarjeta en el local."
            )
        return None, f"Disculpa, no aceptamos {ETIQUETAS_PAGO[pago].lower()}. Puedes pagar con {_pagos_aceptados(local, tipo)}."

    subtotal = sum((i["producto"].precio * i["cantidad"] for i in validos), Decimal("0"))
    if tipo == "delivery" and subtotal < local.pedido_minimo_delivery:
        return None, (
            f"El pedido mínimo para delivery es {formatear_precio(local.pedido_minimo_delivery)} "
            f"y tu pedido suma {formatear_precio(subtotal)}. "
            "¿Quieres agregar algo más o prefieres retirarlo en el local?"
        )

    costo_envio = local.costo_envio if tipo == "delivery" else Decimal("0")
    # La IA a veces repite la nota general en un producto ("Retira a las 15:00" dos veces): queda solo la general
    notas = ia["notas"]
    if notas:
        validos = [{**i, "notas": ""} if i["notas"].strip().lower() == notas.strip().lower() else i for i in validos]
    return PedidoCalculado(
        items=validos,
        tipo_entrega=tipo,
        direccion_entrega=ia["direccion_entrega"] if tipo == "delivery" else "",
        metodo_pago=pago,
        costo_envio=costo_envio,
        subtotal=subtotal,
        total=subtotal + costo_envio,
        fecha_entrega=fecha if local.es_encargo else None,
        abono=local.monto_abono(subtotal + costo_envio),
        notas=notas,
        hora_entrega=hora,
    ), None


def _crear_orden(local, cliente, texto, ia, pedido):
    # Actualizamos los datos del cliente con lo que aportó en la conversación
    tipo = pedido.tipo_entrega
    campos = []
    if ia["cliente_nombre"] and ia["cliente_nombre"] != cliente.nombre:
        cliente.nombre, campos = ia["cliente_nombre"], campos + ["nombre"]
    if tipo == "delivery" and ia["direccion_entrega"] != cliente.direccion:
        cliente.direccion, campos = ia["direccion_entrega"], campos + ["direccion"]
    if campos:
        cliente.save(update_fields=campos + ["actualizado"])

    orden = crear_orden(
        local=local,
        cliente=cliente,
        items=pedido.items,
        tipo_entrega=tipo,
        direccion_entrega=pedido.direccion_entrega,
        metodo_pago=pedido.metodo_pago,
        costo_envio=pedido.costo_envio,
        fecha_entrega=pedido.fecha_entrega,
        abono=pedido.abono,
        notas=pedido.notas,
        hora_entrega=pedido.hora_entrega,
        mensaje_original=texto,
        respuesta_ia=ia,
    )
    logger.info("Orden #%s creada para %s (total %s)", orden.numero, local.slug, orden.total)
    return orden


# ---------------------------------------------------------------------------
# Menú: importación desde fotos y envío de las imágenes por WhatsApp
# ---------------------------------------------------------------------------


def comparar_con_menu(local, extraidos):
    """
    Marca cada producto leído de la foto como nuevo / actualiza precio / sin cambios,
    comparando por nombre (sin distinguir mayúsculas) con el menú actual.
    """
    productos = list(Producto.objects.del_local(local))
    existentes = {p.nombre.lower(): p for p in productos}
    categorias = {p.categoria for p in productos if p.categoria}
    filas = []
    for item in extraidos:
        item = {**item, "categoria": _unificar_categoria(item["categoria"], categorias)}
        actual = existentes.get(item["nombre"].lower())
        if actual is None:
            estado = "nuevo"
        elif item["precio"] is not None and Decimal(item["precio"]) != actual.precio:
            estado = "actualiza_precio"
        else:
            estado = "sin_cambios"
        filas.append({**item, "estado": estado, "precio_actual": actual.precio if actual else None})
    return filas


def _unificar_categoria(categoria, existentes):
    """
    Si la carta dice 'ROLLS (10 piezas)' y el menú ya tiene 'Rolls', usa 'Rolls':
    así no se parte el menú en dos grupos. Si es una categoría nueva, la deja con mayúscula inicial.
    """
    limpia = re.sub(r"\s*\(.*?\)\s*", " ", categoria or "").strip()
    if not limpia:
        return ""
    for existente in existentes:
        if limpia.lower() == existente.lower() or limpia.lower().startswith(existente.lower() + " "):
            return existente
    return limpia[0].upper() + limpia[1:].lower() if limpia.isupper() else limpia


@transaction.atomic
def aplicar_importacion(local, items):
    """Crea los productos nuevos y actualiza los existentes (por nombre). Devuelve el conteo."""
    existentes = {p.nombre.lower(): p for p in Producto.objects.del_local(local)}
    orden = max((p.orden for p in existentes.values()), default=0)
    creados = actualizados = 0
    for item in items:
        actual = existentes.get(item["nombre"].lower())
        if actual:
            # Del producto existente solo se actualiza el precio (y la descripción si no tenía):
            # nombre y categoría los mantiene como el dueño los dejó
            actual.precio = item["precio"]
            actual.categoria = actual.categoria or item["categoria"]
            actual.descripcion = actual.descripcion or item["descripcion"]
            # `disponible` no se toca: "agotado" es una decisión del día, no de la carta
            actual.save()
            actualizados += 1
        else:
            orden += 1
            nuevo = Producto.objects.create(local=local, orden=orden, **item)
            existentes[nuevo.nombre.lower()] = nuevo
            creados += 1
    return {"creados": creados, "actualizados": actualizados}


def enviar_imagenes_menu(local, destino, imagenes):
    """Sube (o reutiliza) cada imagen en Meta y la envía. Devuelve cuántas se enviaron."""
    from . import whatsapp

    enviadas = 0
    vigencia = timezone.now() - timedelta(days=25)  # Meta las conserva ~30 días
    for imagen in imagenes:
        try:
            if not imagen.whatsapp_media_id or not imagen.whatsapp_subido or imagen.whatsapp_subido < vigencia:
                with imagen.archivo.open("rb") as f:
                    nombre = imagen.archivo.name.rsplit("/", 1)[-1]
                    imagen.whatsapp_media_id = whatsapp.subir_media(local, f.read(), imagen.mime_type, nombre)
                imagen.whatsapp_subido = timezone.now()
                imagen.save(update_fields=["whatsapp_media_id", "whatsapp_subido"])
            if whatsapp.enviar_imagen(local, destino, imagen.whatsapp_media_id):
                enviadas += 1
        except whatsapp.MediaError:
            logger.exception("No se pudo enviar la imagen de menú %s", imagen.pk)
    return enviadas
