/**
 * Detalle del plan (se abre al hacer clic en el badge del contador): dos medidores con barra y un
 * "¿Qué significa?" cada uno (mensajes del plan y respuestas gratis de Meta) y los planes disponibles. El plan lo cambia ComandaBot desde el admin:
 * "Cambiar a este plan" abre un WhatsApp a soporte con el pedido ya escrito.
 * Los planes son provisorios (vienen del backend: PLANES en models.py).
 */
import { useEffect } from 'react'
import { telefonoSoporte } from '../api'

const fmt = (n) => n.toLocaleString('es-CL')
const fmtPrecio = (p) => (p == null ? 'Precio por definir' : `$${fmt(p)} al mes`)

function Fila({ icono, texto, valor, nota }) {
  return (
    <li className="flex items-baseline justify-between gap-4 py-1.5">
      <span>
        {icono} {texto}
        {nota && <span className="block text-sm text-slate-500">{nota}</span>}
      </span>
      <b className="text-lg tabular-nums">{fmt(valor)}</b>
    </li>
  )
}

function colores(pct) {
  if (pct >= 100) return { barra: 'bg-rose-500', texto: 'text-rose-700' }
  if (pct >= 80) return { barra: 'bg-amber-500', texto: 'text-amber-700' }
  return { barra: 'bg-emerald-500', texto: 'text-slate-900' }
}

/** Bloque con título, porcentaje, barra, una línea simple y un "¿Qué significa?" desplegable. */
function Medidor({ titulo, usados, total, resumen, children }) {
  const pct = Math.round((usados / total) * 100)
  const c = colores(pct)
  return (
    <section className="rounded-2xl p-4 ring-1 ring-slate-200">
      <div className="flex items-baseline justify-between gap-4">
        <h4 className="text-lg font-bold">{titulo}</h4>
        <span className={`text-2xl font-black ${c.texto}`}>{pct}%</span>
      </div>
      <div
        className="mt-2 h-3 overflow-hidden rounded-full bg-slate-200"
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={titulo}
      >
        <div className={`h-full ${c.barra}`} style={{ width: `${Math.min(pct, 100)}%` }} />
      </div>
      <p className="mt-2 text-slate-700">
        <b className="tabular-nums">{fmt(usados)}</b> de {fmt(total)} · {resumen}
      </p>
      <details className="group mt-2">
        <summary className="cursor-pointer list-none font-semibold text-sky-700 hover:underline">
          <span className="group-open:hidden">¿Qué significa? ›</span>
          <span className="hidden group-open:inline">Ocultar explicación</span>
        </summary>
        <div className="mt-2 space-y-2 rounded-xl bg-slate-50 px-4 py-3 text-sm text-slate-700">{children}</div>
      </details>
    </section>
  )
}

function enlaceCambio(nombreLocal, plan) {
  const tel = telefonoSoporte().replace(/\D/g, '')
  if (!tel) return null
  const texto = `Hola, quiero cambiar el local "${nombreLocal}" al plan ${plan.nombre} de ComandaBot.`
  return `https://wa.me/${tel}?text=${encodeURIComponent(texto)}`
}

