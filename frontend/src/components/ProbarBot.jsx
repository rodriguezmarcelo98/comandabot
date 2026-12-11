/**
 * PROBAR-BOT (temporal) — chat de prueba: tú escribes como cliente y el bot responde como el local,
 * sin pasar por WhatsApp (usa POST /api/locales/<id>/simular/, que no envía nada a Meta).
 *
 * Para quitarlo: borrar este archivo y las líneas marcadas con "PROBAR-BOT" en
 * App.jsx, Sidebar.jsx y api.js (buscar: grep -rn PROBAR-BOT frontend/src).
 *
 * El chat se arma con los mensajes guardados en la base, así que también aparecen las
 * respuestas que escribas como "el local" desde Chats (ahí no salen por WhatsApp).
 * Se pueden mandar varios mensajes seguidos sin esperar: pasan por la misma cola que WhatsApp
 * (uno a la vez por conversación) y mientras esperan turno se muestran como "en cola".
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { mensajeDeError, obtenerConversaciones, obtenerMensajes, simularMensaje } from '../api'

// Sin nombre de perfil: el bot se comporta como con un cliente cuyo perfil de WhatsApp no trae un nombre usable
const NOMBRE_PERFIL = ''
const claveTelefono = (localId) => `comandabot.probar.${localId}`
// Número ficticio: 56900 + 7 dígitos al azar, distinto en cada "Nueva conversación"
const telefonoNuevo = () => `56900${String(Math.floor(Math.random() * 1e7)).padStart(7, '0')}`

function leerTelefono(localId) {
  try {
    return localStorage.getItem(claveTelefono(localId))
  } catch {
    return null
  }
}
function guardarTelefono(localId, tel) {
  try {
    localStorage.setItem(claveTelefono(localId), tel)
  } catch {
    /* sin persistencia */
  }
}

function Burbuja({ m, enCola = false }) {
  const cliente = m.direccion === 'in'
  return (
    <div className={`flex ${cliente ? 'justify-end' : 'justify-start'}`}>
      <div
        className={`max-w-[80%] whitespace-pre-wrap rounded-2xl px-4 py-2.5 text-base shadow-sm ${
          cliente ? 'rounded-br-sm bg-emerald-100 text-slate-900' : 'rounded-bl-sm bg-white text-slate-900 ring-1 ring-slate-200'
        }`}
      >
        {!cliente && <p className="mb-0.5 text-xs font-bold text-slate-400">{m.autor === 'bot' ? '🤖 Bot' : `👤 ${m.autor}`}</p>}
        {m.texto || (m.tiene_archivo ? '📎 (archivo)' : '')}
        <p className="mt-1 text-right text-xs text-slate-400">
          {enCola ? '⏳ en cola' : new Date(m.creado).toLocaleTimeString('es-CL', { hour: '2-digit', minute: '2-digit' })}
        </p>
      </div>
    </div>
  )
}

