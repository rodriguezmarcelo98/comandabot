import { useCallback, useEffect, useRef, useState } from 'react'
import { obtenerAtencionPendiente } from '../api'

const INTERVALO_MS = 10_000

/**
 * Polling de chats que necesitan a una persona.
 * Llama a `onNuevo()` (campana) cuando aparece un aviso nuevo o llegan mensajes
 * nuevos a un chat que está atendiendo una persona.
 */
export function useAtencion(localId, { onNuevo } = {}) {
  const [pendientes, setPendientes] = useState([])
  const previo = useRef(null) // { id: no_leidos } de la consulta anterior
  const onNuevoRef = useRef(onNuevo)
  const consultarRef = useRef(() => {})

  useEffect(() => {
    onNuevoRef.current = onNuevo
  }, [onNuevo])

  useEffect(() => {
    if (!localId) return
    let cancelado = false
    previo.current = null
    setPendientes([])

    const consultar = async () => {
      try {
        const data = await obtenerAtencionPendiente(localId)
        if (cancelado) return
        const actual = Object.fromEntries(data.map((c) => [c.id, c.no_leidos]))
        if (previo.current) {
          const hayNovedad = data.some((c) => !(c.id in previo.current) || c.no_leidos > previo.current[c.id])
          if (hayNovedad) onNuevoRef.current?.()
        }
        previo.current = actual
        setPendientes(data)
      } catch {
        /* el estado de conexión ya lo muestra el polling de pedidos */
      }
    }

    consultarRef.current = consultar
    consultar()
    const t = setInterval(consultar, INTERVALO_MS)
    return () => {
      cancelado = true
      clearInterval(t)
    }
  }, [localId])

  // Estable entre renders: los componentes que la reciben la usan en dependencias de efectos
  const refrescar = useCallback(() => consultarRef.current(), [])

  return { pendientes, refrescar }
}
