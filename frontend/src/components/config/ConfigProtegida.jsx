import { useEffect, useState } from 'react'
import { bloquearConfig, configDesbloqueada, desbloquearConfig, mensajeDeError, segundosDesbloqueo } from '../../api'

function FormContraseña({ usuario, onDesbloqueado, onCancelar }) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [enviando, setEnviando] = useState(false)

  const enviar = async (e) => {
    e.preventDefault()
    setEnviando(true)
    setError(null)
    try {
      await desbloquearConfig(password)
      onDesbloqueado()
    } catch (err) {
      setError(err.response?.status === 429 ? 'Demasiados intentos. Espera un minuto.' : mensajeDeError(err))
      setPassword('')
    } finally {
      setEnviando(false)
    }
  }

  return (
    <form onSubmit={enviar} className="w-full max-w-md space-y-5 rounded-3xl bg-white p-8 text-center shadow-xl ring-1 ring-slate-200">
      <div className="text-5xl">🔒</div>
      <div>
        <h3 className="text-2xl font-black">Configuración protegida</h3>
        <p className="mt-2 text-lg text-slate-500">
          Ingresa la contraseña de <b className="text-slate-800">{usuario}</b> para hacer cambios.
        </p>
      </div>
      <input
        type="password"
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        autoFocus
        required
        autoComplete="current-password"
        placeholder="Contraseña"
        className="block w-full rounded-xl border-2 border-slate-300 px-4 py-3 text-center text-xl focus:border-slate-900 focus:outline-none"
      />
      {error && <p className="rounded-xl bg-rose-100 px-4 py-2 font-semibold text-rose-800">{error}</p>}
      <div className="flex gap-2">
        {onCancelar && (
          <button type="button" onClick={onCancelar} className="h-14 flex-1 rounded-xl text-lg font-bold ring-1 ring-slate-300">
            Salir
          </button>
        )}
        <button
          type="submit"
          disabled={enviando}
          className="h-14 flex-[2] rounded-xl bg-slate-900 text-lg font-black text-white hover:bg-slate-700 disabled:opacity-60"
        >
          {enviando ? 'Verificando…' : 'Desbloquear'}
        </button>
      </div>
    </form>
  )
}

/**
 * Envuelve Configuración: pide la contraseña al entrar y vuelve a bloquear al salir,
 * al recargar o cuando vence el desbloqueo. La protección real está en el backend
 * (sin token, la API rechaza los cambios); esto es la interfaz.
 */
export default function ConfigProtegida({ usuario, onSalir, children }) {
  const [abierta, setAbierta] = useState(configDesbloqueada) // ya se mostró el contenido
  const [bloqueada, setBloqueada] = useState(() => !configDesbloqueada())
  const [restante, setRestante] = useState(segundosDesbloqueo)

  // Al salir de Configuración (cambiar de vista, cerrar sesión) se bloquea
  useEffect(() => () => bloquearConfig(), [])

  // El backend avisa que venció, o vence el reloj local
  useEffect(() => {
    const alBloquear = () => setBloqueada(true)
    window.addEventListener('comandabot:config-bloqueada', alBloquear)
    const t = setInterval(() => {
      setRestante(segundosDesbloqueo())
      if (!configDesbloqueada()) setBloqueada(true)
    }, 1000)
    return () => {
      window.removeEventListener('comandabot:config-bloqueada', alBloquear)
      clearInterval(t)
    }
  }, [])

  const alDesbloquear = () => {
    setAbierta(true)
    setBloqueada(false)
    setRestante(segundosDesbloqueo())
  }

  if (!abierta) {
    return (
      <div className="flex justify-center py-10">
        <FormContraseña usuario={usuario} onDesbloqueado={alDesbloquear} onCancelar={onSalir} />
      </div>
    )
  }

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl bg-amber-50 px-4 py-2.5 ring-1 ring-amber-200">
        <span className="text-base font-semibold text-amber-900">
          🔓 Configuración desbloqueada · se vuelve a bloquear en {Math.ceil(restante / 60)} min o al salir
        </span>
        <button
          onClick={() => {
            bloquearConfig()
            onSalir()
          }}
          className="h-10 rounded-lg bg-white px-4 font-bold ring-1 ring-amber-300 hover:bg-amber-100"
        >
          🔒 Bloquear y salir
        </button>
      </div>

      {children}

      {/* Venció mientras editaba: se pide la contraseña encima, sin perder lo que no se guardó */}
      {bloqueada && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-slate-900/70 p-4">
          <FormContraseña usuario={usuario} onDesbloqueado={alDesbloquear} onCancelar={onSalir} />
        </div>
      )}
    </>
  )
}
