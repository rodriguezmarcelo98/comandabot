import { useEffect, useState } from 'react'
import { hayConexion } from '../api'

/**
 * Franja arriba de todo cuando el servidor no responde (red caída o actualización de unos segundos).
 * Se quita sola en cuanto una consulta al servidor vuelve a funcionar (el panel consulta cada pocos segundos).
 */
export default function AvisoConexion() {
  const [estado, setEstado] = useState(() => (hayConexion() ? 'ok' : 'caida'))

  useEffect(() => {
    let temporizador
    const alCambiar = (e) => {
      clearTimeout(temporizador)
      if (e.detail.ok) {
        setEstado((anterior) => (anterior === 'caida' ? 'restablecida' : 'ok'))
        temporizador = setTimeout(() => setEstado('ok'), 3000)
      } else {
        setEstado('caida')
      }
    }
    window.addEventListener('comandabot:conexion', alCambiar)
    return () => {
      window.removeEventListener('comandabot:conexion', alCambiar)
      clearTimeout(temporizador)
    }
  }, [])

  if (estado === 'ok') return null
  const caida = estado === 'caida'

  return (
    <div
      role="status"
      aria-live="polite"
      className={`fixed inset-x-0 top-0 z-50 px-4 py-2 text-center text-base font-bold shadow-lg ${
        caida ? 'bg-amber-400 text-slate-900' : 'bg-emerald-600 text-white'
      }`}
    >
      {caida
        ? 'Sin conexión con el servidor. Si es una actualización, vuelve en unos segundos.'
        : 'Conexión restablecida'}
    </div>
  )
}
