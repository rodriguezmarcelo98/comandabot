import { useEffect, useState } from 'react'
import { mensajeDeError, obtenerArchivoComprobante } from '../api'
import { fechaHora, formatearPrecio } from '../utils'

/** Modal con la imagen/PDF del comprobante y los datos que leyó la IA. */
export default function VisorComprobante({ comprobante, pedido, moneda, onCerrar }) {
  const [url, setUrl] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let objectUrl
    obtenerArchivoComprobante(comprobante.id)
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob)
        setUrl(objectUrl)
      })
      .catch((e) => setError(mensajeDeError(e)))
    return () => objectUrl && URL.revokeObjectURL(objectUrl)
  }, [comprobante.id])

  useEffect(() => {
    const alPresionar = (e) => e.key === 'Escape' && onCerrar()
    window.addEventListener('keydown', alPresionar)
    return () => window.removeEventListener('keydown', alPresionar)
  }, [onCerrar])

  const esPdf = comprobante.mime_type === 'application/pdf'

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/70 p-4" onClick={onCerrar}>
      <div
        className="flex max-h-full w-full max-w-3xl flex-col overflow-hidden rounded-3xl bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label={`Comprobante del pedido #${pedido.numero}`}
      >
        <header className="flex items-center justify-between gap-4 border-b border-slate-200 px-6 py-4">
          <h3 className="text-2xl font-black">🧾 Comprobante · Pedido #{pedido.numero}</h3>
          <button onClick={onCerrar} className="text-3xl leading-none text-slate-400 hover:text-slate-900" aria-label="Cerrar">
            ×
          </button>
        </header>

        <div className="grid gap-x-6 gap-y-2 bg-slate-50 px-6 py-4 text-lg sm:grid-cols-2">
          <p>
            <span className="text-slate-500">Monto leído: </span>
            <b>{comprobante.monto_detectado ? formatearPrecio(comprobante.monto_detectado, moneda) : '—'}</b>
          </p>
          <p>
            <span className="text-slate-500">Total del pedido: </span>
            <b>{formatearPrecio(pedido.total, moneda)}</b>
          </p>
          {Number(pedido.abono) > 0 && (
            <p>
              <span className="text-slate-500">Abono pedido: </span>
              <b>{formatearPrecio(pedido.abono, moneda)}</b>
            </p>
          )}
          {comprobante.banco && (
            <p>
              <span className="text-slate-500">Banco: </span>
              {comprobante.banco}
            </p>
          )}
          {comprobante.fecha_detectada && (
            <p>
              <span className="text-slate-500">Fecha: </span>
              {comprobante.fecha_detectada}
            </p>
          )}
          {comprobante.destinatario && (
            <p className="sm:col-span-2">
              <span className="text-slate-500">Destinatario: </span>
              {comprobante.destinatario}
            </p>
          )}
          <p className="text-sm text-slate-500 sm:col-span-2">
            Recibido {fechaHora(comprobante.creado)}. La IA solo leyó la imagen: confirma el ingreso en tu cuenta bancaria.
          </p>
        </div>

        <div className="min-h-0 flex-1 overflow-auto bg-slate-200 p-4">
          {error && <p className="text-center text-lg text-rose-700">No se pudo cargar el archivo: {error}</p>}
          {!error && !url && <p className="text-center text-lg text-slate-500">Cargando…</p>}
          {url &&
            (esPdf ? (
              <iframe src={url} title="Comprobante PDF" className="h-[60vh] w-full rounded-xl bg-white" />
            ) : (
              <img src={url} alt="Comprobante de transferencia" className="mx-auto max-h-[60vh] rounded-xl shadow" />
            ))}
        </div>
      </div>
    </div>
  )
}
