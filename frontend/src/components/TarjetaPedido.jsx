import { useState } from 'react'
import { PAGOS, diasHasta, fechaHora, formatearPrecio, hora, telefonoCliente, textoEspera, textoFechaEntrega } from '../utils'
import VisorComprobante from './VisorComprobante'

// Cuánto lleva esperando el pedido: cambia el color del borde para priorizar
function urgencia(minutos) {
  if (minutos >= 30) return { borde: 'border-red-600', chip: 'bg-red-600 text-white' }
  if (minutos >= 15) return { borde: 'border-orange-500', chip: 'bg-orange-500 text-white' }
  return { borde: 'border-amber-400', chip: 'bg-amber-100 text-amber-900' }
}

// Encargos: la urgencia depende de cuánto falta para la fecha de entrega, no de cuándo llegó
function urgenciaEncargo(fechaEntrega) {
  const dias = diasHasta(fechaEntrega)
  if (dias <= 0) return { borde: 'border-red-600', chip: 'bg-red-600 text-white' }
  if (dias === 1) return { borde: 'border-orange-500', chip: 'bg-orange-500 text-white' }
  return { borde: 'border-slate-300', chip: 'bg-slate-200 text-slate-800' }
}

/**
 * Pago por transferencia (o abono) sin comprobante, o con un monto que no calza. No se bloquea (el cliente
 * puede haber pagado y mostrarlo al retirar, o el dueño verlo en su banco): se pide confirmar antes de
 * avisar o cerrar. Devuelve el motivo, o null si no hay nada que revisar.
 */
function problemaDePago(pedido, moneda) {
  const abono = Number(pedido.abono)
  if (pedido.metodo_pago !== 'transferencia' && !(abono > 0)) return null
  const esperado = formatearPrecio(abono > 0 ? abono : pedido.total, moneda)
  const ultimo = pedido.comprobantes?.[0]
  if (!ultimo) {
    return abono > 0
      ? `El abono de ${esperado} es por transferencia y todavía no llega el comprobante.`
      : 'Este pedido es por transferencia y todavía no llega el comprobante.'
  }
  if (ultimo.coincide_monto === false) {
    return `El comprobante es de ${formatearPrecio(ultimo.monto_detectado, moneda)} y el pedido es de ${esperado}.`
  }
  if (ultimo.coincide_monto == null) return 'Llegó un comprobante, pero no se pudo leer el monto.'
  return null
}

/** Estado del pago por transferencia según el último comprobante recibido. */
function EstadoComprobante({ pedido, moneda, onVer }) {
  const ultimo = pedido.comprobantes?.[0]
  if (!ultimo) {
    return (
      <div className="rounded-xl bg-amber-100 px-3 py-2 text-base font-bold text-amber-900">
        ⏳ Esperando comprobante{Number(pedido.abono) > 0 && ' del abono'}
      </div>
    )
  }
  const monto = ultimo.monto_detectado ? formatearPrecio(ultimo.monto_detectado, moneda) : null
  const estilo =
    ultimo.coincide_monto === true
      ? { clase: 'bg-emerald-100 text-emerald-900', texto: `✅ Comprobante ${monto}` }
      : ultimo.coincide_monto === false
        ? { clase: 'bg-rose-100 text-rose-900', texto: `⚠️ Comprobante ${monto} · no coincide` }
        : { clase: 'bg-slate-200 text-slate-900', texto: '🧾 Comprobante recibido · revisar monto' }
  return (
    <button
      onClick={onVer}
      className={`flex w-full items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-base font-bold ${estilo.clase} hover:brightness-95`}
    >
      <span>{estilo.texto}</span>
      <span className="shrink-0 underline underline-offset-2">Ver</span>
    </button>
  )
}

