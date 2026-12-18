import { useEffect, useState } from 'react'
import { SONIDOS } from '../hooks/useCampana'

const VISTAS = [
  { id: 'activos', label: 'Pedidos activos', icono: '🔥' },
  { id: 'chats', label: 'Chats', icono: '💬' },
  { id: 'historial', label: 'Historial', icono: '📋' },
  { id: 'probar', label: 'Probar bot', icono: '🧪' }, // PROBAR-BOT (temporal)
]
// Solo superusuarios: métricas internas de todos los locales
const VISTA_ADMIN = { id: 'admin', label: 'Administración', icono: '📊' }
// Configuración va aparte, abajo y con candado: es para el encargado, no para el uso diario

function EstadoConexion({ error, ultimaActualizacion }) {
  if (error) {
    return (
      <p className="flex items-center gap-2 text-sm font-medium text-rose-300">
        <span className="size-2.5 rounded-full bg-rose-400" /> Sin conexión, reintentando…
      </p>
    )
  }
  return (
    <p
      className="flex items-center gap-2 text-sm tabular-nums text-slate-400"
      title={ultimaActualizacion ? `Conectado · pedidos revisados a las ${ultimaActualizacion.toLocaleTimeString('es-CL')}` : 'Conectado'}
    >
      <span className="size-2.5 animate-pulse rounded-full bg-emerald-400" />
      <Reloj />
    </p>
  )
}

/** Hora actual, avanza cada segundo (independiente del polling de pedidos, que es cada 10 s). */
function Reloj() {
  const [ahora, setAhora] = useState(() => new Date())
  useEffect(() => {
    const id = setInterval(() => setAhora(new Date()), 1000)
    return () => clearInterval(id)
  }, [])
  return ahora.toLocaleTimeString('es-CL')
}

/** Botoncito circular con chevron, montado sobre el borde derecho del menú (solo escritorio). */
function BotonColapsar({ colapsado, onClick }) {
  const texto = colapsado ? 'Mostrar menú' : 'Ocultar menú'
  return (
    <button
      onClick={onClick}
      aria-label={texto}
      title={texto}
      className="absolute -right-3.5 top-7 z-20 hidden size-7 items-center justify-center rounded-full bg-slate-700 text-slate-200 shadow-md ring-2 ring-slate-100 transition hover:bg-amber-400 hover:text-slate-900 lg:flex"
    >
      <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d={colapsado ? 'M9 6l6 6-6 6' : 'M15 6l-6 6 6 6'} />
      </svg>
    </button>
  )
}

