/**
 * Contador del mes (arriba a la derecha): mensajes atendidos por el bot contra el tope del plan.
 * Al hacer clic se abre el detalle del plan (DetallePlan): quién respondió, Meta y cambio de plan.
 */
import { useCallback, useEffect, useState } from 'react'
import { obtenerUso } from '../api'
import DetallePlan from './DetallePlan'

const INTERVALO_MS = 60_000
const fmt = (n) => n.toLocaleString('es-CL')

function color(pct) {
  if (pct >= 100) return { barra: 'bg-rose-500', texto: 'text-rose-700' }
  if (pct >= 80) return { barra: 'bg-amber-500', texto: 'text-amber-700' }
  return { barra: 'bg-emerald-500', texto: 'text-slate-700' }
}

export default function ContadorUso({ localId, nombreLocal }) {
  const [uso, setUso] = useState(null)
  const [abierto, setAbierto] = useState(false)
  const cerrar = useCallback(() => setAbierto(false), [])

  useEffect(() => {
    let vigente = true
    const consultar = () =>
      obtenerUso(localId)
        .then((u) => vigente && setUso(u))
        .catch(() => {}) // el contador no es crítico: si falla, queda el último valor
    consultar()
    const t = setInterval(consultar, INTERVALO_MS)
    return () => {
      vigente = false
      clearInterval(t)
    }
  }, [localId])

  if (!uso) return null
  const pct = Math.round((uso.mensajes_bot / uso.tope_plan) * 100)
  const c = color(pct)
  // Compacto a propósito: cabe en la línea del título, así no cambia el alto del encabezado
  // (Chats calcula su alto con el del encabezado; si crece, aparece scroll en la página)
  return (
    <>
      <button
        type="button"
        onClick={() => setAbierto(true)}
        className="min-w-48 shrink-0 self-center rounded-xl xl:w-72 px-2 py-1 text-left hover:bg-white hover:ring-1 hover:ring-slate-200"
        title="Ver el detalle de tu plan"
      >
        <span className="flex items-center justify-between gap-2 whitespace-nowrap text-sm leading-5">
          <span className="rounded-full bg-slate-900 px-2.5 py-0.5 text-xs font-bold text-white">Plan {uso.plan_nombre} ›</span>
          <span className={`font-black ${c.texto}`}>
            {fmt(uso.mensajes_bot)} / {fmt(uso.tope_plan)} <span className="hidden font-semibold text-slate-400 xl:inline">mensajes</span>
          </span>
        </span>
        <span
          className="mt-1 block h-1.5 overflow-hidden rounded-full bg-slate-200"
          role="progressbar"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="Mensajes atendidos por el bot este mes"
        >
          <span className={`block h-full ${c.barra}`} style={{ width: `${Math.min(pct, 100)}%` }} />
        </span>
      </button>
      {abierto && <DetallePlan uso={uso} nombreLocal={nombreLocal} onCerrar={cerrar} />}
    </>
  )
}