export default function TarjetaPedido({ pedido, moneda, minutos, destacado, onCerrar, onAvisar, onImprimir, onAbrirChat }) {
  const [confirmandoCancelacion, setConfirmandoCancelacion] = useState(false)
  const [avisando, setAvisando] = useState(false)
  // 'avisar' | 'cerrar' mientras se pregunta si el pago por transferencia ya se verificó
  const [confirmandoPago, setConfirmandoPago] = useState(null)
  const [viendoComprobante, setViendoComprobante] = useState(false)
  const esDelivery = pedido.tipo_entrega === 'delivery'
  const pago = PAGOS[pedido.metodo_pago]
  const encargo = Boolean(pedido.fecha_entrega)
  const { borde, chip } = encargo ? urgenciaEncargo(pedido.fecha_entrega) : urgencia(minutos)
  const abono = Number(pedido.abono)
  const horaEntrega = pedido.hora_entrega?.slice(0, 5) // 'HH:MM:SS' -> 'HH:MM'
  const problemaPago = problemaDePago(pedido, moneda)

  const avisar = async () => {
    setAvisando(true)
    await onAvisar(pedido)
    setAvisando(false)
  }
  const cerrar = () => onCerrar(pedido, esDelivery ? 'enviado' : 'retirado')
  // Con un pago por transferencia sin verificar, primero se pregunta; si no, se hace directo
  const conVerificacionDePago = (accion) => () => {
    if (problemaPago) setConfirmandoPago(accion)
    else if (accion === 'avisar') avisar()
    else cerrar()
  }

  return (
    <article
      className={`flex flex-col overflow-hidden rounded-2xl border-t-8 bg-white shadow-md ring-1 ring-slate-200 ${borde} ${
        destacado ? 'pedido-nuevo' : ''
      }`}
    >
      {pedido.cliente.necesita_humano && (
        <button
          onClick={() => onAbrirChat(pedido.cliente.id)}
          className="flex items-center justify-between gap-3 bg-rose-600 px-5 py-2.5 text-left text-white hover:bg-rose-700"
        >
          <span className="min-w-0 truncate text-base font-bold">🙋 {pedido.cliente.motivo_atencion || 'Necesita atención'}</span>
          <span className="shrink-0 rounded-lg bg-white px-3 py-1 text-sm font-black text-rose-700">Responder</span>
        </button>
      )}

      {/* Encabezado: número, hora y espera */}
      <header className="flex items-start justify-between gap-3 px-5 pt-4">
        <div>
          <p className="text-4xl font-black tabular-nums leading-none">#{pedido.numero}</p>
          {/* El tipo bien visible: el color del borde de arriba es la espera, no el tipo */}
          <span
            className={`mt-2 inline-block rounded-lg px-2.5 py-1 text-sm font-black uppercase tracking-wide text-white ${
              esDelivery ? 'bg-sky-600' : 'bg-violet-600'
            }`}
          >
            {esDelivery ? '🛵 Delivery' : '🏪 Retiro'}
          </span>
          {destacado && (
            <span className="ml-2 mt-2 inline-block rounded-full bg-amber-400 px-3 py-0.5 text-sm font-black uppercase tracking-wide">
              Nuevo
            </span>
          )}
        </div>
        {encargo ? (
          <div className="text-right">
            <p className={`inline-block rounded-xl px-3 py-1 text-xl font-black ${chip}`}>
              📅 {textoFechaEntrega(pedido.fecha_entrega)}
              {horaEntrega && ` · ${horaEntrega}`}
            </p>
            <p className="mt-1 text-sm text-slate-500">pedido el {fechaHora(pedido.creado)}</p>
          </div>
        ) : (
          <div className="text-right">
            <p className="text-2xl font-bold tabular-nums">{hora(pedido.creado)}</p>
            <p className={`mt-1 inline-block rounded-full px-3 py-0.5 text-sm font-bold ${chip}`}>{textoEspera(minutos)}</p>
          </div>
        )}
      </header>

      {/* Cliente y entrega */}
      <div className="space-y-2 px-5 pt-3">
        <p className="truncate text-2xl font-semibold" title={pedido.cliente.nombre}>
          {pedido.cliente.nombre || 'Cliente sin nombre'}
        </p>
        <p className="text-base text-slate-500">📞 {telefonoCliente(pedido.cliente)}</p>
        <div
          className={`rounded-xl px-3 py-2 text-lg font-bold ${
            esDelivery ? 'bg-sky-100 text-sky-900' : 'bg-violet-100 text-violet-900'
          }`}
        >
          {esDelivery ? '🛵 Delivery' : '🏪 Retiro en local'}
          {!encargo && horaEntrega && ` · 🕒 ${horaEntrega}`}
          {esDelivery && pedido.direccion_entrega && (
            <span className="block text-base font-semibold">{pedido.direccion_entrega}</span>
          )}
        </div>
        {pago && (
          <div className={`rounded-xl px-3 py-2 text-lg font-bold ${pago.clase}`}>
            {pago.icono} {abono > 0 && abono < Number(pedido.total) ? `Saldo: ${pago.label}` : pago.label}
          </div>
        )}
        {(pedido.metodo_pago === 'transferencia' || abono > 0) && (
          <EstadoComprobante pedido={pedido} moneda={moneda} onVer={() => setViendoComprobante(true)} />
        )}
      </div>

      {/* Productos */}
      <ul className="flex-1 space-y-2 px-5 py-4">
        {pedido.items.map((item) => (
          <li key={item.id} className="text-xl leading-snug">
            <span className="mr-2 inline-block min-w-10 font-black tabular-nums">{item.cantidad}×</span>
            <span className="font-semibold">{item.nombre_producto}</span>
            {item.notas && <p className="ml-12 text-base font-medium italic text-amber-700">→ {item.notas}</p>}
          </li>
        ))}
        {pedido.notas && (
          <li className="rounded-lg bg-amber-50 px-3 py-2 text-base font-medium text-amber-900">📝 {pedido.notas}</li>
        )}
      </ul>

      {/* Total y acciones */}
      <footer className="space-y-3 border-t border-slate-100 bg-slate-50 px-5 py-4">
        <div className="flex items-baseline justify-between">
          <span className="text-lg font-semibold text-slate-500">Total</span>
          <span className="text-3xl font-black tabular-nums">{formatearPrecio(pedido.total, moneda)}</span>
        </div>
        {abono > 0 && (
          <p className="flex justify-between text-base font-semibold text-slate-600">
            <span>Abono {formatearPrecio(abono, moneda)}</span>
            <span>Saldo al retirar {formatearPrecio(Number(pedido.total) - abono, moneda)}</span>
          </p>
        )}

        {/* Dos pasos: 1) avisar al cliente por WhatsApp (listo / en camino), 2) cerrar al retirarlo o entregarlo.
            Si falta el comprobante de una transferencia, cada paso pide confirmar el pago antes */}
        {confirmandoPago ? (
          <div className="space-y-3 rounded-xl bg-amber-50 p-4 ring-2 ring-amber-300" role="alertdialog" aria-label="Confirmar pago">
            <p className="text-base font-bold text-amber-900">⚠️ {problemaPago}</p>
            <p className="text-base text-amber-900">¿Ya verificaste el pago en tu banco?</p>
            <div className="flex gap-2">
              <button
                onClick={() => {
                  const accion = confirmandoPago
                  setConfirmandoPago(null)
                  accion === 'avisar' ? avisar() : cerrar()
                }}
                className="h-12 flex-1 rounded-xl bg-amber-600 px-2 text-base font-bold text-white hover:bg-amber-700"
              >
                Sí, ya pagó: {confirmandoPago === 'avisar' ? 'avisar igual' : esDelivery ? 'entregado' : 'retirado'}
              </button>
              <button
                onClick={() => setConfirmandoPago(null)}
                className="h-12 flex-1 rounded-xl bg-white text-base font-bold ring-1 ring-slate-300 hover:bg-slate-100"
              >
                Esperar
              </button>
            </div>
          </div>
        ) : pedido.avisado_en ? (
          <>
            <p className="text-center text-sm font-bold text-emerald-700">
              {esDelivery ? '🛵 Avisado que va en camino' : '📣 Avisado que está listo'} · {hora(pedido.avisado_en)}
            </p>
            <button
              onClick={conVerificacionDePago('cerrar')}
              className="h-16 w-full rounded-xl bg-emerald-600 text-2xl font-black text-white shadow-sm transition hover:bg-emerald-700 active:scale-[0.98]"
            >
              {esDelivery ? '✅ Entregado' : '✅ Retirado'}
            </button>
          </>
        ) : (
          <>
            <button
              onClick={conVerificacionDePago('avisar')}
              disabled={avisando}
              className="h-16 w-full rounded-xl bg-sky-600 text-2xl font-black text-white shadow-sm transition hover:bg-sky-700 active:scale-[0.98] disabled:opacity-60"
              title="Le manda un WhatsApp al cliente; el pedido queda acá hasta que lo marques como retirado o entregado"
            >
              {avisando ? 'Avisando…' : esDelivery ? '🛵 Va en camino' : '📣 Pedido listo'}
            </button>
            <button
              onClick={conVerificacionDePago('cerrar')}
              className="w-full text-center text-sm font-semibold text-slate-500 underline-offset-2 hover:text-slate-800 hover:underline"
            >
              {esDelivery ? 'Marcar entregado sin avisar' : 'Ya lo retiró: cerrar sin avisar'}
            </button>
          </>
        )}

        {confirmandoCancelacion ? (
          <div className="flex gap-2">
            <button
              onClick={() => onCerrar(pedido, 'cancelado')}
              className="h-12 flex-1 rounded-xl bg-rose-600 text-lg font-bold text-white hover:bg-rose-700"
            >
              Sí, cancelar
            </button>
            <button
              onClick={() => setConfirmandoCancelacion(false)}
              className="h-12 flex-1 rounded-xl bg-white text-lg font-bold ring-1 ring-slate-300 hover:bg-slate-100"
            >
              No
            </button>
          </div>
        ) : (
          <div className="flex gap-2">
            <button
              onClick={() => onAbrirChat(pedido.cliente.id)}
              className="h-12 flex-1 rounded-xl bg-white text-lg font-semibold ring-1 ring-slate-300 hover:bg-slate-100"
            >
              💬 Chat
            </button>
            <button
              onClick={() => onImprimir(pedido)}
              className="h-12 flex-1 rounded-xl bg-white text-lg font-semibold ring-1 ring-slate-300 hover:bg-slate-100"
            >
              🖨️{pedido.impresa ? ' ✓' : ''}
            </button>
            <button
              onClick={() => setConfirmandoCancelacion(true)}
              className="h-12 flex-1 rounded-xl bg-white text-lg font-semibold text-rose-700 ring-1 ring-slate-300 hover:bg-rose-50"
            >
              ✕ Cancelar
            </button>
          </div>
        )}
      </footer>

      {viendoComprobante && pedido.comprobantes?.[0] && (
        <VisorComprobante
          comprobante={pedido.comprobantes[0]}
          pedido={pedido}
          moneda={moneda}
          onCerrar={() => setViendoComprobante(false)}
        />
      )}
    </article>
  )
}
