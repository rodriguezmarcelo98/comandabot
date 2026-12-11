import { useEffect, useMemo, useState } from 'react'
import { actualizarLocal, mensajeDeError, obtenerLocal } from '../../api'
import { formatearPrecio, textoFechaEntrega } from '../../utils'
import ConectarWhatsApp from './ConectarWhatsApp'
import DatosTransferencia from './DatosTransferencia'
import EditorHorario from './EditorHorario'
import EditorMenu from './EditorMenu'
import { AreaTexto, Campo, Interruptor, Monto, Seccion, Texto, claseInput } from './controles'

const PESTAÑAS = [
  { id: 'local', label: '🏪 Local y horario' },
  { id: 'menu', label: '🍕 Menú' },
  { id: 'entrega', label: '🛵 Entrega' },
  { id: 'pagos', label: '💳 Pagos' },
  { id: 'bot', label: '🤖 Bot' },
  { id: 'whatsapp', label: '📱 WhatsApp' },
]

// Campos del local que se editan en el formulario (el resto es solo lectura)
const EDITABLES = [
  'nombre', 'direccion', 'horario_semanal', 'horario', 'tiempo_retiro',
  'tiempo_delivery', 'hace_delivery', 'costo_envio', 'pedido_minimo_delivery', 'acepta_efectivo',
  'acepta_transferencia', 'acepta_tarjeta', 'tarjeta_solo_en_local', 'datos_transferencia', 'bot_activo', 'instrucciones_bot', 'reglas',
  'menu_al_saludar', 'tipo_pedidos', 'dias_anticipacion', 'porcentaje_abono', 'ancho_papel',
]

const iguales = (a, b) => JSON.stringify(a) === JSON.stringify(b)

function PestañaLocal({ form, set, local }) {
  return (
    <>
      <Seccion titulo="Datos del local">
        <div className="grid gap-4 md:grid-cols-2">
          <Campo etiqueta="Nombre del local">
            <Texto value={form.nombre} onChange={(e) => set('nombre', e.target.value)} required />
          </Campo>
          <Campo etiqueta="Dirección" ayuda="Se muestra a los clientes que retiran en el local">
            <Texto value={form.direccion} onChange={(e) => set('direccion', e.target.value)} placeholder="Ej: Av. Providencia 1234, Providencia" />
          </Campo>
        </div>
      </Seccion>

      <Seccion
        titulo="Horario de atención"
        descripcion={`Ahora el local figura como ${local.abierto_ahora ? '🟢 ABIERTO' : '🔴 CERRADO'} (según el horario guardado).`}
      >
        <EditorHorario valor={form.horario_semanal} onChange={(v) => set('horario_semanal', v)} />
        <Campo etiqueta="Nota del horario" ayuda="Opcional. Ej: Feriados cerrado">
          <Texto value={form.horario} onChange={(e) => set('horario', e.target.value)} />
        </Campo>
      </Seccion>

      <Seccion
        titulo="Impresora de comandas"
        descripcion="Ancho del rollo de tu impresora térmica. En el driver de la impresora elige el mismo tamaño de papel y, al imprimir, desactiva «Encabezados y pies de página»."
      >
        <div className="grid gap-3 md:grid-cols-2">
          {[
            { id: 58, titulo: '58 mm', texto: 'Rollo angosto, el de las impresoras más chicas.' },
            { id: 80, titulo: '80 mm', texto: 'Rollo ancho: la comanda sale con letra más grande.' },
          ].map((o) => (
            <button
              key={o.id}
              type="button"
              onClick={() => set('ancho_papel', o.id)}
              className={`rounded-2xl px-4 py-3 text-left ring-2 transition ${
                form.ancho_papel === o.id ? 'bg-emerald-50 ring-emerald-600' : 'bg-white ring-slate-200 hover:ring-slate-400'
              }`}
            >
              <span className="block text-lg font-black">🧾 {o.titulo}</span>
              <span className="block text-sm text-slate-600">{o.texto}</span>
            </button>
          ))}
        </div>
      </Seccion>
    </>
  )
}

