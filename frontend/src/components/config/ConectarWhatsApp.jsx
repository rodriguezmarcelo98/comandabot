/**
 * "Conectar WhatsApp": el dueño conecta el número de su local con el registro insertado de Meta (Embedded Signup v5).
 *
 * 1. Se carga el SDK de Facebook y se abre el popup con FB.login (config_id = WHATSAPP_ES_CONFIG_ID del servidor).
 * 2. El popup avisa por `postMessage` los IDs (número, cuenta, portafolio) y FB.login entrega un código.
 * 3. Con ambos, el servidor termina la conexión (POST /api/locales/<id>/conectar_whatsapp/, ver conexion_whatsapp.py).
 *
 * Solo funciona en HTTPS y en un dominio agregado en la app de Meta (Allowed domains + Valid OAuth redirect URIs).
 * Referencia: https://claude.ai/artifact/NGZFKQium4uQXyBe73o72m
 */
import { useEffect, useRef, useState } from 'react'
import { conectarWhatsApp, configMeta, mensajeDeError, obtenerLegal } from '../../api'
import AceptarCondiciones from './AceptarCondiciones'
import { Seccion } from './controles'

const VERSION_GRAPH = 'v27.0'
const MEDIO_DE_PAGO_URL = 'https://business.facebook.com/latest/billing_hub/payment_methods/'

// Motivos de desconexión que manda Meta (account_update), en palabras del dueño
const MOTIVOS = {
  ACCOUNT_DISCONNECTED: 'se desconectó desde la app WhatsApp Business',
  PRIMARY_INACTIVITY: 'el teléfono principal estuvo unos 14 días sin usar WhatsApp Business',
  COMPANION_INACTIVITY: 'un dispositivo vinculado estuvo unos 30 días sin uso',
  CHANGE_NUMBER: 'se cambió el número en la app',
  USER_RE_REGISTERED: 'el número se volvió a registrar en la app',
  BUSINESS_DOWNGRADE: 'la cuenta dejó de ser WhatsApp Business',
  ACCOUNT_OFFBOARDED: 'se cambió de teléfono o se reinstaló la app',
  PARTNER_REMOVED: 'se quitó el acceso de ComandaBot',
}

/** Carga el SDK de Facebook una sola vez y lo inicializa con la app de ComandaBot. */
function cargarSdk(appId) {
  if (window.FB) return Promise.resolve(window.FB)
  if (window.__comandabotSdk) return window.__comandabotSdk
  window.__comandabotSdk = new Promise((resolve, reject) => {
    window.fbAsyncInit = () => {
      window.FB.init({ appId, autoLogAppEvents: true, xfbml: true, version: VERSION_GRAPH })
      resolve(window.FB)
    }
    const s = document.createElement('script')
    s.src = 'https://connect.facebook.net/en_US/sdk.js'
    s.async = true
    s.defer = true
    s.crossOrigin = 'anonymous'
    s.onerror = () => {
      window.__comandabotSdk = null
      reject(new Error('No se pudo cargar Facebook. Revisa la conexión o un bloqueador de anuncios.'))
    }
    document.body.appendChild(s)
  })
  return window.__comandabotSdk
}

function Estado({ local }) {
  if (local.whatsapp_desconexion) {
    return (
      <p className="rounded-2xl bg-rose-50 px-4 py-3 text-lg text-rose-800 ring-1 ring-rose-200">
        ⚠️ <b>WhatsApp desconectado</b>: {MOTIVOS[local.whatsapp_desconexion] || local.whatsapp_desconexion}. Los mensajes
        del panel no están saliendo por WhatsApp. Vuelve a conectarlo abajo.
      </p>
    )
  }
  if (local.whatsapp_conectado) {
    const desde = local.whatsapp_conectado_en ? new Date(local.whatsapp_conectado_en).toLocaleDateString('es-CL') : null
    return (
      <p className="rounded-2xl bg-emerald-50 px-4 py-3 text-lg text-emerald-900 ring-1 ring-emerald-200">
        ✅ <b>Conectado</b>
        {local.whatsapp_numero && <> al número <b>{local.whatsapp_numero}</b></>}
        {desde && <> desde el {desde}</>}.{' '}
        {local.whatsapp_coexistencia
          ? 'Sigues usando la app WhatsApp Business de tu teléfono; el bot responde por el mismo número.'
          : 'El número funciona solo a través de ComandaBot.'}
      </p>
    )
  }
  return null
}

