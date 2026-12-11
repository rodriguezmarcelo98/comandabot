import { useCallback, useEffect, useRef, useState } from 'react'
import { mensajeDeError, obtenerPedidosActivos } from '../api'

export const INTERVALO_POLLING_MS = 10_000
const DURACION_DESTACADO_MS = 10_000

/**
 * Polling de pedidos pendientes del local.
 *
 * Cada 10 s pide GET /api/ordenes/?estado=activos. Si aparece un ID que nunca vimos,
 * llama a `onNuevos(ids)` (para la campana) y lo marca como destacado unos segundos.
 * Se compara por ID y no por cantidad: si se cierra uno y entra otro en el mismo
 * intervalo, la cantidad no cambia pero igual hay un pedido nuevo.
 */
export function usePedidosActivos(localId, { onNuevos } = {}) {
  const [pedidos, setPedidos] = useState([])
  const [cargando, setCargando] = useState(true)
  const [error, setError] = useState(null)
  const [ultimaActualizacion, setUltimaActualizacion] = useState(null)
  const [destacados, setDestacados] = useState(() => new Set())

  const vistos = useRef(null) // null = todavía no hubo primera carga (no hacer sonar lo que ya estaba)
  const onNuevosRef = useRef(onNuevos)
  const consultarRef = useRef(() => {})

  useEffect(() => {
    onNuevosRef.current = onNuevos
  }, [onNuevos])

  useEffect(() => {
    if (!localId) return
    let cancelado = false
    let enCurso = false
    vistos.current = null
    setPedidos([])
    setCargando(true)
    setError(null)

    const consultar = async () => {
      if (enCurso) return // si el servidor tarda, no apilar requests
      enCurso = true
      try {
        const data = await obtenerPedidosActivos(localId)
        if (cancelado) return

        const ids = data.map((p) => p.id)
        if (vistos.current) {
          const llegados = ids.filter((id) => !vistos.current.has(id))
          if (llegados.length) {
            onNuevosRef.current?.(llegados)
            setDestacados((prev) => new Set([...prev, ...llegados]))
            setTimeout(() => {
              setDestacados((prev) => {
                const sig = new Set(prev)
                llegados.forEach((id) => sig.delete(id))
                return sig
              })
            }, DURACION_DESTACADO_MS)
          }
        }
        vistos.current = new Set([...(vistos.current ?? []), ...ids])

        setPedidos(data)
        setError(null)
        setUltimaActualizacion(new Date())
      } catch (e) {
        if (!cancelado) setError(mensajeDeError(e))
      } finally {
        enCurso = false
        if (!cancelado) setCargando(false)
      }
    }

    consultarRef.current = consultar
    consultar()
    const intervalo = setInterval(consultar, INTERVALO_POLLING_MS)
    return () => {
      cancelado = true
      clearInterval(intervalo)
    }
  }, [localId])

  /** Saca un pedido de la vista al instante (antes de que responda la API). */
  const quitar = useCallback((id) => setPedidos((prev) => prev.filter((p) => p.id !== id)), [])

  /** Fuerza una consulta inmediata (p. ej. después de deshacer un cierre). */
  const refrescar = useCallback(() => consultarRef.current(), [])

  /** Un pedido reabierto no es "nuevo": no debe hacer sonar la campana. */
  const marcarVisto = useCallback((id) => vistos.current?.add(id), [])

  return { pedidos, cargando, error, ultimaActualizacion, destacados, quitar, refrescar, marcarVisto }
}
