const DIAS = [
  ['lun', 'Lunes'],
  ['mar', 'Martes'],
  ['mie', 'Miércoles'],
  ['jue', 'Jueves'],
  ['vie', 'Viernes'],
  ['sab', 'Sábado'],
  ['dom', 'Domingo'],
]

const DIA_VACIO = { abierto: false, desde: '12:00', hasta: '23:00' }

/** Horario por día. Si el cierre es anterior a la apertura, cierra al día siguiente (ej. 19:00 a 02:00). */
export default function EditorHorario({ valor, onChange }) {
  const horario = valor ?? {}

  const cambiarDia = (dia, cambios) => onChange({ ...horario, [dia]: { ...DIA_VACIO, ...horario[dia], ...cambios } })

  const copiarATodos = (dia) => onChange(Object.fromEntries(DIAS.map(([d]) => [d, { ...horario[dia] }])))

  return (
    <div className="divide-y divide-slate-100 rounded-xl ring-1 ring-slate-200">
      {DIAS.map(([dia, nombre]) => {
        const d = { ...DIA_VACIO, ...horario[dia] }
        const cruzaMedianoche = d.abierto && d.hasta <= d.desde
        return (
          <div key={dia} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
            <label className="flex w-36 cursor-pointer items-center gap-3">
              <input
                type="checkbox"
                checked={d.abierto}
                onChange={(e) => cambiarDia(dia, { abierto: e.target.checked })}
                className="size-6 accent-emerald-600"
              />
              <span className={`text-lg font-bold ${d.abierto ? '' : 'text-slate-400'}`}>{nombre}</span>
            </label>
            {d.abierto ? (
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="time"
                  value={d.desde}
                  onChange={(e) => e.target.value && cambiarDia(dia, { desde: e.target.value })}
                  className="h-11 rounded-lg border-2 border-slate-300 px-2 text-lg"
                  aria-label={`${nombre} desde`}
                />
                <span className="text-slate-500">a</span>
                <input
                  type="time"
                  value={d.hasta}
                  onChange={(e) => e.target.value && cambiarDia(dia, { hasta: e.target.value })}
                  className="h-11 rounded-lg border-2 border-slate-300 px-2 text-lg"
                  aria-label={`${nombre} hasta`}
                />
                {cruzaMedianoche && <span className="text-sm text-slate-500">(cierra al día siguiente)</span>}
              </div>
            ) : (
              <span className="text-lg text-slate-400">Cerrado</span>
            )}
            <button
              type="button"
              onClick={() => copiarATodos(dia)}
              className="ml-auto text-sm font-semibold text-slate-500 underline-offset-4 hover:underline"
            >
              Copiar a todos
            </button>
          </div>
        )
      })}
    </div>
  )
}