function TipoPedidos({ form, set, local }) {
  const opciones = [
    { id: 'al_momento', titulo: '⚡ Al momento', texto: 'Comida rápida, fuente de soda: el pedido se prepara apenas llega.' },
    { id: 'encargo', titulo: '📅 Por encargo', texto: 'Tortas, pastelería: el cliente elige una fecha con anticipación mínima.' },
  ]
  const guardadoComoEncargo = local.tipo_pedidos === 'encargo' && local.dias_anticipacion === form.dias_anticipacion
  return (
    <Seccion titulo="Tipo de pedidos" descripcion="Cómo trabaja tu local. El bot y el panel se adaptan.">
      <div className="grid gap-3 md:grid-cols-2">
        {opciones.map((o) => (
          <button
            key={o.id}
            type="button"
            onClick={() => set('tipo_pedidos', o.id)}
            className={`rounded-2xl px-4 py-3 text-left ring-2 transition ${
              form.tipo_pedidos === o.id ? 'bg-emerald-50 ring-emerald-600' : 'bg-white ring-slate-200 hover:ring-slate-400'
            }`}
          >
            <span className="block text-lg font-black">{o.titulo}</span>
            <span className="block text-sm text-slate-600">{o.texto}</span>
          </button>
        ))}
      </div>
      {form.tipo_pedidos === 'encargo' && (
        <div className="grid gap-4 border-l-4 border-emerald-200 pl-4 md:grid-cols-2">
          <Campo
            etiqueta="Anticipación mínima (días hábiles)"
            ayuda={
              guardadoComoEncargo && local.primera_fecha_encargo
                ? `Días hábiles = los días que abre según tu horario. Hoy, la primera fecha disponible es el ${textoFechaEntrega(local.primera_fecha_encargo)}.`
                : 'Días hábiles = los días que abre según tu horario.'
            }
          >
            <input
              type="number"
              min="0"
              max="60"
              inputMode="numeric"
              value={form.dias_anticipacion}
              onChange={(e) => set('dias_anticipacion', Math.max(0, Number(e.target.value) || 0))}
              className={claseInput}
            />
          </Campo>
          <Campo
            etiqueta="Abono para reservar (%)"
            ayuda="0 = sin abono. Se paga por transferencia al confirmar; el saldo, al retirar."
            error={form.porcentaje_abono > 0 && !form.acepta_transferencia ? 'Activa la transferencia en Pagos: sin ella no se pide abono.' : null}
          >
            <input
              type="number"
              min="0"
              max="100"
              inputMode="numeric"
              value={form.porcentaje_abono}
              onChange={(e) => set('porcentaje_abono', Math.min(100, Math.max(0, Number(e.target.value) || 0)))}
              className={claseInput}
            />
          </Campo>
        </div>
      )}
    </Seccion>
  )
}

function PestañaEntrega({ form, set, moneda, local }) {
  return (
    <>
    <TipoPedidos form={form} set={set} local={local} />
    <Seccion titulo="Retiro y delivery" descripcion="Los costos y el pedido mínimo los aplica el sistema al calcular el total.">
      {form.tipo_pedidos !== 'encargo' && (
        <Campo etiqueta="Tiempo estimado para retiro" ayuda="Se informa al confirmar el pedido. Vacío = el bot no da tiempos.">
          <Texto value={form.tiempo_retiro} onChange={(e) => set('tiempo_retiro', e.target.value)} placeholder="Ej: 20 a 30 minutos" />
        </Campo>
      )}
      <Interruptor
        etiqueta="Hacemos delivery"
        descripcion="Si está apagado, el bot solo ofrece retiro en el local."
        activo={form.hace_delivery}
        onChange={(v) => set('hace_delivery', v)}
      />
      {form.hace_delivery && (
        <div className="grid gap-4 border-l-4 border-emerald-200 pl-4 md:grid-cols-3">
          <Campo etiqueta="Costo de envío" ayuda={formatearPrecio(form.costo_envio || 0, moneda)}>
            <Monto value={form.costo_envio} onChange={(v) => set('costo_envio', v || 0)} />
          </Campo>
          <Campo etiqueta="Pedido mínimo para delivery" ayuda="0 = sin mínimo">
            <Monto value={form.pedido_minimo_delivery} onChange={(v) => set('pedido_minimo_delivery', v || 0)} />
          </Campo>
          {form.tipo_pedidos !== 'encargo' && (
            <Campo etiqueta="Tiempo estimado de delivery">
              <Texto value={form.tiempo_delivery} onChange={(e) => set('tiempo_delivery', e.target.value)} placeholder="Ej: 40 a 50 minutos" />
            </Campo>
          )}
        </div>
      )}
    </Seccion>
    </>
  )
}

/**
 * Dónde se acepta tarjeta, como pregunta con dos opciones (más claro que un interruptor en negativo).
 * Guarda en el mismo campo tarjeta_solo_en_local.
 */
