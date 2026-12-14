# TEMPORAL (DEMO-CAFE): deja el local "cafeteria-prueba" como demo pública de ComandaBot (menú + reglas + abierto 24 h).
# Se ejecuta al desplegar con CARGAR_DEMO_CAFE=1 (ver start.sh). Es idempotente PERO pisa menú y reglas cada vez:
# después del primer despliegue dejar la variable VACÍA. Borrar este archivo y su línea de start.sh cuando ya no haga falta.
from decimal import Decimal

from django.core.management.base import BaseCommand

from comandas.models import Local, Producto

MENU = [
    ("Espresso", "Cafés", "1800", ""),
    ("Americano", "Cafés", "2200", ""),
    ("Cappuccino", "Cafés", "2900", "Con espuma y canela"),
    ("Latte", "Cafés", "3200", "Con leche"),
    ("Mocaccino", "Cafés", "3400", "Con chocolate"),
    ("Croissant", "Pastelería", "1900", "De mantequilla"),
    ("Kuchen de manzana (porción)", "Pastelería", "2800", ""),
    ("Brownie", "Pastelería", "2500", "Con nueces"),
    ("Pie de limón (porción)", "Pastelería", "3200", ""),
    ("Tostada con palta", "Salado", "4500", "Pan de masa madre y palta"),
    ("Sándwich jamón queso", "Salado", "4200", ""),
    ("Sándwich ave pimentón", "Salado", "5200", "Pollo, pimentón y mayo en pan ciabatta"),
    ("Jugo natural", "Bebidas", "3200", "Naranja, 350 cc"),
    ("Limonada menta jengibre", "Bebidas", "3500", "350 cc"),
    ("Agua mineral", "Bebidas", "1500", "500 cc"),
    ("Desayuno café + croissant", "Desayuno", "4200", "Un café a elección (espresso, americano o cappuccino) y un croissant"),
]

REGLAS = (
    "- Este local es una DEMOSTRACIÓN de ComandaBot, un sistema para recibir pedidos por WhatsApp. "
    "Los pedidos de esta demo no son reales y no se prepara ni se cobra nada.\n"
    "- En tu primer mensaje a cada persona, aclara en una frase que es una demo de ComandaBot y que puede hacer un pedido de prueba.\n"
    "- Si la persona quiere contratar ComandaBot o pregunta cuánto cuesta: son $44.900 al mes por local, con 14 días de prueba gratis. "
    "Para contratar debe escribir a contacto@comandabot.cl o visitar comandabot.cl.\n"
    "- Atendemos las 24 horas, todos los días.\n"
    "- No hay delivery: los pedidos son para retirar."
)


class Command(BaseCommand):
    help = "Deja 'cafeteria-prueba' como demo pública de ComandaBot (menú, reglas, 24 h). TEMPORAL."

    def handle(self, *args, **opts):
        datos = {
            "nombre": "Café Demo ComandaBot",
            "direccion": "Demo: no es un local real",
            "horario": "",
            "horario_semanal": {},  # sin horario cargado = abierto siempre (Local.esta_abierto)
            "reglas": REGLAS,
            "hace_delivery": False,
            "moneda": "CLP",
            "tiempo_retiro": "10 a 15 minutos",
            "acepta_efectivo": True,
            "acepta_transferencia": True,
            "acepta_tarjeta": True,
            "datos_transferencia": (
                "Nombre: Café Demo ComandaBot\nRUT: 76.000.000-0\nBanco: Banco Estado\n"
                "Cuenta Vista N° 00000000\nEmail: contacto@comandabot.cl\n(datos de ejemplo: es una demo)"
            ),
        }
        # El número de WhatsApp y el token ya conectados NO se tocan: solo se usan en la creación.
        local, creado = Local.objects.update_or_create(
            slug="cafeteria-prueba",
            defaults=datos,
            create_defaults={"whatsapp_phone_number_id": "pendiente-cafeteria-prueba", **datos},
        )
        for posicion, (nombre, categoria, precio, descripcion) in enumerate(MENU, start=1):
            Producto.objects.update_or_create(
                local=local, nombre=nombre,
                defaults={"categoria": categoria, "precio": Decimal(precio), "descripcion": descripcion, "orden": posicion, "disponible": True},
            )
        local.productos.exclude(nombre__in=[m[0] for m in MENU]).delete()
        self.stdout.write(self.style.SUCCESS(f"Demo '{local}' {'creada' if creado else 'actualizada'} (id={local.id}, {local.productos.count()} productos)"))
