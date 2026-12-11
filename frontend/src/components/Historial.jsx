import { useCallback, useEffect, useState } from 'react'
import { mensajeDeError, obtenerHistorial, obtenerResumen } from '../api'
import { ESTADOS, PAGOS, fechaHora, fechaISO, formatearPrecio, nombreCliente, sumarDias } from '../utils'

const RANGOS = [
  { id: 'hoy', label: 'Hoy', rango: () => [new Date(), new Date()] },
  { id: 'ayer', label: 'Ayer', rango: () => [sumarDias(-1), sumarDias(-1)] },
  { id: '7d', label: '7 días', rango: () => [sumarDias(-6), new Date()] },
  {
    id: 'mes',
    label: 'Este mes',
    rango: () => {
      const hoy = new Date()
      return [new Date(hoy.getFullYear(), hoy.getMonth(), 1), hoy]
    },
  },
]

const FILTROS_ESTADO = [
  { valor: 'cerrados', label: 'Todos' },
  { valor: 'retirado', label: 'Retirados' },
  { valor: 'enviado', label: 'Enviados' },
  { valor: 'cancelado', label: 'Cancelados' },
]

function Tarjeta({ titulo, valor, destacado }) {
  return (
    <div className={`rounded-2xl p-5 ring-1 ${destacado ? 'bg-emerald-600 text-white ring-emerald-700' : 'bg-white ring-slate-200'}`}>
      <p className={`text-base font-semibold ${destacado ? 'text-emerald-100' : 'text-slate-500'}`}>{titulo}</p>
      <p className="mt-1 text-3xl font-black tabular-nums">{valor}</p>
    </div>
  )
}

