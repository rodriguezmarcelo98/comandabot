import { useState } from 'react'
import { login, mensajeDeError } from '../api'

export default function Login({ onLogin }) {
  const [usuario, setUsuario] = useState('')
  const [clave, setClave] = useState('')
  const [error, setError] = useState(null)
  const [enviando, setEnviando] = useState(false)

  const enviar = async (e) => {
    e.preventDefault()
    setEnviando(true)
    setError(null)
    try {
      await login(usuario, clave)
      onLogin()
    } catch (err) {
      setError(err.response?.status === 400 ? 'Usuario o contraseña incorrectos' : mensajeDeError(err))
    } finally {
      setEnviando(false)
    }
  }

  return (
    <main className="flex min-h-full items-center justify-center bg-slate-900 px-4 py-10">
      <form onSubmit={enviar} className="w-full max-w-md space-y-6 rounded-3xl bg-white p-8 shadow-2xl">
        <div className="text-center">
          <div className="text-5xl">🧾</div>
          <h1 className="mt-3 text-3xl font-black tracking-tight">ComandaBot</h1>
          <p className="mt-1 text-lg text-slate-500">Panel de pedidos</p>
        </div>

        <label className="block">
          <span className="text-lg font-semibold">Usuario</span>
          <input
            className="mt-2 block w-full rounded-xl border-2 border-slate-300 px-4 py-3 text-xl focus:border-slate-900 focus:outline-none"
            value={usuario}
            onChange={(e) => setUsuario(e.target.value)}
            autoComplete="username"
            autoFocus
            required
          />
        </label>

        <label className="block">
          <span className="text-lg font-semibold">Contraseña</span>
          <input
            type="password"
            className="mt-2 block w-full rounded-xl border-2 border-slate-300 px-4 py-3 text-xl focus:border-slate-900 focus:outline-none"
            value={clave}
            onChange={(e) => setClave(e.target.value)}
            autoComplete="current-password"
            required
          />
        </label>

        {error && <p className="rounded-xl bg-rose-100 px-4 py-3 text-lg font-medium text-rose-800">{error}</p>}

        <button
          type="submit"
          disabled={enviando}
          className="h-16 w-full rounded-xl bg-slate-900 text-xl font-bold text-white transition hover:bg-slate-700 disabled:opacity-60"
        >
          {enviando ? 'Ingresando…' : 'Ingresar'}
        </button>
      </form>
    </main>
  )
}