function DondeTarjeta({ form, set }) {
  const opciones = [
    { soloLocal: false, titulo: 'En el local y en el delivery', texto: 'El repartidor lleva la máquina.' },
    { soloLocal: true, titulo: 'Solo en el local', texto: 'La máquina no sale del local; quien retira puede pagar con tarjeta.' },
  ]
  // Lo que el bot ofrecerá en delivery con lo que está activado ahora
  const enDelivery = [form.acepta_efectivo && 'efectivo', form.acepta_transferencia && 'transferencia'].filter(Boolean)
  return (
    <div className="space-y-3 border-l-4 border-emerald-200 pl-4">
      <p className="font-bold">¿Dónde pueden pagar con tarjeta?</p>
      <div className="grid gap-3 md:grid-cols-2" role="radiogroup" aria-label="Dónde pueden pagar con tarjeta">
        {opciones.map((o) => {
          const elegido = form.tarjeta_solo_en_local === o.soloLocal
          return (
            <button
              key={o.titulo}
              type="button"
              role="radio"
              aria-checked={elegido}
              onClick={() => set('tarjeta_solo_en_local', o.soloLocal)}
              className={`rounded-2xl px-4 py-3 text-left ring-2 transition ${
                elegido ? 'bg-emerald-50 ring-emerald-600' : 'bg-white ring-slate-200 hover:ring-slate-400'
              }`}
            >
              <span className="block font-black">{o.titulo}</span>
              <span className="block text-sm text-slate-600">{o.texto}</span>
            </button>
          )
        })}
      </div>
      {form.tarjeta_solo_en_local &&
        (enDelivery.length ? (
          <p className="text-sm text-slate-600">
            → En delivery el bot ofrecerá: <b>{enDelivery.join(' y ')}</b>.
          </p>
        ) : (
          <p className="text-sm font-semibold text-rose-700">
            → Activa efectivo o transferencia: si no, en delivery no quedaría ningún medio de pago.
          </p>
        ))}
    </div>
  )
}

function PestañaPagos({ form, set }) {
  return (
    <Seccion titulo="Medios de pago" descripcion="El bot solo ofrece y acepta los medios activados.">
      <Interruptor etiqueta="💵 Efectivo" activo={form.acepta_efectivo} onChange={(v) => set('acepta_efectivo', v)} />
      <Interruptor
        etiqueta="💳 Tarjeta de débito / crédito"
        descripcion="Con máquina de tarjeta (POS)."
        activo={form.acepta_tarjeta}
        onChange={(v) => set('acepta_tarjeta', v)}
      />
      {form.acepta_tarjeta && form.hace_delivery && <DondeTarjeta form={form} set={set} />}
      <Interruptor
        etiqueta="🏦 Transferencia"
        descripcion="Al confirmar el pedido, el sistema le envía al cliente los datos de abajo con el monto exacto."
        activo={form.acepta_transferencia}
        onChange={(v) => set('acepta_transferencia', v)}
      />
      {form.acepta_transferencia && (
        <div className="border-l-4 border-emerald-200 pl-4">
          {/* No va dentro de <Campo> (que es un <label>): son varios campos */}
          <p className="text-base font-bold">Datos para transferir</p>
          <p className="mb-3 text-sm text-slate-500">Se envían tal cual, con el monto exacto: la IA nunca los escribe ni los modifica.</p>
          {!form.datos_transferencia?.trim() && (
            <p className="mb-3 text-sm font-semibold text-rose-700">Sin datos, el bot le dirá al cliente que el local se los enviará.</p>
          )}
          <DatosTransferencia valor={form.datos_transferencia} onChange={(v) => set('datos_transferencia', v)} />
        </div>
      )}
    </Seccion>
  )
}

function PestañaBot({ form, set, local }) {
  return (
    <>
      <Seccion titulo="Estado del bot">
        <Interruptor
          etiqueta={form.bot_activo ? '🤖 Bot encendido' : '😴 Bot apagado'}
          descripcion="Apagado, el bot no responde: cada mensaje llega como aviso a Chats para que lo responda una persona."
          activo={form.bot_activo}
          onChange={(v) => set('bot_activo', v)}
        />
        <Interruptor
          etiqueta="📋 Enviar el menú al saludar"
          descripcion="Cuando alguien escribe por primera vez (o vuelve después de 12 horas) con un saludo o “quiero pedir”, el bot se presenta y manda el menú de inmediato. No lo hace si ya pidió algo concreto."
          activo={form.menu_al_saludar}
          onChange={(v) => set('menu_al_saludar', v)}
        />
      </Seccion>

      <Seccion
        titulo="Personalidad del bot"
        descripcion="Cómo habla con tus clientes: tono, trato, estilo. Lo técnico (precios, totales, menú, datos bancarios) lo maneja el sistema y no se puede cambiar aquí."
      >
        <AreaTexto rows={5} value={form.instrucciones_bot} onChange={(e) => set('instrucciones_bot', e.target.value)} />
        <button
          type="button"
          onClick={() => set('instrucciones_bot', local.instrucciones_por_defecto)}
          className="text-sm font-semibold text-slate-500 underline-offset-4 hover:underline"
        >
          Restaurar texto recomendado
        </button>
      </Seccion>

      <Seccion
        titulo="Reglas del local"
        descripcion="Lo que el bot debe saber de tu negocio: zonas de reparto, promociones, políticas, preguntas frecuentes. Una regla por línea."
      >
        <AreaTexto rows={8} value={form.reglas} onChange={(e) => set('reglas', e.target.value)} />
        <button
          type="button"
          onClick={() => set('reglas', local.reglas_por_defecto)}
          className="text-sm font-semibold text-slate-500 underline-offset-4 hover:underline"
        >
          Restaurar reglas recomendadas
        </button>
      </Seccion>
    </>
  )
}

