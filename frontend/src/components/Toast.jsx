import { useEffect } from 'react'

/** Aviso flotante con acción opcional (p. ej. "Deshacer"). Se cierra solo. */
export default function Toast({ toast, onCerrar }) {
  useEffect(() => {
    if (!toast) return
    const t = setTimeout(onCerrar, toast.duracion ?? 6000)
    return () => clearTimeout(t)
  }, [toast, onCerrar])

  if (!toast) return null
  const esError = toast.tipo === 'error'

  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-4 z-50 flex justify-center px-4">
      <div
        role="status"
        className={`pointer-events-auto flex w-full max-w-xl items-center gap-4 rounded-2xl px-5 py-4 text-lg font-semibold text-white shadow-2xl ${
          esError ? 'bg-rose-700' : 'bg-slate-900'
        }`}
      >
        <span className="flex-1">{toast.mensaje}</span>
        {toast.accion && (
          <button
            onClick={() => {
              toast.accion.fn()
              onCerrar()
            }}
            className="rounded-xl bg-amber-400 px-5 py-2.5 font-black text-slate-900 hover:bg-amber-300"
          >
            {toast.accion.label}
          </button>
        )}
        <button onClick={onCerrar} className="text-2xl leading-none text-white/60 hover:text-white" aria-label="Cerrar">
          ×
        </button>
      </div>
    </div>
  )
}