export default function DetallePlan({ uso, nombreLocal, onCerrar }) {
  useEffect(() => {
    const alPresionar = (e) => e.key === 'Escape' && onCerrar()
    window.addEventListener('keydown', alPresionar)
    return () => window.removeEventListener('keydown', alPresionar)
  }, [onCerrar])

  const pagadas = Math.max(0, uso.respuestas_api - uso.gratis_meta)
  // Fechas AAAA-MM-DD del backend; al mediodía para que la zona horaria no las corra un día
  const fecha = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString('es-CL', { day: 'numeric', month: 'long' })
  const desde = fecha(uso.desde)
  const renovacion = fecha(uso.renovacion)
  const diaRenovacion = uso.dia_renovacion
  // El tramo gratis de Meta va por mes calendario: se reinicia el día 1 del mes siguiente
  const [anio, mes] = uso.meta_desde.split('-').map(Number)
  const reinicioMeta = fecha(`${mes === 12 ? anio + 1 : anio}-${String((mes % 12) + 1).padStart(2, '0')}-01`)

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/70 p-4" onClick={onCerrar}>
      <div
        className="flex max-h-full w-full max-w-3xl flex-col overflow-hidden rounded-3xl bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-label="Detalle de tu plan"
      >
        <header className="flex items-center justify-between gap-4 border-b border-slate-200 px-6 py-4">
          <h3 className="text-2xl font-black">Tu plan: {uso.plan_nombre}</h3>
          <button onClick={onCerrar} className="text-3xl leading-none text-slate-400 hover:text-slate-900" aria-label="Cerrar">
            ×
          </button>
        </header>

        <div className="space-y-6 overflow-y-auto px-6 py-5">
          <Medidor
            titulo="Mensajes de tu plan"
            usados={uso.mensajes_bot}
            total={uso.tope_plan}
            resumen={
              <>
                se reinicia el <b>{renovacion}</b>
              </>
            }
          >
            <p>Es lo que cubre tu plan de ComandaBot: cuántos mensajes de tus clientes atiende el bot.</p>
            <ul className="list-disc space-y-1 pl-5">
              <li>Cada mensaje de un cliente que responde el bot cuenta 1.</li>
              <li>Si el cliente manda varios mensajes seguidos, el bot los lee juntos y cuentan como 1.</li>
              <li>Lo que respondes tú (desde el panel o tu teléfono) no cuenta.</li>
              <li>
                Se reinicia el día {diaRenovacion} de cada mes, el día en que empezaste
                {diaRenovacion > 28 ? ' (en meses más cortos, el último día)' : ''}.
              </li>
            </ul>
            <p>
              Desde el {desde} tus clientes te escribieron {fmt(uso.mensajes_clientes)} mensajes y el bot atendió{' '}
              {fmt(uso.mensajes_bot)}. Si te quedas corto, puedes cambiarte de plan más abajo.
            </p>
          </Medidor>

          <Medidor
            titulo="Respuestas gratis de WhatsApp"
            usados={uso.respuestas_api}
            total={uso.gratis_meta}
            resumen={
              pagadas > 0 ? (
                <b className="text-amber-700">{fmt(pagadas)} con costo de Meta</b>
              ) : (
                <>
                  se reinicia el <b>{reinicioMeta}</b>
                </>
              )
            }
          >
            <p>
              Esto es aparte de tu plan. WhatsApp (Meta) regala cada mes {fmt(uso.gratis_meta)} respuestas por número; desde
              la siguiente, Meta cobra un pequeño monto por cada respuesta, directo a tu cuenta de WhatsApp Business.
            </p>
            <ul className="list-disc space-y-1 pl-5">
              <li>Cuentan las respuestas que envía el bot y las que escribes desde este panel.</li>
              <li>No cuenta lo que respondes desde la app de WhatsApp de tu teléfono.</li>
              <li>Se reinicia el día 1 de cada mes, sin importar cuándo se renueva tu plan.</li>
            </ul>
            <p className="font-semibold">Quién respondió desde el {fecha(uso.meta_desde)}:</p>
            <ul className="divide-y divide-slate-200">
              <Fila icono="🤖" texto="El bot" valor={uso.respuestas_bot} />
              <Fila icono="💻" texto="Una persona desde este panel" valor={uso.respuestas_panel} />
              <Fila
                icono="📱"
                texto="Desde tu teléfono (no cuenta)"
                valor={uso.respuestas_telefono}
                nota="Aparece solo si tu número está conectado en modo coexistencia."
              />
            </ul>
          </Medidor>

          <section>
            <h4 className="text-lg font-bold">Tu plan</h4>
            <p className="text-sm text-slate-500">Incluye todas las funciones. El tope de mensajes es de uso justo: el bot no se detiene si lo pasas.</p>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              {uso.planes.map((p) => {
                const actual = p.id === uso.plan
                const enlace = enlaceCambio(nombreLocal, p)
                return (
                  <div
                    key={p.id}
                    className={`flex flex-col rounded-2xl p-4 ring-2 ${actual ? 'bg-emerald-50 ring-emerald-500' : 'ring-slate-200'}`}
                  >
                    <p className="text-xl font-black">{p.nombre}</p>
                    <p className="text-lg font-bold">hasta {fmt(p.mensajes_mes)} mensajes</p>
                    <p className="text-sm text-slate-500">{fmtPrecio(p.precio)} al mes, IVA incluido</p>
                    <p className="mt-2 flex-1 text-sm text-slate-600">{p.descripcion}</p>
                    {actual ? (
                      <span className="mt-3 rounded-xl bg-emerald-600 px-3 py-2 text-center font-bold text-white">Tu plan actual</span>
                    ) : enlace ? (
                      <a
                        href={enlace}
                        target="_blank"
                        rel="noreferrer"
                        className="mt-3 rounded-xl px-3 py-2 text-center font-bold ring-1 ring-slate-300 hover:bg-slate-50"
                      >
                        Cambiar a este plan
                      </a>
                    ) : (
                      <span className="mt-3 text-center text-sm text-slate-500">Escríbenos para cambiarte</span>
                    )}
                  </div>
                )
              })}
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}
