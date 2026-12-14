"""
Administración: métricas internas de ComandaBot por local (solo superusuarios).

Dos calendarios distintos, a propósito:
- El PERÍODO que eliges (mes calendario o fechas a mano): costo real de Gemini (tokens de ConsumoIA ×
  GEMINI_PRECIOS_USD), mensajes, respuestas por la API, no entregados y pedidos. El ciclo de Google es el
  mes calendario (prepago: el crédito se descuenta al momento; los límites de gasto se reinician el día 1).
- El CICLO de cada local (se renueva el día en que empezó, ver Local.ciclo): uso de su plan y próxima renovación.
Los locales nunca ven esto: solo su propio contador.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import PLANES, ConsumoIA, Local, Mensaje, Orden, _inicio_del_dia, _mismo_dia_del_mes

# Avisar renovaciones con esta anticipación (para cobrarles a tiempo)
DIAS_AVISO_RENOVACION = 7


class EsSuperusuario(BasePermission):
    message = "Solo para administradores de ComandaBot."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_superuser)


def costo_ia_clp(modelo, tokens_entrada, tokens_salida):
    """Costo en pesos según los precios configurados. None si el modelo no tiene precio cargado."""
    precio = settings.GEMINI_PRECIOS_USD.get(modelo)
    if precio is None:
        return None
    usd = (Decimal(tokens_entrada) * Decimal(str(precio[0])) + Decimal(tokens_salida) * Decimal(str(precio[1]))) / 1_000_000
    return usd * settings.DOLAR_CLP


def periodo_del_mes(anio, mes):
    """Primer y último día del mes calendario."""
    primero = date(anio, mes, 1)
    return primero, _mismo_dia_del_mes(date(anio, mes, 1), anio, mes + 1) - timedelta(days=1)


def resumen(desde, hasta, hoy=None):
    """Métricas del período [desde, hasta] (ambos incluidos) y el ciclo actual de cada local."""
    hoy = hoy or timezone.localdate()
    en_periodo = Q(creado__gte=_inicio_del_dia(desde), creado__lt=_inicio_del_dia(hasta + timedelta(days=1)))
    salida_ok = Q(direccion="out", error_envio="")

    mensajes = {
        r["local_id"]: r
        for r in Mensaje.objects.filter(en_periodo)
        .values("local_id")
        .annotate(
            mensajes_clientes=Count("id", filter=Q(direccion="in")),
            mensajes_bot=Count("id", filter=Q(direccion="in", atendido_por_bot=True)),
            respuestas_bot=Count("id", filter=salida_ok & Q(usuario__isnull=True, desde_telefono=False)),
            respuestas_panel=Count("id", filter=salida_ok & Q(usuario__isnull=False)),
            respuestas_telefono=Count("id", filter=Q(direccion="out", desde_telefono=True)),
            no_entregados=Count("id", filter=Q(direccion="out") & ~Q(error_envio="")),
        )
    }
    pedidos = {
        r["local_id"]: r
        for r in Orden.objects.filter(en_periodo)
        .exclude(estado=Orden.Estado.CANCELADO)
        .values("local_id")
        .annotate(pedidos=Count("id"), ventas=Sum("total"))
    }
    ia = {}
    for r in ConsumoIA.objects.filter(en_periodo).values("local_id", "modelo").annotate(
        consultas=Count("id"), entrada=Sum("tokens_entrada"), salida=Sum("tokens_salida")
    ):
        d = ia.setdefault(r["local_id"], {"consultas": 0, "tokens_entrada": 0, "tokens_salida": 0, "costo": Decimal(0), "sin_precio": []})
        d["consultas"] += r["consultas"]
        d["tokens_entrada"] += r["entrada"]
        d["tokens_salida"] += r["salida"]
        costo = costo_ia_clp(r["modelo"], r["entrada"], r["salida"])
        if costo is None:
            d["sin_precio"].append(r["modelo"])
        else:
            d["costo"] += costo

    filas = []
    for local in Local.objects.order_by("nombre"):
        m = mensajes.get(local.id, {})
        p = pedidos.get(local.id, {})
        c = ia.get(local.id, {})
        ciclo = local.uso_del_ciclo(hoy)  # el plan va por el ciclo del local, no por el período elegido
        tope = ciclo["tope_plan"]
        renovacion = date.fromisoformat(ciclo["renovacion"])
        filas.append(
            {
                "id": local.id,
                "nombre": local.nombre,
                "activo": local.activo,
                "plan": local.plan,
                "plan_nombre": PLANES[local.plan]["nombre"],
                "tope_plan": tope,
                # Ciclo actual del local
                "ciclo_desde": ciclo["desde"],
                "renovacion": ciclo["renovacion"],
                "dias_para_renovar": (renovacion - hoy).days,
                # Pago: lo registra ComandaBot a mano (Local.pagado_hasta). Negativo en dias_pago = vencido.
                "pagado_hasta": local.pagado_hasta.isoformat() if local.pagado_hasta else None,
                "dias_pago": (local.pagado_hasta - hoy).days if local.pagado_hasta else None,
                "pago_vencido": bool(local.pagado_hasta and local.pagado_hasta < hoy),
                "mensajes_bot_ciclo": ciclo["mensajes_bot"],
                "uso_pct": round(ciclo["mensajes_bot"] * 100 / tope) if tope else 0,
                # Período elegido
                "mensajes_bot": m.get("mensajes_bot", 0),
                "mensajes_clientes": m.get("mensajes_clientes", 0),
                "respuestas_bot": m.get("respuestas_bot", 0),
                "respuestas_panel": m.get("respuestas_panel", 0),
                "respuestas_telefono": m.get("respuestas_telefono", 0),
                "respuestas_api": m.get("respuestas_bot", 0) + m.get("respuestas_panel", 0),
                "no_entregados": m.get("no_entregados", 0),
                "consultas_ia": c.get("consultas", 0),
                "tokens_entrada": c.get("tokens_entrada", 0),
                "tokens_salida": c.get("tokens_salida", 0),
                # Con un decimal: con pocos mensajes el costo son pocos pesos y redondear a entero distorsiona
                "costo_ia_clp": round(float(c.get("costo", 0)), 1),
                "modelos_sin_precio": c.get("sin_precio", []),
                "pedidos": p.get("pedidos", 0),
                # Costo de IA del período repartido entre los pedidos del período (incluye las conversaciones sin pedido)
                "costo_ia_por_pedido_clp": round(float(c.get("costo", 0)) / p["pedidos"], 1) if p.get("pedidos") else None,
                "ventas": round(p.get("ventas") or 0),
                "moneda": local.moneda,
            }
        )

    activos = [f for f in filas if f["activo"]]
    sumar = lambda clave: sum(f[clave] for f in filas)  # noqa: E731
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "dolar_clp": settings.DOLAR_CLP,
        "totales": {
            "locales_activos": len(activos),
            "cerca_del_tope": sum(80 <= f["uso_pct"] < 100 for f in activos),
            "sobre_el_tope": sum(f["uso_pct"] >= 100 for f in activos),
            "pagos_vencidos": sum(f["pago_vencido"] for f in activos),
            "sin_fecha_de_pago": sum(f["pagado_hasta"] is None for f in activos),
            "renuevan_pronto": sorted(
                [{"id": f["id"], "nombre": f["nombre"], "renovacion": f["renovacion"]}
                 for f in activos if f["dias_para_renovar"] <= DIAS_AVISO_RENOVACION],
                key=lambda r: r["renovacion"],
            ),
            "mensajes_bot": sumar("mensajes_bot"),
            "consultas_ia": sumar("consultas_ia"),
            "costo_ia_clp": round(sumar("costo_ia_clp"), 1),
            "costo_ia_por_mensaje_clp": round(sumar("costo_ia_clp") / sumar("consultas_ia"), 2) if sumar("consultas_ia") else None,
            "respuestas_api": sumar("respuestas_api"),
            "no_entregados": sumar("no_entregados"),
            "pedidos": sumar("pedidos"),
            "costo_ia_por_pedido_clp": round(sumar("costo_ia_clp") / sumar("pedidos"), 1) if sumar("pedidos") else None,
        },
        "locales": filas,
    }


def _fecha(valor, campo):
    try:
        return date.fromisoformat(valor)
    except (TypeError, ValueError):
        raise ValidationError({campo: "Formato esperado: AAAA-MM-DD."})


class ResumenAdminView(APIView):
    """
    GET /api/admin/resumen/?desde=AAAA-MM-DD&hasta=AAAA-MM-DD  (ambos incluidos)
    o   GET /api/admin/resumen/?mes=AAAA-MM                   (por defecto, el mes en curso)
    """

    permission_classes = [EsSuperusuario]

    def get(self, request):
        q = request.query_params
        if q.get("desde") or q.get("hasta"):
            desde, hasta = _fecha(q.get("desde"), "desde"), _fecha(q.get("hasta"), "hasta")
            if hasta < desde or (hasta - desde).days > 400:
                raise ValidationError({"hasta": "El período debe ir de 'desde' a 'hasta' y durar como máximo 400 días."})
        else:
            valor = q.get("mes") or timezone.localdate().strftime("%Y-%m")
            try:
                anio, mes = (int(x) for x in valor.split("-"))
                if not 1 <= mes <= 12 or anio < 2000:
                    raise ValueError
            except ValueError:
                raise ValidationError({"mes": "Formato esperado: AAAA-MM."})
            desde, hasta = periodo_del_mes(anio, mes)
        return Response(resumen(desde, hasta))
