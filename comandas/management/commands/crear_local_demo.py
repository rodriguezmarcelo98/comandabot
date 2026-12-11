from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from comandas.models import DIAS, Local, Producto

MENU_DEMO = [
    ("Pizza Napolitana", "Pizzas", "9990", "Salsa de tomate, mozzarella, tomate y orégano"),
    ("Pizza Pepperoni", "Pizzas", "10990", "Mozzarella y pepperoni"),
    ("Pizza Hawaiana", "Pizzas", "10490", "Mozzarella, jamón y piña"),
    ("Completo Italiano", "Sándwiches", "3500", "Vienesa, tomate, palta y mayo"),
    ("Churrasco Italiano", "Sándwiches", "6990", "Carne, tomate, palta y mayo en pan frica"),
    ("Empanada de pino", "Empanadas", "2500", "Carne, cebolla, huevo y aceituna"),
    ("Empanada de queso", "Empanadas", "2200", "Frita"),
    ("Coca-Cola 1.5L", "Bebidas", "2500", ""),
    ("Cerveza Escudo 1L", "Bebidas", "2990", ""),
]


class Command(BaseCommand):
    help = "Crea (o actualiza) un local de demo con menú, para probar el bot."

    def add_arguments(self, parser):
        parser.add_argument("--phone-number-id", help="Phone number ID de Meta (si se omite, se conserva el actual)")
        parser.add_argument("--numero", default="", help="Número visible, ej. +15551234567")
        parser.add_argument("--usuario", default="admin", help="Usuario que tendrá acceso al local")

    def handle(self, *args, **opts):
        datos = {
            "nombre": "Pizzería Demo",
            "direccion": "Av. Providencia 1234, Providencia",
            "horario": "",
            "horario_semanal": {
                dia: ({"abierto": False, "desde": "19:00", "hasta": "00:00"} if dia == "lun"
                      else {"abierto": True, "desde": "19:00", "hasta": "00:00"})
                for dia in DIAS
            },
            # El demo acepta pedidos a cualquier hora para poder probarlo
            "reglas": (
                "- Envíos solo dentro de 3 km del local.\n"
                "- Las empanadas se venden por unidad."
            ),
            "hace_delivery": True,
            "costo_envio": Decimal("2000"),
            "pedido_minimo_delivery": Decimal("10000"),
            "moneda": "CLP",
            "tiempo_retiro": "20 a 30 minutos",
            "tiempo_delivery": "40 a 50 minutos",
            "acepta_efectivo": True,
            "acepta_transferencia": True,
            "acepta_tarjeta": True,
            # Datos ficticios de ejemplo: reemplazar por los reales desde el admin
            "datos_transferencia": (
                "Nombre: Pizzería Demo SpA\n"
                "RUT: 76.123.456-7\n"
                "Banco: Banco Estado\n"
                "Cuenta Corriente N° 12345678\n"
                "Email: pagos@pizzeriademo.cl"
            ),
        }
        # Los datos de WhatsApp solo se pisan si se pasan explícitamente
        if opts["phone_number_id"]:
            datos["whatsapp_phone_number_id"] = opts["phone_number_id"]
        if opts["numero"]:
            datos["whatsapp_numero"] = opts["numero"]

        local, creado = Local.objects.update_or_create(
            slug="pizzeria-demo",
            defaults=datos,
            create_defaults={"whatsapp_phone_number_id": "000000000000000", **datos},
        )
        for posicion, (nombre, categoria, precio, descripcion) in enumerate(MENU_DEMO, start=1):
            Producto.objects.update_or_create(
                local=local,
                nombre=nombre,
                defaults={"categoria": categoria, "precio": Decimal(precio), "descripcion": descripcion, "orden": posicion},
            )
        # Se borran los productos fuera del menú: las órdenes conservan nombre y precio en ItemOrden
        local.productos.exclude(nombre__in=[m[0] for m in MENU_DEMO]).delete()
        if user := get_user_model().objects.filter(username=opts["usuario"]).first():
            local.usuarios.add(user)

        accion = "creado" if creado else "actualizado"
        self.stdout.write(self.style.SUCCESS(f"Local '{local}' {accion} (id={local.id}, phone_number_id={local.whatsapp_phone_number_id})"))