export default function Historial({ localId, moneda, onReabrir }) {
  const [filtros, setFiltros] = useState({ desde: fechaISO(), hasta: fechaISO(), estado: 'cerrados' })
  const [pagina, setPagina] = useState(1)
  const [datos, setDatos] = useState({ results: [], count: 0, next: null, previous: null })
  const [resumen, setResumen] = useState(null)
  const [cargando, setCargando] = useState(true)
  const [error, setError] = useState(null)

  const cargar = useCallback(async () => {
    setCargando(true)
    setError(null)
    try {
      const [lista, res] = await Promise.all([
        obtenerHistorial(localId, { ...filtros, page: pagina }),
        obtenerResumen(localId, filtros),
      ])
      setDatos(lista)
      setResumen(res)
    } catch (e) {
      setError(mensajeDeError(e))
    } finally {
      setCargando(false)
    }
  }, [localId, filtros, pagina])

  useEffect(() => {
    cargar()
  }, [cargar])

  const cambiarFiltro = (cambios) => {
    setPagina(1)
    setFiltros((f) => ({ ...f, ...cambios }))
  }

  const rangoActivo = RANGOS.find((r) => {
    const [d, h] = r.rango().map(fechaISO)
    return d === filtros.desde && h === filtros.hasta
  })?.id

  const reabrir = async (pedido) => {
    await onReabrir(pedido)
    cargar()
  }

  return (
    <div className="space-y-6">
      {/* Filtros */}
      <section className="flex flex-col gap-4 rounded-2xl bg-white p-4 ring-1 ring-slate-200 lg:flex-row lg:flex-wrap lg:items-end">
        <div className="flex flex-wrap gap-2">
          {RANGOS.map((r) => (
            <button
              key={r.id}
              onClick={() => {
                const [desde, hasta] = r.rango().map(fechaISO)
                cambiarFiltro({ desde, hasta })
              }}
              className={`h-12 rounded-xl px-4 text-lg font-bold ring-1 ${
                rangoActivo === r.id ? 'bg-slate-900 text-white ring-slate-900' : 'bg-white ring-slate-300 hover:bg-slate-100'
              }`}
            >
              {r.label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap gap-3">
          <label className="flex flex-col text-sm font-semibold text-slate-500">
            Desde
            <input
              type="date"
              value={filtros.desde}
              max={filtros.hasta}
              onChange={(e) => e.target.value && cambiarFiltro({ desde: e.target.value })}
              className="mt-1 h-12 rounded-xl border-2 border-slate-300 px-3 text-lg text-slate-900"
            />
          </label>
          <label className="flex flex-col text-sm font-semibold text-slate-500">
            Hasta
            <input
              type="date"
              value={filtros.hasta}
              min={filtros.desde}
              onChange={(e) => e.target.value && cambiarFiltro({ hasta: e.target.value })}
              className="mt-1 h-12 rounded-xl border-2 border-slate-300 px-3 text-lg text-slate-900"
            />
          </label>
          <label className="flex flex-col text-sm font-semibold text-slate-500">
            Estado
            <select
              value={filtros.estado}
              onChange={(e) => cambiarFiltro({ estado: e.target.value })}
              className="mt-1 h-12 rounded-xl border-2 border-slate-300 bg-white px-3 text-lg text-slate-900"
            >
              {FILTROS_ESTADO.map((f) => (
                <option key={f.valor} value={f.valor}>
                  {f.label}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>

      {/* Resumen */}
      {resumen && (
        <section className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Tarjeta titulo="Total vendido" valor={formatearPrecio(resumen.total_vendido, moneda)} destacado />
          <Tarjeta titulo="Pedidos vendidos" valor={resumen.pedidos_vendidos} />
          <Tarjeta titulo="Ticket promedio" valor={formatearPrecio(resumen.ticket_promedio, moneda)} />
          <Tarjeta titulo="Cancelados" valor={resumen.por_estado.cancelado} />
        </section>
      )}

      {error && <p className="rounded-2xl bg-rose-100 px-5 py-4 text-lg font-semibold text-rose-800">⚠️ {error}</p>}

      {/* Tabla */}
      <section className="overflow-hidden rounded-2xl bg-white ring-1 ring-slate-200">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[64rem] text-left text-lg">
            <thead className="bg-slate-50 text-sm font-bold uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-3">N°</th>
                <th className="px-4 py-3">Fecha</th>
                <th className="px-4 py-3">Cliente</th>
                <th className="px-4 py-3">Productos</th>
                <th className="px-4 py-3">Entrega</th>
                <th className="px-4 py-3">Pago</th>
                <th className="px-4 py-3">Estado</th>
                <th className="px-4 py-3 text-right">Total</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {datos.results.map((p) => (
                <tr key={p.id} className={p.estado === 'cancelado' ? 'text-slate-400' : ''}>
                  <td className="px-4 py-3 font-black tabular-nums">#{p.numero}</td>
                  <td className="whitespace-nowrap px-4 py-3 tabular-nums">{fechaHora(p.creado)}</td>
                  <td className="px-4 py-3 font-semibold">{nombreCliente(p.cliente)}</td>
                  <td className="px-4 py-3 text-base">
                    {p.items.map((i) => `${i.cantidad}× ${i.nombre_producto}`).join(', ')}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">{p.tipo_entrega === 'delivery' ? '🛵 Delivery' : '🏪 Retiro'}</td>
                  <td className="whitespace-nowrap px-4 py-3">
                    {PAGOS[p.metodo_pago] ? `${PAGOS[p.metodo_pago].icono} ${PAGOS[p.metodo_pago].label}` : '—'}
                  </td>
                  <td className="px-4 py-3">
                    <span className={`rounded-full px-3 py-1 text-sm font-bold ring-1 ${ESTADOS[p.estado]?.clase}`}>
                      {ESTADOS[p.estado]?.label ?? p.estado}
                    </span>
                  </td>
                  <td
                    className={`whitespace-nowrap px-4 py-3 text-right font-black tabular-nums ${
                      p.estado === 'cancelado' ? 'line-through' : ''
                    }`}
                  >
                    {formatearPrecio(p.total, moneda)}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <button
                      onClick={() => reabrir(p)}
                      className="whitespace-nowrap rounded-lg px-3 py-1.5 text-sm font-semibold text-slate-500 ring-1 ring-slate-300 hover:bg-slate-100"
                      title="Volver a pendientes"
                    >
                      ↩ Reabrir
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {!cargando && datos.results.length === 0 && (
          <p className="px-6 py-16 text-center text-xl text-slate-400">No hay pedidos cerrados en este período.</p>
        )}
        {cargando && <p className="px-6 py-6 text-center text-lg text-slate-400">Cargando…</p>}

        {(datos.next || datos.previous) && (
          <div className="flex items-center justify-between border-t border-slate-100 px-4 py-3">
            <button
              disabled={!datos.previous}
              onClick={() => setPagina((p) => p - 1)}
              className="h-11 rounded-xl px-4 text-lg font-bold ring-1 ring-slate-300 disabled:opacity-40"
            >
              ← Anterior
            </button>
            <span className="text-slate-500">
              Página {pagina} · {datos.count} pedidos
            </span>
            <button
              disabled={!datos.next}
              onClick={() => setPagina((p) => p + 1)}
              className="h-11 rounded-xl px-4 text-lg font-bold ring-1 ring-slate-300 disabled:opacity-40"
            >
              Siguiente →
            </button>
          </div>
        )}
      </section>
    </div>
  )
}