export default function Configuracion({ localId, moneda, onAviso, onLocalActualizado }) {
  const [pestaña, setPestaña] = useState('local')
  const [local, setLocal] = useState(null)
  const [form, setForm] = useState(null)
  const [error, setError] = useState(null)
  const [guardando, setGuardando] = useState(false)

  useEffect(() => {
    setLocal(null)
    obtenerLocal(localId)
      .then((l) => {
        setLocal(l)
        setForm(Object.fromEntries(EDITABLES.map((c) => [c, l[c]])))
      })
      .catch((e) => setError(mensajeDeError(e)))
  }, [localId])

  const cambios = useMemo(() => {
    if (!local || !form) return {}
    return Object.fromEntries(EDITABLES.filter((c) => !iguales(form[c], local[c])).map((c) => [c, form[c]]))
  }, [form, local])
  const hayCambios = Object.keys(cambios).length > 0

  // Avisar antes de cerrar la pestaña con cambios sin guardar
  useEffect(() => {
    if (!hayCambios) return
    const avisar = (e) => e.preventDefault()
    window.addEventListener('beforeunload', avisar)
    return () => window.removeEventListener('beforeunload', avisar)
  }, [hayCambios])

  const set = (campo, valor) => setForm((f) => ({ ...f, [campo]: valor }))

  const guardar = async () => {
    setGuardando(true)
    setError(null)
    try {
      const l = await actualizarLocal(localId, cambios)
      setLocal(l)
      setForm(Object.fromEntries(EDITABLES.map((c) => [c, l[c]])))
      onAviso('Configuración guardada ✓')
      if ('nombre' in cambios || 'ancho_papel' in cambios) onLocalActualizado?.()
    } catch (e) {
      setError(mensajeDeError(e))
    } finally {
      setGuardando(false)
    }
  }

  if (error && !local) return <p className="rounded-2xl bg-rose-100 px-5 py-4 text-lg text-rose-800">⚠️ {error}</p>
  if (!local || !form) return <p className="p-10 text-center text-xl text-slate-400">Cargando configuración…</p>

  return (
    <div className="space-y-6 pb-28">
      <nav className="flex gap-2 overflow-x-auto pb-1">
        {PESTAÑAS.map((p) => (
          <button
            key={p.id}
            onClick={() => setPestaña(p.id)}
            className={`h-12 shrink-0 rounded-xl px-4 text-lg font-bold ring-1 ${
              pestaña === p.id ? 'bg-slate-900 text-white ring-slate-900' : 'bg-white ring-slate-300 hover:bg-slate-100'
            }`}
          >
            {p.label}
          </button>
        ))}
      </nav>

      {pestaña === 'local' && <PestañaLocal form={form} set={set} local={local} />}
      {pestaña === 'menu' && <EditorMenu localId={localId} moneda={moneda} onAviso={onAviso} />}
      {pestaña === 'entrega' && <PestañaEntrega form={form} set={set} moneda={moneda} local={local} />}
      {pestaña === 'pagos' && <PestañaPagos form={form} set={set} />}
      {pestaña === 'bot' && <PestañaBot form={form} set={set} local={local} />}
      {pestaña === 'whatsapp' && <ConectarWhatsApp local={local} onConectado={setLocal} />}

      {/* Barra fija de guardado: aparece con cambios pendientes (el menú se guarda al instante) */}
      {(hayCambios || error) && (
        <div className="fixed inset-x-0 bottom-0 z-30 border-t border-slate-200 bg-white/95 px-4 py-3 shadow-2xl backdrop-blur lg:left-72">
          <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-3">
            <p className={`flex-1 text-lg font-semibold ${error ? 'text-rose-700' : 'text-slate-700'}`}>
              {error ? `⚠️ ${error}` : `Tienes ${Object.keys(cambios).length} cambio(s) sin guardar`}
            </p>
            <button
              onClick={() => {
                setForm(Object.fromEntries(EDITABLES.map((c) => [c, local[c]])))
                setError(null)
              }}
              className="h-12 rounded-xl px-5 text-lg font-bold ring-1 ring-slate-300"
            >
              Descartar
            </button>
            <button
              onClick={guardar}
              disabled={guardando || !hayCambios}
              className="h-12 rounded-xl bg-emerald-600 px-6 text-lg font-black text-white hover:bg-emerald-700 disabled:opacity-60"
            >
              {guardando ? 'Guardando…' : 'Guardar cambios'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