export default function ConectarWhatsApp({ local, onConectado }) {
  const [paso, setPaso] = useState('inicio') // inicio | popup | guardando | listo | error
  const [mensaje, setMensaje] = useState('')
  const [resumen, setResumen] = useState(null)
  const [legal, setLegal] = useState(null) // documentos a aceptar antes de conectar (null = cargando)
  const sesion = useRef(null) // { evento, data } del postMessage de Meta
  const codigo = useRef(null)
  const [diag, setDiag] = useState([]) // TEMPORAL (DIAG-CONECTAR): qué llega de Meta, visible en pantalla
  const anotar = (t) => setDiag((d) => [...d.slice(-14), `${new Date().toLocaleTimeString('es-CL')} ${t}`])
  const { app_id: appId, config_id: configId } = configMeta()

  const terminar = async () => {
    // El código (FB.login) y los IDs (postMessage) llegan por caminos distintos: se sigue cuando están ambos
    if (!codigo.current || !sesion.current) return
    const { evento, data } = sesion.current
    const code = codigo.current
    codigo.current = null
    sesion.current = null
    const wabaId = data.waba_id || data.messaging_account_ids?.[0] || ''
    setPaso('guardando')
    try {
      const r = await conectarWhatsApp(local.id, {
        code,
        phone_number_id: String(data.phone_number_id || ''),
        waba_id: String(wabaId),
        business_id: String(data.business_id || ''),
        coexistencia: evento === 'FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING' || Boolean(data.is_on_biz_app),
      })
      setResumen(r)
      setPaso('listo')
      onConectado(r.local)
    } catch (e) {
      setMensaje(mensajeDeError(e))
      setPaso('error')
    }
  }

  useEffect(() => {
    setLegal(null)
    obtenerLegal(local.id)
      .then(setLegal)
      .catch((e) => {
        setMensaje(mensajeDeError(e))
        setPaso('error')
      })
  }, [local.id])

  useEffect(() => {
    const alMensaje = (event) => {
      if (event.origin.includes('facebook.com')) {
        anotar(`msg ${event.origin}: ${(typeof event.data === 'string' ? event.data : JSON.stringify(event.data)).slice(0, 300)}`)
      }
      if (!event.origin.endsWith('facebook.com')) return
      let datos
      try {
        datos = typeof event.data === 'string' ? JSON.parse(event.data) : event.data
      } catch {
        return
      }
      if (datos?.type !== 'WA_EMBEDDED_SIGNUP') return
      // Formato real por confirmar con la primera conexión (v5): queda en la consola
      console.info('[Conectar WhatsApp] Meta:', datos)
      if (datos.event === 'CANCEL') {
        setMensaje(`Se cerró la ventana de Meta antes de terminar${datos.data?.current_step ? ` (paso: ${datos.data.current_step})` : ''}.`)
        setPaso('error')
      } else if (datos.event === 'ERROR') {
        setMensaje(`Meta informó un error: ${datos.data?.error_message || 'sin detalle'} (código ${datos.data?.error_code || '?'}).`)
        setPaso('error')
      } else if (String(datos.event || '').startsWith('FINISH')) {
        sesion.current = { evento: datos.event, data: datos.data || {} }
        terminar()
      }
    }
    window.addEventListener('message', alMensaje)
    return () => window.removeEventListener('message', alMensaje)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [local.id])

  const abrir = async () => {
    setMensaje('')
    setResumen(null)
    codigo.current = null
    sesion.current = null
    setDiag([])
    anotar('abriendo popup')
    try {
      const FB = await cargarSdk(appId)
      setPaso('popup')
      FB.login(
        (response) => {
          anotar(`FB.login respondió: status=${response?.status || '-'} code=${response?.authResponse?.code ? 'sí' : 'no'}`)
          if (response.authResponse?.code) {
            codigo.current = response.authResponse.code
            terminar()
          } else {
            // Sin código: se cerró sin apretar "Finalizar" (si Meta mandó CANCEL, ese mensaje ya se mostró)
            setPaso((p) => (p === 'popup' ? 'inicio' : p))
          }
        },
        { config_id: configId, response_type: 'code', override_default_response_type: true, extras: { version: 'v5' } },
      )
    } catch (e) {
      setMensaje(e.message)
      setPaso('error')
    }
  }

  const sinHttps = window.location.protocol !== 'https:'
  const conectado = local.whatsapp_conectado && !local.whatsapp_desconexion
  const faltaAceptar = legal && legal.pendientes.length > 0

  return (
    <Seccion
      titulo="Número de WhatsApp"
      descripcion="Conecta el WhatsApp Business de tu local: sigues usando la app en tu teléfono y el bot responde por el mismo número."
    >
      <Estado local={local} />

      {faltaAceptar && <AceptarCondiciones localId={local.id} estado={legal} onAceptado={setLegal} />}
      {legal && !faltaAceptar && legal.ultima && (
        <p className="text-base text-slate-500">
          📝 Condiciones aceptadas por {legal.ultima.representante} para {legal.ultima.razon_social} (RUT {legal.ultima.rut}) el{' '}
          {new Date(legal.ultima.creado).toLocaleDateString('es-CL')}.{' '}
          {legal.documentos.map((d, i) => (
            <span key={d.tipo}>
              {i > 0 && ' · '}
              <a href={d.url} target="_blank" rel="noreferrer" className="underline">
                {d.titulo}
              </a>
            </span>
          ))}
        </p>
      )}

      {paso === 'listo' && resumen && (
        <div className="space-y-3 rounded-2xl bg-emerald-50 px-4 py-4 text-lg text-emerald-900 ring-1 ring-emerald-200">
          <p>🎉 ¡Listo! {resumen.numero ? <>El número <b>{resumen.numero}</b> quedó conectado.</> : 'El número quedó conectado.'}</p>
          {resumen.coexistencia && (
            <p>Estamos trayendo tus contactos y chats de los últimos 6 meses. Deja la app WhatsApp Business abierta unos minutos.</p>
          )}
          {Object.keys(resumen.errores_sincronizacion || {}).length > 0 && (
            <p className="text-amber-800">
              ⚠️ No se pudieron pedir {Object.keys(resumen.errores_sincronizacion).join(' y ')}. El bot igual funciona; escríbenos a
              soporte antes de 24 horas para reintentarlo.
            </p>
          )}
          <p>
            <b>Último paso:</b> agrega una tarjeta en Meta para los mensajes del bot que pasen de los 1.000 gratis al mes.{' '}
            <a href={MEDIO_DE_PAGO_URL} target="_blank" rel="noreferrer" className="font-bold underline">
              Agregar medio de pago
            </a>
          </p>
        </div>
      )}

      {!conectado && paso !== 'listo' && legal && !faltaAceptar && (
        <>
          <div className="rounded-2xl bg-slate-50 px-4 py-4 text-base text-slate-700 ring-1 ring-slate-200">
            <p className="mb-2 text-lg font-bold text-slate-900">Paso 2: antes de conectar</p>
            <ul className="list-disc space-y-1 pl-5">
              <li>
                Tu número debe estar en la app <b>WhatsApp Business</b> (no en WhatsApp normal) y llevar un tiempo en uso.
              </li>
              <li>Ten tu teléfono a mano con WhatsApp Business abierto: Meta te pedirá confirmar desde ahí.</li>
              <li>Tus chats y contactos se mantienen. Puedes seguir respondiendo desde el teléfono.</li>
              <li>
                Dejan de funcionar: <b>WhatsApp para Windows</b>, los mensajes temporales, «ver una vez», la ubicación en tiempo
                real y crear listas de difusión nuevas.
              </li>
            </ul>
          </div>

          {!configId && (
            <p className="rounded-2xl bg-amber-50 px-4 py-3 text-amber-900 ring-1 ring-amber-200">
              Falta WHATSAPP_ES_CONFIG_ID en el servidor: la conexión no está disponible todavía.
            </p>
          )}
          {configId && sinHttps && (
            <p className="rounded-2xl bg-amber-50 px-4 py-3 text-amber-900 ring-1 ring-amber-200">
              Meta solo permite conectar desde una dirección segura (https) registrada en la app. Desde aquí no va a funcionar.
            </p>
          )}

          <button
            type="button"
            onClick={abrir}
            disabled={!configId || paso === 'popup' || paso === 'guardando'}
            className="h-14 rounded-xl bg-emerald-600 px-6 text-lg font-black text-white hover:bg-emerald-700 disabled:opacity-60"
          >
            {paso === 'popup' ? 'Sigue los pasos en la ventana de Meta…' : paso === 'guardando' ? 'Conectando…' : '📱 Conectar WhatsApp'}
          </button>
        </>
      )}

      {diag.length > 0 && (
        <pre className="overflow-x-auto whitespace-pre-wrap rounded-2xl bg-slate-900 px-4 py-3 text-sm text-slate-100">
          {'DIAGNÓSTICO (temporal)\n' + diag.join('\n')}
        </pre>
      )}

      {paso === 'error' && mensaje && (
        <p className="rounded-2xl bg-rose-100 px-4 py-3 text-lg text-rose-800">⚠️ {mensaje}</p>
      )}
    </Seccion>
  )
}
