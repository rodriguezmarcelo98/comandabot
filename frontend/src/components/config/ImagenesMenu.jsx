import { useCallback, useEffect, useState } from 'react'
import {
  actualizarLocal,
  eliminarImagenMenu,
  mensajeDeError,
  obtenerArchivoImagenMenu,
  obtenerImagenesMenu,
  obtenerLocal,
  subirImagenMenu,
} from '../../api'
import { Seccion } from './controles'

const OPCIONES = [
  { valor: 'texto', label: '📝 Lista de texto', ayuda: 'Generada desde tus productos, con precios siempre al día.' },
  { valor: 'imagenes', label: '🖼️ Imágenes', ayuda: 'Tus fotos de la carta, más envío y horario en texto.' },
  { valor: 'ambos', label: '🖼️ + 📝 Ambos', ayuda: 'Las fotos y además la lista de texto.' },
]

function Miniatura({ imagen, onEliminar }) {
  const [url, setUrl] = useState(null)
  const [confirmando, setConfirmando] = useState(false)

  useEffect(() => {
    let objectUrl
    obtenerArchivoImagenMenu(imagen.id).then((blob) => {
      objectUrl = URL.createObjectURL(blob)
      setUrl(objectUrl)
    })
    return () => objectUrl && URL.revokeObjectURL(objectUrl)
  }, [imagen.id])

  return (
    <figure className="overflow-hidden rounded-xl bg-slate-100 ring-1 ring-slate-200">
      <div className="flex h-48 items-center justify-center">
        {url ? <img src={url} alt="Imagen del menú" className="h-full w-full object-contain" /> : <span className="text-slate-400">…</span>}
      </div>
      <figcaption className="flex justify-end gap-2 bg-white p-2">
        {confirmando ? (
          <>
            <button onClick={() => onEliminar(imagen)} className="rounded-lg bg-rose-600 px-3 py-1.5 text-sm font-bold text-white">
              Eliminar
            </button>
            <button onClick={() => setConfirmando(false)} className="rounded-lg px-3 py-1.5 text-sm font-bold ring-1 ring-slate-300">
              No
            </button>
          </>
        ) : (
          <button onClick={() => setConfirmando(true)} className="rounded-lg px-3 py-1.5 text-sm font-bold text-rose-700 ring-1 ring-slate-300">
            🗑 Quitar
          </button>
        )}
      </figcaption>
    </figure>
  )
}

/** Fotos de la carta que el bot manda por WhatsApp cuando el cliente pide el menú. */
export default function ImagenesMenu({ localId, onAviso }) {
  const [imagenes, setImagenes] = useState([])
  const [envio, setEnvio] = useState(null)
  const [subiendo, setSubiendo] = useState(false)

  const cargar = useCallback(async () => {
    const [lista, local] = await Promise.all([obtenerImagenesMenu(localId), obtenerLocal(localId)])
    setImagenes(lista)
    setEnvio(local.envio_menu)
  }, [localId])

  useEffect(() => {
    cargar().catch((e) => onAviso(mensajeDeError(e), 'error'))
  }, [cargar, onAviso])

  const subir = async (archivos) => {
    setSubiendo(true)
    try {
      for (const a of archivos) {
        const nueva = await subirImagenMenu(localId, a)
        setImagenes((prev) => [...prev, nueva])
      }
      onAviso('Imagen agregada ✓')
    } catch (e) {
      onAviso(mensajeDeError(e), 'error')
    } finally {
      setSubiendo(false)
    }
  }

  const eliminar = async (imagen) => {
    try {
      await eliminarImagenMenu(imagen.id)
      setImagenes((prev) => prev.filter((i) => i.id !== imagen.id))
    } catch (e) {
      onAviso(mensajeDeError(e), 'error')
    }
  }

  const cambiarEnvio = async (valor) => {
    const anterior = envio
    setEnvio(valor)
    try {
      await actualizarLocal(localId, { envio_menu: valor })
      onAviso('Guardado ✓')
    } catch (e) {
      setEnvio(anterior)
      onAviso(mensajeDeError(e), 'error')
    }
  }

  return (
    <Seccion
      titulo="🖼️ Imágenes del menú para tus clientes"
      descripcion="Si tienes tu carta diseñada, el bot puede enviarla como imagen cuando te pidan el menú. Los totales se siguen calculando con los precios de tus productos."
    >
      <div>
        <p className="mb-2 text-base font-bold">Cuando un cliente pide el menú, enviar:</p>
        <div className="grid gap-2 md:grid-cols-3">
          {OPCIONES.map((o) => {
            const sinImagenes = o.valor !== 'texto' && imagenes.length === 0
            return (
              <button
                key={o.valor}
                type="button"
                disabled={sinImagenes}
                onClick={() => cambiarEnvio(o.valor)}
                className={`rounded-xl p-3 text-left ring-2 transition disabled:opacity-40 ${
                  envio === o.valor ? 'bg-emerald-50 ring-emerald-500' : 'ring-slate-200 hover:ring-slate-400'
                }`}
              >
                <span className="block text-lg font-bold">{o.label}</span>
                <span className="block text-sm text-slate-500">{sinImagenes ? 'Primero sube una imagen' : o.ayuda}</span>
              </button>
            )
          })}
        </div>
        {envio !== 'texto' && imagenes.length === 0 && (
          <p className="mt-2 text-sm font-semibold text-amber-800">Sin imágenes cargadas, el bot envía la lista de texto.</p>
        )}
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {imagenes.map((img) => (
          <Miniatura key={img.id} imagen={img} onEliminar={eliminar} />
        ))}
        <label className="relative flex h-60 cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-4 border-dashed border-slate-300 text-center hover:border-slate-500 hover:bg-slate-50">
          <span className="text-3xl">{subiendo ? '⏳' : '＋'}</span>
          <span className="font-bold">{subiendo ? 'Subiendo…' : 'Agregar imagen'}</span>
          <span className="px-3 text-sm text-slate-500">JPG o PNG, hasta 5 MB</span>
          <input
            type="file"
            accept="image/jpeg,image/png"
            multiple
            disabled={subiendo}
            className="sr-only"
            onChange={(e) => {
              subir([...e.target.files])
              e.target.value = ''
            }}
          />
        </label>
      </div>
    </Seccion>
  )
}
