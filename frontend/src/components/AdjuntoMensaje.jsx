import { useEffect, useState } from 'react'
import { obtenerArchivoMensaje } from '../api'

const ETIQUETAS = { audio: '▶ Escuchar audio', imagen: '🖼 Ver imagen', documento: '📄 Abrir documento' }

/**
 * Audio/imagen/PDF de un mensaje. Se descarga recién al pedirlo (con el token,
 * por eso como Blob) para no bajar todos los archivos al abrir un chat.
 */
export default function AdjuntoMensaje({ mensaje }) {
  const [url, setUrl] = useState(null)
  const [cargando, setCargando] = useState(false)
  const [error, setError] = useState(false)

  useEffect(() => () => url && URL.revokeObjectURL(url), [url])

  const cargar = async () => {
    setCargando(true)
    setError(false)
    try {
      const blob = await obtenerArchivoMensaje(mensaje.id)
      const objectUrl = URL.createObjectURL(blob)
      if (mensaje.tipo === 'documento') window.open(objectUrl, '_blank')
      setUrl(objectUrl)
    } catch {
      setError(true)
    } finally {
      setCargando(false)
    }
  }

  if (url && mensaje.tipo === 'audio') return <audio controls autoPlay src={url} className="mt-2 w-64 max-w-full" />
  if (url && mensaje.tipo === 'imagen') {
    return (
      <a href={url} target="_blank" rel="noreferrer">
        <img src={url} alt="Imagen enviada por el cliente" className="mt-2 max-h-64 rounded-lg" />
      </a>
    )
  }
  return (
    <button
      onClick={url ? () => window.open(url, '_blank') : cargar}
      disabled={cargando}
      className="mt-2 rounded-lg bg-white/70 px-3 py-1.5 text-sm font-bold ring-1 ring-slate-300 hover:bg-white disabled:opacity-60"
    >
      {cargando ? 'Cargando…' : error ? 'No se pudo cargar · reintentar' : ETIQUETAS[mensaje.tipo]}
    </button>
  )
}
