import { useCallback, useEffect, useRef, useState } from 'react'
import {
  marcarLeido,
  mensajeDeError,
  obtenerConversaciones,
  obtenerMensajes,
  resolverConversacion,
  responderCliente,
  tomarConversacion,
} from '../api'
import { fechaHora, hora, nombreCliente, telefonoCliente } from '../utils'
import AdjuntoMensaje from './AdjuntoMensaje'

const POLLING_LISTA_MS = 10_000
const POLLING_HILO_MS = 5_000

const nombreDe = nombreCliente

function ventanaAbierta(conversacion) {
  return conversacion.ventana_expira && new Date(conversacion.ventana_expira) > new Date()
}

// --- Lista de conversaciones ----------------------------------------------

function ItemConversacion({ c, activa, onClick }) {
  return (
    <button
      onClick={onClick}
      className={`flex w-full flex-col gap-1 border-b border-slate-100 px-4 py-3 text-left transition ${
        activa ? 'bg-amber-50' : 'hover:bg-slate-50'
      } ${c.necesita_humano ? 'border-l-4 border-l-rose-500' : ''}`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-lg font-bold">{nombreDe(c)}</span>
        <span className="shrink-0 text-sm text-slate-400">{hora(c.ultimo_mensaje)}</span>
      </div>
      {c.necesita_humano && (
        <span className="truncate text-sm font-bold text-rose-700">🙋 {c.motivo_atencion || 'Necesita atención'}</span>
      )}
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-sm text-slate-500">
          {c.ultima_direccion === 'out' ? '↩ ' : ''}
          {c.ultimo_texto}
        </span>
        <span className="flex shrink-0 items-center gap-1">
          {c.bot_pausado && <span title="Atendido por una persona">🧑</span>}
          {c.no_leidos > 0 && (
            <span className="min-w-6 rounded-full bg-emerald-600 px-2 text-center text-sm font-black text-white">
              {c.no_leidos}
            </span>
          )}
        </span>
      </div>
    </button>
  )
}

// --- Hilo de mensajes -----------------------------------------------------

function Burbuja({ m }) {
  const delCliente = m.direccion === 'in'
  const deBot = m.autor === 'bot'
  const estilo = delCliente
    ? 'self-start bg-white ring-1 ring-slate-200'
    : deBot
      ? 'self-end bg-slate-200'
      : 'self-end bg-emerald-100 ring-1 ring-emerald-300'
  return (
    <div className={`max-w-[85%] rounded-2xl px-4 py-2.5 shadow-sm ${estilo}`}>
      {!delCliente && (
        <p className={`mb-0.5 text-xs font-bold ${deBot ? 'text-slate-500' : 'text-emerald-800'}`}>
          {deBot ? '🤖 Bot' : `🧑 ${m.autor}`}
        </p>
      )}
      <p className="whitespace-pre-wrap break-words text-base leading-snug">{m.texto}</p>
      {m.tiene_archivo && <AdjuntoMensaje mensaje={m} />}
      <p className="mt-1 text-right text-xs text-slate-400">{fechaHora(m.creado)}</p>
      {m.error_envio && <p className="mt-1 text-sm font-bold text-rose-700">⚠️ No enviado: {m.error_envio}</p>}
    </div>
  )
}

function Hilo({ conversacion, onVolver, onCambio }) {
  const [mensajes, setMensajes] = useState([])
  const [texto, setTexto] = useState('')
  const [enviando, setEnviando] = useState(false)
  const [error, setError] = useState(null)
  const finRef = useRef(null)
  const ultimoIdRef = useRef(null)
  // En ref para que el polling dependa solo del chat abierto (no de la identidad del callback)
  const onCambioRef = useRef(onCambio)
  const id = conversacion.id

  useEffect(() => {
    onCambioRef.current = onCambio
  }, [onCambio])

  const cargar = useCallback(async () => {
    try {
      const data = await obtenerMensajes(id)
      setMensajes(data)
      const ultimo = data.at(-1)?.id
      if (ultimo !== ultimoIdRef.current) {
        ultimoIdRef.current = ultimo
        marcarLeido(id).then(() => onCambioRef.current?.())
      }
    } catch (e) {
      setError(mensajeDeError(e))
    }
  }, [id])

  useEffect(() => {
    cargar()
    const t = setInterval(cargar, POLLING_HILO_MS)
    return () => clearInterval(t)
  }, [cargar])

  useEffect(() => {
    finRef.current?.scrollIntoView({ block: 'end' })
  }, [mensajes.length])

  const enviar = async () => {
    const limpio = texto.trim()
    if (!limpio || enviando) return
    setEnviando(true)
    setError(null)
    try {
      const m = await responderCliente(id, limpio)
      setMensajes((prev) => [...prev, m])
      setTexto('')
      onCambio()
    } catch (e) {
      // 502: el mensaje quedó guardado con el motivo del error de WhatsApp
      if (e.response?.data?.error_envio) setMensajes((prev) => [...prev, e.response.data])
      setError(e.response?.data?.error_envio || mensajeDeError(e))
    } finally {
      setEnviando(false)
    }
  }

  const accion = async (fn) => {
    try {
      await fn(id)
      onCambio()
    } catch (e) {
      setError(mensajeDeError(e))
    }
  }

  const abierta = ventanaAbierta(conversacion)

  return (
    <section className="flex min-h-0 flex-1 flex-col">
      {/* Encabezado */}
      <header className="flex flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-4 py-3">
        <button onClick={onVolver} className="rounded-lg px-2 py-1 text-2xl lg:hidden" aria-label="Volver">
          ←
        </button>
        <div className="min-w-48 flex-1">
          <p className="truncate text-xl font-black">{nombreDe(conversacion)}</p>
          <p className="text-sm text-slate-500">{telefonoCliente(conversacion)}</p>
        </div>
        <span
          className={`rounded-full px-3 py-1 text-sm font-bold ${
            conversacion.bot_pausado ? 'bg-emerald-100 text-emerald-900' : 'bg-slate-100 text-slate-700'
          }`}
        >
          {conversacion.bot_pausado ? '🧑 Atiende una persona' : '🤖 Responde el bot'}
        </span>
        {!conversacion.bot_pausado && (
          <button
            onClick={() => accion(tomarConversacion)}
            className="h-10 rounded-xl px-4 font-bold ring-1 ring-slate-300 hover:bg-slate-100"
          >
            Tomar conversación
          </button>
        )}
        {(conversacion.bot_pausado || conversacion.necesita_humano) && (
          <button
            onClick={() => accion(resolverConversacion)}
            className="h-10 rounded-xl bg-slate-900 px-4 font-bold text-white hover:bg-slate-700"
          >
            {/* Si el bot no está pausado no hay nada que "devolver": solo se cierra el aviso */}
            {conversacion.bot_pausado ? '🤖 Devolver al bot' : '✓ Marcar como atendido'}
          </button>
        )}
      </header>

      {conversacion.necesita_humano && (
        <p className="bg-rose-600 px-4 py-2 text-lg font-bold text-white">
          🙋 {conversacion.motivo_atencion || 'Necesita atención'} · desde {hora(conversacion.atencion_desde)}
        </p>
      )}

      {/* Mensajes */}
      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto bg-[#efeae2] px-4 py-4">
        {mensajes.map((m) => (
          <Burbuja key={m.id} m={m} />
        ))}
        <div ref={finRef} />
      </div>

      {/* Respuesta */}
      <footer className="border-t border-slate-200 bg-white p-3">
        {error && <p className="mb-2 rounded-lg bg-rose-100 px-3 py-2 font-semibold text-rose-800">⚠️ {error}</p>}
        {abierta ? (
          <>
            <div className="flex items-end gap-2">
              <textarea
                value={texto}
                onChange={(e) => setTexto(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    enviar()
                  }
                }}
                rows={2}
                placeholder="Escribe una respuesta… (Enter para enviar, Shift+Enter para salto de línea)"
                className="min-h-14 flex-1 resize-none rounded-xl border-2 border-slate-300 px-3 py-2 text-lg focus:border-slate-900 focus:outline-none"
              />
              <button
                onClick={enviar}
                disabled={enviando || !texto.trim()}
                className="h-14 rounded-xl bg-emerald-600 px-6 text-lg font-black text-white hover:bg-emerald-700 disabled:opacity-50"
              >
                {enviando ? '…' : 'Enviar'}
              </button>
            </div>
            <p className="mt-1.5 text-sm text-slate-500">
              Al responder, el bot se pausa para este cliente hasta que lo devuelvas (o 2 h sin actividad).
            </p>
          </>
        ) : (
          <p className="rounded-xl bg-slate-100 px-4 py-3 text-base text-slate-600">
            🔒 Pasaron más de 24 h desde el último mensaje del cliente: WhatsApp no permite escribirle hasta que
            vuelva a escribir.
          </p>
        )}
      </footer>
    </section>
  )
}

// --- Vista ----------------------------------------------------------------

export default function Chats({ localId, clienteId, onSeleccionar, onCambio }) {
  const [conversaciones, setConversaciones] = useState([])
  const [cargando, setCargando] = useState(true)
  const [error, setError] = useState(null)

  const cargar = useCallback(async () => {
    try {
      setConversaciones(await obtenerConversaciones(localId))
      setError(null)
    } catch (e) {
      setError(mensajeDeError(e))
    } finally {
      setCargando(false)
    }
  }, [localId])

  useEffect(() => {
    cargar()
    const t = setInterval(cargar, POLLING_LISTA_MS)
    return () => clearInterval(t)
  }, [cargar])

  // Cualquier acción en el hilo refresca la lista y los avisos globales
  const alCambiar = useCallback(() => {
    cargar()
    onCambio?.()
  }, [cargar, onCambio])

  const seleccionada = conversaciones.find((c) => c.id === clienteId)

  return (
    <div className="flex h-[calc(100dvh-12rem)] min-h-[28rem] overflow-hidden rounded-2xl bg-white ring-1 ring-slate-200 lg:h-[calc(100dvh-9rem)]">
      <aside
        className={`w-full shrink-0 overflow-y-auto border-r border-slate-200 lg:block lg:w-96 ${
          seleccionada ? 'hidden' : 'block'
        }`}
      >
        {cargando && <p className="p-6 text-center text-slate-400">Cargando…</p>}
        {error && <p className="p-4 text-rose-700">⚠️ {error}</p>}
        {!cargando && conversaciones.length === 0 && (
          <p className="p-8 text-center text-lg text-slate-400">Todavía no hay conversaciones.</p>
        )}
        {conversaciones.map((c) => (
          <ItemConversacion key={c.id} c={c} activa={c.id === clienteId} onClick={() => onSeleccionar(c.id)} />
        ))}
      </aside>

      {seleccionada ? (
        <Hilo key={seleccionada.id} conversacion={seleccionada} onVolver={() => onSeleccionar(null)} onCambio={alCambiar} />
      ) : (
        <div className="hidden flex-1 items-center justify-center bg-[#efeae2] text-xl text-slate-500 lg:flex">
          Elige una conversación
        </div>
      )}
    </div>
  )
}
