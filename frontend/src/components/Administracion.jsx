/**
 * Administración (solo superusuarios): métricas internas de ComandaBot por local.
 * Datos: GET /api/admin/resumen/?mes=AAAA-MM (comandas/administracion.py). Los locales no ven esto.
 */
import { useEffect, useMemo, useState } from 'react'
import { mensajeDeError, obtenerResumenAdmin } from '../api'

const fmt = (n) => (n ?? 0).toLocaleString('es-CL')
// Sin decimales desde $100; bajo eso, uno (con pocos mensajes el costo de la IA son pocos pesos)
// Con la moneda explícita: "$2,3" a secas se confunde con dólares
const pesos = (n, moneda = 'CLP') => `$${(n ?? 0).toLocaleString('es-CL', { maximumFractionDigits: n >= 100 ? 0 : 1 })} ${moneda}`
// Mes en hora local (toISOString usa UTC y de noche, en Chile, ya sería el mes siguiente)
const mesActual = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`
}

const COLUMNAS = [
  { id: 'nombre', titulo: 'Local', texto: true },
  { id: 'plan', titulo: 'Plan', texto: true },
  { id: 'uso_pct', titulo: 'Uso del ciclo' },
  { id: 'dias_para_renovar', titulo: 'Renueva' },
  { id: 'dias_pago', titulo: 'Pagado hasta' },
  { id: 'costo_ia_clp', titulo: 'Costo IA' },
  { id: 'respuestas_api', titulo: 'Resp. por API (Meta)' },
  { id: 'no_entregados', titulo: 'No entregados' },
  { id: 'pedidos', titulo: 'Pedidos' },
  { id: 'ventas', titulo: 'Ventas' },
]

function Tarjeta({ titulo, valor, detalle, alerta }) {
  return (
    <div className={`rounded-2xl bg-white px-5 py-4 ring-1 ${alerta ? 'ring-amber-300' : 'ring-slate-200'}`}>
      <p className="text-sm font-bold text-slate-500">{titulo}</p>
      <p className={`text-3xl font-black tabular-nums ${alerta ? 'text-amber-700' : ''}`}>{valor}</p>
      {detalle && <p className="text-sm text-slate-500">{detalle}</p>}
    </div>
  )
}

function colorUso(pct) {
  if (pct >= 100) return { barra: 'bg-rose-500', texto: 'text-rose-700' }
  if (pct >= 80) return { barra: 'bg-amber-500', texto: 'text-amber-700' }
  return { barra: 'bg-emerald-500', texto: 'text-slate-700' }
}

const fechaCorta = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString('es-CL', { day: 'numeric', month: 'short' })

// El mes calendario es también el ciclo de Google (prepago; sus límites de gasto se reinician el día 1)
const MODOS = [
  { id: 'mes', label: 'Mes calendario' },
  { id: 'rango', label: 'Fechas' },
]

export default function Administracion({ onAbrirLocal }) {
  // Período para costos y actividad. El uso del plan va aparte: por el ciclo de cada local
  const [modo, setModo] = useState('mes')
  const [mes, setMes] = useState(mesActual)
  const [rango, setRango] = useState({ desde: '', hasta: '' })
  const [datos, setDatos] = useState(null)
  const [error, setError] = useState(null)
  const [orden, setOrden] = useState({ col: 'costo_ia_clp', desc: true })

  const periodo = useMemo(
    () => (modo === 'rango' && rango.desde && rango.hasta ? rango : { mes }),
    [modo, mes, rango]
  )

  useEffect(() => {
    let vigente = true
    setError(null)
    obtenerResumenAdmin(periodo)
      .then((d) => vigente && setDatos(d))
      .catch((e) => vigente && setError(mensajeDeError(e)))
    return () => {
      vigente = false
    }
  }, [periodo])

  const filas = useMemo(() => {
    if (!datos) return []
    const col = COLUMNAS.find((c) => c.id === orden.col)
    const valor = (f) => (orden.col === 'plan' ? f.tope_plan : f[orden.col] ?? 99999)
    return [...datos.locales].sort((a, b) => {
      const r = col.texto && orden.col !== 'plan' ? String(valor(a)).localeCompare(String(valor(b)), 'es') : valor(a) - valor(b)
      return orden.desc ? -r : r
    })
  }, [datos, orden])

  const ordenarPor = (col) => setOrden((o) => ({ col, desc: o.col === col ? !o.desc : !COLUMNAS.find((c) => c.id === col).texto }))

  const t = datos?.totales
  const sinPrecio = datos?.locales.flatMap((f) => f.modelos_sin_precio) ?? []

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex rounded-xl bg-white p-1 ring-1 ring-slate-200" role="group" aria-label="Período">
            {MODOS.map((m) => (
              <button
                key={m.id}
                onClick={() => setModo(m.id)}
                className={`rounded-lg px-3 py-1.5 font-bold ${modo === m.id ? 'bg-slate-900 text-white' : 'text-slate-600 hover:bg-slate-100'}`}
              >
                {m.label}
              </button>
            ))}
          </div>
          {modo === 'mes' && (
            <input
              type="month"
              aria-label="Mes"
              value={mes}
              max={mesActual()}
              onChange={(e) => e.target.value && setMes(e.target.value)}
              className="h-11 rounded-xl border-2 border-slate-200 px-3 text-lg focus:border-slate-900 focus:outline-none"
            />
          )}
          {modo === 'rango' &&
            ['desde', 'hasta'].map((campo) => (
              <label key={campo} className="flex items-center gap-2 font-bold text-slate-600">
                {campo === 'desde' ? 'Desde' : 'Hasta'}
                <input
                  type="date"
                  value={rango[campo]}
                  onChange={(e) => setRango((r) => ({ ...r, [campo]: e.target.value }))}
                  className="h-11 rounded-xl border-2 border-slate-200 px-3 text-lg font-normal text-slate-900 focus:border-slate-900 focus:outline-none"
                />
              </label>
            ))}
        </div>
        <p className="text-sm text-slate-500">
          {datos && `Mostrando del ${fechaCorta(datos.desde)} al ${fechaCorta(datos.hasta)}. `}
          {modo === 'rango' && !(rango.desde && rango.hasta) && 'Elige ambas fechas para ver ese período. '}
          El uso del plan va por el ciclo de cada local. Solo lo ves tú (superusuario); costos con dólar a ${fmt(datos?.dolar_clp)}.
        </p>
      </div>

      {error && <p className="rounded-xl bg-rose-100 px-4 py-3 font-semibold text-rose-800">⚠️ {error}</p>}

      {t && (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          <Tarjeta
            titulo="Locales activos"
            valor={fmt(t.locales_activos)}
            detalle={
              t.cerca_del_tope + t.sobre_el_tope > 0
                ? `${t.cerca_del_tope} cerca del tope · ${t.sobre_el_tope} sobre el tope`
                : 'Ninguno cerca del tope de su plan'
            }
            alerta={t.cerca_del_tope + t.sobre_el_tope > 0}
          />
          <Tarjeta
            titulo="Pagos"
            valor={t.pagos_vencidos > 0 ? `${t.pagos_vencidos} vencido${t.pagos_vencidos === 1 ? '' : 's'}` : 'Al día'}
            detalle={t.sin_fecha_de_pago > 0 ? `${t.sin_fecha_de_pago} local(es) sin fecha de pago` : 'Todos con fecha de pago'}
            alerta={t.pagos_vencidos > 0}
          />
          <Tarjeta titulo="Mensajes atendidos por el bot" valor={fmt(t.mensajes_bot)} detalle={`${fmt(t.pedidos)} pedidos en el período`} />
          <Tarjeta
            titulo="Costo de Gemini"
            valor={pesos(t.costo_ia_clp)}
            detalle={
              t.costo_ia_por_mensaje_clp != null
                ? `${fmt(t.consultas_ia)} consultas · ~$${t.costo_ia_por_mensaje_clp.toLocaleString('es-CL')} CLP cada una${
                    t.costo_ia_por_pedido_clp != null ? ` · ~$${t.costo_ia_por_pedido_clp.toLocaleString('es-CL')} CLP por pedido` : ''
                  }`
                : 'Sin consultas en el período'
            }
          />
          <Tarjeta
            titulo="No entregados por Meta"
            valor={fmt(t.no_entregados)}
            detalle={`${fmt(t.respuestas_api)} respuestas enviadas por la API`}
            alerta={t.no_entregados > 0}
          />
        </div>
      )}

      {t?.renuevan_pronto.length > 0 && (
        <p className="rounded-xl bg-sky-50 px-4 py-3 text-sky-900 ring-1 ring-sky-200">
          <b>Se renuevan en los próximos 7 días</b> (para cobrarles):{' '}
          {t.renuevan_pronto.map((r, i) => (
            <span key={r.id}>
              {i > 0 && ' · '}
              {r.nombre} ({fechaCorta(r.renovacion)})
            </span>
          ))}
        </p>
      )}

      {sinPrecio.length > 0 && (
        <p className="rounded-xl bg-amber-50 px-4 py-3 text-amber-900 ring-1 ring-amber-200">
          Hay consultas con un modelo sin precio cargado ({[...new Set(sinPrecio)].join(', ')}): no suman al costo. Agrégalo en
          GEMINI_PRECIOS_USD (settings.py).
        </p>
      )}

      {datos && (
        <div className="overflow-x-auto rounded-2xl bg-white ring-1 ring-slate-200">
          <table className="w-full min-w-[56rem] text-left">
            <thead className="border-b border-slate-200 text-sm text-slate-500">
              <tr>
                {COLUMNAS.map((c) => (
                  <th key={c.id} className="px-4 py-3" aria-sort={orden.col === c.id ? (orden.desc ? 'descending' : 'ascending') : 'none'}>
                    <button onClick={() => ordenarPor(c.id)} className="font-bold hover:text-slate-900">
                      {c.titulo} {orden.col === c.id ? (orden.desc ? '↓' : '↑') : ''}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 tabular-nums">
              {filas.map((f) => {
                const c = colorUso(f.uso_pct)
                return (
                  <tr key={f.id} className={f.activo ? '' : 'text-slate-400'}>
                    <td className="px-4 py-3">
                      <button onClick={() => onAbrirLocal(f.id)} className="text-left font-bold hover:underline" title="Abrir el panel de este local">
                        {f.nombre}
                      </button>
                      {!f.activo && <span className="ml-2 text-xs">(inactivo)</span>}
                    </td>
                    <td className="px-4 py-3">{f.plan_nombre}</td>
                    <td className="px-4 py-3">
                      <span className={`whitespace-nowrap font-bold ${c.texto}`} title={`Ciclo desde el ${fechaCorta(f.ciclo_desde)}`}>
                        {fmt(f.mensajes_bot_ciclo)} / {fmt(f.tope_plan)} · {f.uso_pct}%
                      </span>
                      <span className="mt-1 block h-1.5 w-32 overflow-hidden rounded-full bg-slate-200">
                        <span className={`block h-full ${c.barra}`} style={{ width: `${Math.min(f.uso_pct, 100)}%` }} />
                      </span>
                    </td>
                    <td className={`whitespace-nowrap px-4 py-3 ${f.activo && f.dias_para_renovar <= 7 ? 'font-bold text-amber-700' : ''}`}>
                      {fechaCorta(f.renovacion)}
                      <span className="block text-xs font-normal text-slate-400">
                        {f.dias_para_renovar === 0 ? 'hoy' : f.dias_para_renovar === 1 ? 'mañana' : `en ${f.dias_para_renovar} días`}
                      </span>
                    </td>
                    <td className={`whitespace-nowrap px-4 py-3 ${f.activo && f.pago_vencido ? 'font-bold text-rose-700' : ''}`}>
                      {f.pagado_hasta ? fechaCorta(f.pagado_hasta) : 'Sin fecha'}
                      {f.pagado_hasta && (
                        <span className="block text-xs font-normal text-slate-400">
                          {f.dias_pago < 0 ? `vencido hace ${-f.dias_pago} día${f.dias_pago === -1 ? '' : 's'}` : f.dias_pago === 0 ? 'vence hoy' : `en ${f.dias_pago} días`}
                        </span>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-bold">
                      {pesos(f.costo_ia_clp)}
                      <span className="block text-xs font-normal text-slate-400">
                        {fmt(f.consultas_ia)} consulta{f.consultas_ia === 1 ? '' : 's'}
                        {f.costo_ia_por_pedido_clp != null && ` · ~$${f.costo_ia_por_pedido_clp.toLocaleString('es-CL')} por pedido`}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3" title={`Bot:${fmt(f.respuestas_bot)} · Panel: ${fmt(f.respuestas_panel)} · Teléfono (no cuenta): ${fmt(f.respuestas_telefono)}`}>
                      {fmt(f.respuestas_api)} <span className="text-slate-400">/ 1.000</span>
                    </td>
                    <td className={`px-4 py-3 ${f.no_entregados > 0 ? 'font-bold text-rose-700' : ''}`}>{fmt(f.no_entregados)}</td>
                    <td className="px-4 py-3">{fmt(f.pedidos)}</td>
                    <td className="whitespace-nowrap px-4 py-3">{pesos(f.ventas, f.moneda)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
