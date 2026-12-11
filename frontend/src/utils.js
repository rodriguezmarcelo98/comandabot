const formatosMoneda = {}

export function formatearPrecio(monto, moneda = 'CLP') {
  formatosMoneda[moneda] ??= new Intl.NumberFormat('es-CL', {
    style: 'currency',
    currency: moneda,
    maximumFractionDigits: moneda === 'CLP' ? 0 : 2,
  })
  return formatosMoneda[moneda].format(Number(monto))
}

const formatoHora = new Intl.DateTimeFormat('es-CL', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
const formatoFechaHora = new Intl.DateTimeFormat('es-CL', {
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

export const hora = (iso) => formatoHora.format(new Date(iso))
export const fechaHora = (iso) => formatoFechaHora.format(new Date(iso))

export const minutosDesde = (iso, ahora = Date.now()) => Math.max(0, Math.floor((ahora - new Date(iso)) / 60000))

export function textoEspera(minutos) {
  if (minutos < 1) return 'recién'
  if (minutos < 60) return `hace ${minutos} min`
  return `hace ${Math.floor(minutos / 60)} h ${minutos % 60} min`
}

/** Fecha local en formato YYYY-MM-DD (lo que espera la API). */
export function fechaISO(fecha = new Date()) {
  const d = new Date(fecha)
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset())
  return d.toISOString().slice(0, 10)
}

export function sumarDias(dias, base = new Date()) {
  const d = new Date(base)
  d.setDate(d.getDate() + dias)
  return d
}

export const PAGOS = {
  efectivo: { label: 'Efectivo', icono: '💵', clase: 'bg-lime-100 text-lime-900' },
  transferencia: { label: 'Transferencia', icono: '🏦', clase: 'bg-indigo-100 text-indigo-900' },
  tarjeta: { label: 'Débito/Crédito', icono: '💳', clase: 'bg-slate-200 text-slate-900' },
}

export const ESTADOS = {
  pendiente: { label: 'Pendiente', clase: 'bg-amber-100 text-amber-900 ring-amber-300' },
  retirado: { label: 'Retirado', clase: 'bg-emerald-100 text-emerald-900 ring-emerald-300' },
  // Delivery entregado (el estado interno sigue siendo 'enviado')
  enviado: { label: 'Entregado', clase: 'bg-sky-100 text-sky-900 ring-sky-300' },
  cancelado: { label: 'Cancelado', clase: 'bg-rose-100 text-rose-900 ring-rose-300' },
}

/** Días desde hoy hasta una fecha 'YYYY-MM-DD' (0 = hoy, 1 = mañana, negativo = ya pasó). */
export function diasHasta(fechaIso, ahora = new Date()) {
  const [a, m, d] = fechaIso.split('-').map(Number)
  const hoy = new Date(ahora.getFullYear(), ahora.getMonth(), ahora.getDate())
  return Math.round((new Date(a, m - 1, d) - hoy) / 86400000)
}

const DIAS_CORTOS = ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb']

/** 'YYYY-MM-DD' -> 'sáb 07/11' (mismo formato que ve el cliente por WhatsApp). */
function diaFecha(fechaIso) {
  const [a, m, d] = fechaIso.split('-').map(Number)
  const fecha = new Date(a, m - 1, d)
  return `${DIAS_CORTOS[fecha.getDay()]} ${String(d).padStart(2, '0')}/${String(m).padStart(2, '0')}`
}

/** Ej: 'HOY', 'mañana', 'vie 08/11' (y 'atrasado' si la fecha ya pasó). */
export function textoFechaEntrega(fechaIso, ahora = new Date()) {
  const dias = diasHasta(fechaIso, ahora)
  if (dias < 0) return `atrasado (${diaFecha(fechaIso)})`
  if (dias === 0) return 'HOY'
  if (dias === 1) return 'mañana'
  return diaFecha(fechaIso)
}

/** Cómo mostrar a un cliente: su nombre, o su número; sin ninguno (nombre de usuario de WhatsApp sin número), un genérico. */
export const nombreCliente = (c) => c.nombre || (c.telefono ? `+${c.telefono}` : 'Cliente de WhatsApp')

/** Su número para llamar o escribirle; Meta no lo da si el cliente usa nombre de usuario y no había escrito antes. */
export const telefonoCliente = (c) => (c.telefono ? `+${c.telefono}` : 'Sin número (usa nombre de usuario)')