export default function Sidebar({
  usuario,
  localId,
  onCambiarLocal,
  vista,
  onCambiarVista,
  cantidadActivos,
  cantidadAtencion,
  campana,
  conexion,
  onSalir,
}) {
  const locales = usuario?.locales ?? []
  // Solo escritorio: el menú se puede colapsar a una barra angosta (se recuerda la elección)
  const [colapsado, setColapsado] = useState(() => localStorage.getItem('menuColapsado') === '1')
  const alternarColapso = () =>
    setColapsado((c) => {
      localStorage.setItem('menuColapsado', c ? '0' : '1')
      return !c
    })
  const vistas = (usuario?.es_admin ? [...VISTAS, VISTA_ADMIN] : VISTAS).filter(
    (v) => v.id !== 'probar' || usuario?.meta?.simulacion, // PROBAR-BOT (temporal): solo si el servidor lo habilita
  )

  return (
    <>
    {colapsado && (
      <aside className="relative hidden shrink-0 flex-col items-center gap-3 bg-slate-900 p-3 pt-5 text-white lg:flex lg:h-full lg:w-20">
        <BotonColapsar colapsado onClick={alternarColapso} />
        <span className="text-2xl" title="ComandaBot">🧾</span>
        {vistas.map((v) => (
          <button
            key={v.id}
            onClick={() => onCambiarVista(v.id)}
            title={v.label}
            aria-label={v.label}
            className={`relative rounded-xl px-3 py-3 text-2xl transition ${
              vista === v.id ? 'bg-white' : 'hover:bg-slate-800'
            }`}
          >
            {v.icono}
            {v.id === 'activos' && cantidadActivos > 0 && (
              <span className="absolute -right-1 -top-1 min-w-5 rounded-full bg-amber-400 px-1.5 text-center text-xs font-black text-slate-900">
                {cantidadActivos}
              </span>
            )}
            {v.id === 'chats' && cantidadAtencion > 0 && (
              <span className="absolute -right-1 -top-1 min-w-5 animate-pulse rounded-full bg-rose-500 px-1.5 text-center text-xs font-black text-white">
                {cantidadAtencion}
              </span>
            )}
          </button>
        ))}
        <div className="mt-auto flex flex-col items-center gap-3">
          <button
            onClick={campana.alternar}
            className="rounded-xl px-3 py-3 text-2xl hover:bg-slate-800"
            title={campana.activado ? 'Apagar sonido' : 'Activar sonido'}
            aria-label={campana.activado ? 'Apagar sonido' : 'Activar sonido'}
          >
            {campana.activado ? '🔔' : '🔕'}
          </button>
          <button
            onClick={() => onCambiarVista('config')}
            className={`rounded-xl px-3 py-3 text-2xl ${vista === 'config' ? 'bg-white' : 'hover:bg-slate-800'}`}
            title="Configuración (requiere contraseña)"
            aria-label="Configuración (requiere contraseña)"
          >
            ⚙️
          </button>
          <button onClick={onSalir} className="rounded-lg px-2 py-1.5 text-sm text-slate-400 hover:bg-slate-800 hover:text-white">
            Salir
          </button>
        </div>
      </aside>
    )}
    <aside className={`relative shrink-0 flex-col gap-4 bg-slate-900 p-4 text-white lg:h-full lg:w-72 lg:gap-6 lg:p-6 ${colapsado ? 'flex lg:hidden' : 'flex'}`}>
      <div className="flex items-center justify-between gap-3 lg:block">
        <div>
          <BotonColapsar colapsado={false} onClick={alternarColapso} />
          <h1 className="text-2xl font-black tracking-tight">🧾 ComandaBot</h1>
          <div className="mt-1 hidden lg:block">
            <EstadoConexion {...conexion} />
          </div>
        </div>
        <div className="flex items-center gap-1 lg:hidden">
          <button
            onClick={() => onCambiarVista('config')}
            className={`rounded-lg px-3 py-2 text-xl ${vista === 'config' ? 'bg-white text-slate-900' : 'hover:bg-slate-800'}`}
            aria-label="Configuración (requiere contraseña)"
          >
            ⚙️
          </button>
          <button
            onClick={campana.alternar}
            className="rounded-lg px-3 py-2 text-xl hover:bg-slate-800"
            aria-label={campana.activado ? 'Apagar sonido' : 'Activar sonido'}
          >
            {campana.activado ? '🔔' : '🔕'}
          </button>
          <button onClick={onSalir} className="rounded-lg px-3 py-2 text-sm text-slate-300 hover:bg-slate-800">
            Salir
          </button>
        </div>
      </div>

      {locales.length > 1 ? (
        <select
          value={localId ?? ''}
          onChange={(e) => onCambiarLocal(Number(e.target.value))}
          className="w-full rounded-xl bg-slate-800 px-4 py-3 text-lg font-semibold ring-1 ring-slate-700 focus:outline-none focus:ring-2 focus:ring-amber-400"
          aria-label="Local"
        >
          {locales.map((l) => (
            <option key={l.id} value={l.id}>
              {l.nombre}
            </option>
          ))}
        </select>
      ) : (
        <p className="text-lg font-semibold text-amber-300">{locales[0]?.nombre}</p>
      )}

      <nav className="grid grid-cols-3 gap-2 lg:grid-cols-1">
        {vistas.map((v) => (
          <button
            key={v.id}
            onClick={() => onCambiarVista(v.id)}
            className={`flex items-center justify-between rounded-xl px-4 py-3 text-left text-lg font-bold transition lg:py-4 ${
              vista === v.id ? 'bg-white text-slate-900' : 'text-slate-200 hover:bg-slate-800'
            }`}
          >
            <span>
              {v.icono} {v.label}
            </span>
            {v.id === 'activos' && cantidadActivos > 0 && (
              <span className="min-w-9 rounded-full bg-amber-400 px-2.5 py-0.5 text-center text-lg font-black text-slate-900">
                {cantidadActivos}
              </span>
            )}
            {v.id === 'chats' && cantidadAtencion > 0 && (
              <span className="min-w-9 animate-pulse rounded-full bg-rose-500 px-2.5 py-0.5 text-center text-lg font-black text-white">
                {cantidadAtencion}
              </span>
            )}
          </button>
        ))}
      </nav>

      <div className="lg:hidden">
        <EstadoConexion {...conexion} />
      </div>

      <div className="mt-auto hidden space-y-3 lg:block">
        <button
          onClick={campana.alternar}
          className={`flex w-full items-center justify-between rounded-xl px-4 py-3 text-lg font-semibold ring-1 transition ${
            campana.activado ? 'bg-emerald-500/15 text-emerald-200 ring-emerald-500/40' : 'text-slate-400 ring-slate-700'
          }`}
        >
          <span>{campana.activado ? '🔔 Sonido activado' : '🔕 Sonido apagado'}</span>
        </button>
        {campana.activado && (
          <div className="grid grid-cols-2 gap-2 text-sm">
            {Object.entries(SONIDOS).map(([tipo, s]) => (
              <button
                key={tipo}
                onClick={() => campana.probar(tipo)}
                className="rounded-lg px-2 py-1.5 text-slate-300 ring-1 ring-slate-700 hover:bg-slate-800"
                title={`Probar sonido: ${s.label}`}
              >
                {tipo === 'pedido' ? '🔔 Pedido' : '🙋 Persona'}
              </button>
            ))}
          </div>
        )}
        <button
          onClick={() => onCambiarVista('config')}
          className={`flex w-full items-center justify-between rounded-xl px-4 py-3 text-base font-semibold transition ${
            vista === 'config' ? 'bg-white text-slate-900' : 'text-slate-300 ring-1 ring-slate-700 hover:bg-slate-800'
          }`}
        >
          <span>⚙️ Configuración</span>
          <span title="Requiere contraseña">🔒</span>
        </button>
        <div className="flex items-center justify-between border-t border-slate-800 pt-4 text-slate-400">
          <span className="truncate">👤 {usuario?.nombre}</span>
          <button onClick={onSalir} className="rounded-lg px-3 py-1.5 hover:bg-slate-800 hover:text-white">
            Salir
          </button>
        </div>
      </div>
    </aside>
    </>
  )
}