export default function ProbarBot({ localId }) {
  const [telefono, setTelefono] = useState(() => leerTelefono(localId) || telefonoNuevo())
  const [clienteId, setClienteId] = useState(null)
  const [mensajes, setMensajes] = useState([])
  const [texto, setTexto] = useState('')
  const [archivo, setArchivo] = useState(null)
  // Mensajes enviados que el bot todavía no registra: {clave, texto, desdeId}
  const [enCola, setEnCola] = useState([])
  const enviando = enCola.length > 0
  const [error, setError] = useState(null)
  const [avisos, setAvisos] = useState([]) // pedidos creados, comprobantes, bot pausado
  const finRef = useRef(null)
  const archivoRef = useRef(null)

  useEffect(() => {
    guardarTelefono(localId, telefono)
  }, [localId, telefono])

  // Lee la conversación desde la base (incluye lo que responda una persona desde Chats)
  const cargar = useCallback(async () => {
    let id = clienteId
    if (!id) {
      const lista = await obtenerConversaciones(localId)
      id = (lista.results ?? lista).find((c) => c.telefono === telefono)?.id
      if (!id) return
      setClienteId(id)
    }
    setMensajes(await obtenerMensajes(id))
  }, [clienteId, localId, telefono])

  useEffect(() => {
    cargar().catch(() => {})
    const intervalo = setInterval(() => cargar().catch(() => {}), 4000)
    return () => clearInterval(intervalo)
  }, [cargar])

  // Un mensaje en cola deja de mostrarse cuando el bot ya lo registró en la base
  const ultimoId = mensajes.length ? mensajes[mensajes.length - 1].id : 0
  const esperando = enCola.filter(
    (p) => !mensajes.some((m) => m.direccion === 'in' && m.id > p.desdeId && (m.texto || '').endsWith(p.texto))
  )

  // Con llaves: en Chrome nuevo scrollIntoView devuelve una promesa y React la tomaría como limpieza
  useEffect(() => {
    finRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [mensajes.length, esperando.length, enviando])

  const enviar = async (e) => {
    e.preventDefault()
    if (!texto.trim() && !archivo) return
    // Se limpia al tiro para poder escribir el siguiente mensaje sin esperar la respuesta
    const pendiente = { clave: `${Date.now()}-${Math.random()}`, texto: texto.trim() || '📎 (archivo)', desdeId: ultimoId }
    const datos = { telefono, texto: texto.trim(), nombre: NOMBRE_PERFIL, archivo }
    setTexto('')
    setArchivo(null)
    if (archivoRef.current) archivoRef.current.value = ''
    setEnCola((prev) => [...prev, pendiente])
    setError(null)
    try {
      const r = await simularMensaje(localId, datos)
      const nuevos = []
      if (r.orden) nuevos.push(`✅ Se creó el pedido #${r.orden.numero}: ya aparece en Pedidos activos.`)
      if (r.comprobante) nuevos.push(`🧾 Comprobante leído: monto ${r.comprobante.monto_detectado ?? '¿?'}${r.comprobante.banco ? ` · ${r.comprobante.banco}` : ''}`)
      // r.agrupado: se respondió junto con los mensajes siguientes (la respuesta vino en el último)
      if (r.detail) nuevos.push(`⏳ ${r.detail}`)
      else if (!r.agrupado && !r.respuesta && !r.respuesta_previa) nuevos.push('⏸️ El bot no respondió: la conversación la está atendiendo una persona (respóndele desde Chats o devuélvela al bot).')
      if (nuevos.length) setAvisos((prev) => [...prev, ...nuevos])
      await cargar()
    } catch (err) {
      setError(err.code === 'ECONNABORTED' || !err.response ? 'El bot está tardando demasiado en responder. Intenta de nuevo.' : mensajeDeError(err))
    } finally {
      setEnCola((prev) => prev.filter((p) => p.clave !== pendiente.clave))
    }
  }

  const nuevaConversacion = () => {
    setTelefono(telefonoNuevo())
    setClienteId(null)
    setMensajes([])
    setEnCola([])
    setAvisos([])
    setError(null)
  }

  return (
    <div className="mx-auto flex max-w-3xl flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-sky-50 px-4 py-3 text-sky-900 ring-1 ring-sky-200">
        <p className="text-sm">
          Escribe como si fueras un <b>cliente</b>: el bot responde como el local. No se envía nada por WhatsApp.
          <br />
          Cliente de prueba: <b>+{telefono}</b> (en Chats aparece con este número o con el nombre que le digas al bot).
        </p>
        <button onClick={nuevaConversacion} className="h-11 rounded-xl bg-white px-4 font-bold ring-1 ring-sky-300 hover:bg-sky-100">
          🔄 Nueva conversación
        </button>
      </div>

      <div className="flex h-[60vh] flex-col gap-3 overflow-y-auto rounded-2xl bg-slate-100 p-4">
        {mensajes.length === 0 && !enviando && (
          <p className="m-auto text-center text-slate-500">Escribe “hola” para empezar, o pide algo del menú.</p>
        )}
        {mensajes.map((m) => (
          <Burbuja key={m.id} m={m} />
        ))}
        {esperando.map((p) => (
          <Burbuja key={p.clave} m={{ direccion: 'in', texto: p.texto }} enCola />
        ))}
        {enviando && (
          <div className="flex justify-start">
            <div className="flex gap-1 rounded-2xl rounded-bl-sm bg-white px-4 py-3 ring-1 ring-slate-200" aria-label="El bot está escribiendo">
              {[0, 150, 300].map((d) => (
                <span key={d} className="size-2.5 animate-bounce rounded-full bg-slate-400" style={{ animationDelay: `${d}ms` }} />
              ))}
            </div>
          </div>
        )}
        <div ref={finRef} />
      </div>

      {avisos.length > 0 && (
        <ul className="space-y-1 rounded-xl bg-emerald-50 px-4 py-3 text-emerald-900 ring-1 ring-emerald-200">
          {avisos.map((a, i) => (
            <li key={i}>{a}</li>
          ))}
        </ul>
      )}
      {error && <p className="rounded-xl bg-rose-100 px-4 py-3 font-semibold text-rose-800">⚠️ {error}</p>}

      <form onSubmit={enviar} className="flex flex-wrap items-center gap-2">
        <label className="flex h-12 cursor-pointer items-center rounded-xl px-3 text-2xl ring-1 ring-slate-300 hover:bg-slate-50" title="Adjuntar audio, foto o PDF">
          📎
          <input
            ref={archivoRef}
            type="file"
            accept="audio/*,image/*,application/pdf"
            className="sr-only"
            onChange={(e) => setArchivo(e.target.files[0] ?? null)}
          />
        </label>
        <input
          value={texto}
          onChange={(e) => setTexto(e.target.value)}
          placeholder={archivo ? `Adjunto: ${archivo.name} (puedes agregar texto)` : 'Escribe como cliente…'}
          className="h-12 min-w-0 flex-1 rounded-xl border-2 border-slate-200 px-4 text-lg focus:border-slate-900 focus:outline-none"
        />
        <button
          type="submit"
          disabled={!texto.trim() && !archivo}
          className="h-12 rounded-xl bg-emerald-600 px-6 text-lg font-black text-white hover:bg-emerald-700 disabled:opacity-50"
        >
          Enviar
        </button>
      </form>
    </div>
  )
}
