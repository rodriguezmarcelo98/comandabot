# TEMPORAL (PRUEBA-COEXISTENCIA): local para probar "Conectar WhatsApp" con el chip real.
# Borrar este archivo y la línea CREAR_LOCAL_PRUEBA de start.sh cuando termine la prueba.
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from comandas.models import DIAS, Local, Producto

MENU = [
    ("Café americano", "Café", "1800", "Grande, 12 oz"),
    ("Café latte", "Café", "2500", "Con leche, grande"),
    ("Capuchino", "Café", "2700", "Con espuma y canela"),
    ("Tostada con palta", "Para comer", "3900", "Pan de masa madre, palta y huevo"),
    ("Sándwich ave pimentón", "Para comer", "4900", "Pollo, pimentón y mayo en pan ciabatta"),
    ("Croissant de mantequilla", "Para comer", "1900", ""),
    ("Kuchen de nuez (porción)", "Dulces", "3200", ""),
    ("Brownie", "Dulces", "2200", "Con nueces"),
    ("Jugo natural naranja", "Bebidas", "2800", "350 cc, exprimido"),
    ("Agua mineral", "Bebidas", "1200", "500 cc"),
]


class Command(BaseCommand):
    help = "Crea (o actualiza) el local de prueba 'Cafetería Prueba' con menú y horario, abierto de 08:00 a 23:00 todos los días."

    def handle(self, *args, **opts):
        datos = {
            "nombre": "Cafetería Prueba",
            "direccion": "Av. Providencia 1234, Providencia",
            "horario": "",
            "horario_semanal": {dia: {"abierto": True, "desde": "08:00", "hasta": "23:00"} for dia in DIAS},
            "reglas": "- Los cafés se preparan al momento.\n- No hay delivery.",
            "hace_delivery": False,
            "moneda": "CLP",
            "tiempo_retiro": "10 a 15 minutos",
            "acepta_efectivo": True,
            "acepta_transferencia": True,
            "acepta_tarjeta": True,
            "datos_transferencia": (
                "Nombre: Cafetería Prueba SpA\nRUT: 76.000.000-0\nBanco: Banco Estado\n"
                "Cuenta Vista N° 00000000\nEmail: pagos@ejemplo.cl"
            ),
        }
        local, creado = Local.objects.update_or_create(
            slug="cafeteria-prueba",
            defaults=datos,
            create_defaults={"whatsapp_phone_number_id": "pendiente-cafeteria-prueba", **datos},
        )
        for posicion, (nombre, categoria, precio, descripcion) in enumerate(MENU, start=1):
            Producto.objects.update_or_create(
                local=local, nombre=nombre,
                defaults={"categoria": categoria, "precio": Decimal(precio), "descripcion": descripcion, "orden": posicion},
            )
        local.productos.exclude(nombre__in=[m[0] for m in MENU]).delete()
        # Acceso para los superusuarios (el dueño de la plataforma) para verlo en el panel
        for u in get_user_model().objects.filter(is_superuser=True):
            local.usuarios.add(u)
        self.stdout.write(self.style.SUCCESS(f"Local '{local}' {'creado' if creado else 'actualizado'} (id={local.id})"))
