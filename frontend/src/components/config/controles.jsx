/** Controles de formulario de Configuración: grandes y claros, como el resto del panel. */

export function Seccion({ titulo, descripcion, children }) {
  return (
    <section className="space-y-5 rounded-2xl bg-white p-5 ring-1 ring-slate-200 lg:p-6">
      <header>
        <h3 className="text-xl font-black">{titulo}</h3>
        {descripcion && <p className="mt-1 text-base text-slate-500">{descripcion}</p>}
      </header>
      {children}
    </section>
  )
}

export function Interruptor({ activo, onChange, etiqueta, descripcion, disabled }) {
  return (
    <label className={`flex items-start justify-between gap-4 ${disabled ? 'opacity-50' : 'cursor-pointer'}`}>
      <span>
        <span className="block text-lg font-bold">{etiqueta}</span>
        {descripcion && <span className="block text-sm text-slate-500">{descripcion}</span>}
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={activo}
        disabled={disabled}
        onClick={() => onChange(!activo)}
        className={`relative h-9 w-16 shrink-0 rounded-full transition ${activo ? 'bg-emerald-600' : 'bg-slate-300'}`}
      >
        <span
          className={`absolute top-1 size-7 rounded-full bg-white shadow transition-all ${activo ? 'left-8' : 'left-1'}`}
        />
      </button>
    </label>
  )
}

export function Campo({ etiqueta, ayuda, error, children }) {
  return (
    <label className="block">
      <span className="text-base font-bold">{etiqueta}</span>
      <div className="mt-1.5">{children}</div>
      {ayuda && !error && <span className="mt-1 block text-sm text-slate-500">{ayuda}</span>}
      {error && <span className="mt-1 block text-sm font-semibold text-rose-700">{error}</span>}
    </label>
  )
}

export const claseInput =
  'block w-full rounded-xl border-2 border-slate-300 bg-white px-3 py-2.5 text-lg focus:border-slate-900 focus:outline-none disabled:bg-slate-100'

export function Texto(props) {
  return <input type="text" {...props} className={`${claseInput} ${props.className ?? ''}`} />
}

export function Monto({ value, onChange, ...props }) {
  return (
    <div className="relative">
      <span className="pointer-events-none absolute inset-y-0 left-3 flex items-center text-lg text-slate-400">$</span>
      <input
        type="number"
        min="0"
        step="1"
        inputMode="numeric"
        value={value === null || value === undefined || value === '' ? '' : Number(value)}
        onChange={(e) => onChange(e.target.value)}
        {...props}
        className={`${claseInput} pl-7`}
      />
    </div>
  )
}

export function AreaTexto(props) {
  return <textarea rows={4} {...props} className={`${claseInput} resize-y leading-snug ${props.className ?? ''}`} />
}
