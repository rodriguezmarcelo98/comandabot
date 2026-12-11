/**
 * Paso previo a "Conectar WhatsApp": quien contrata se identifica y acepta los Términos del servicio y el
 * Contrato de encargo de tratamiento de datos (Ley 21.719, art. 15 bis). El servidor guarda la evidencia
 * (versión, huella del texto, usuario, IP y fecha) en AceptacionLegal. Ver comandas/legal.py.
 */
import { useState } from 'react'
import { aceptarLegal, mensajeDeError } from '../../api'
import { Campo, Texto } from './controles'

function Casilla({ marcada, onChange, children }) {
  return (
    <label className="flex cursor-pointer items-start gap-3 rounded-xl px-2 py-2 hover:bg-slate-50">
      <input type="checkbox" checked={marcada} onChange={(e) => onChange(e.target.checked)} className="mt-1 h-6 w-6 shrink-0 accent-emerald-600" />
      <span className="text-base text-slate-800">{children}</span>
    </label>
  )
}

export default function AceptarCondiciones({ localId, estado, onAceptado }) {
  const ultima = estado.ultima
  const [form, setForm] = useState({
    razon_social: ultima?.razon_social || '',
    rut: ultima?.rut || '',
    representante: ultima?.representante || '',
    email: ultima?.email || '',
  })
  const [casillas, setCasillas] = useState({ acepta_terminos: false, acepta_encargo: false, declara_facultado: false })
  const [error, setError] = useState(null)
  const [enviando, setEnviando] = useState(false)

  const doc = (tipo) => estado.documentos.find((d) => d.tipo === tipo)
  const enlace = (tipo) => (
    <a href={doc(tipo)?.url} target="_blank" rel="noreferrer" className="font-bold text-emerald-700 underline">
      {doc(tipo)?.titulo}
    </a>
  )
  const set = (campo, valor) => setForm((f) => ({ ...f, [campo]: valor }))
  const completo = Object.values(form).every((v) => v.trim()) && Object.values(casillas).every(Boolean)

  const enviar = async (e) => {
    e.preventDefault()
    setEnviando(true)
    setError(null)
    try {
      const versiones = Object.fromEntries(estado.documentos.map((d) => [d.tipo, d.version]))
      onAceptado(await aceptarLegal(localId, { ...form, ...casillas, versiones }))
    } catch (err) {
      setError(mensajeDeError(err))
    } finally {
      setEnviando(false)
    }
  }

  const actualizacion = Boolean(ultima) // ya había aceptado una versión anterior

  return (
    <form onSubmit={enviar} className="space-y-4 rounded-2xl bg-white px-4 py-4 ring-2 ring-emerald-600">
      <div>
        <p className="text-lg font-black">{actualizacion ? 'Actualizamos las condiciones' : 'Paso 1: datos del contrato'}</p>
        <p className="text-base text-slate-600">
          {actualizacion
            ? 'Revisa y acepta la versión nueva para seguir usando la conexión con WhatsApp.'
            : 'Antes de conectar, necesitamos saber quién contrata el servicio y que aceptes las condiciones. Los datos de tus clientes siguen siendo tuyos.'}
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Campo etiqueta="Razón social o nombre del titular" ayuda="Como aparece en el SII. Si emites boletas como persona natural, tu nombre completo.">
          <Texto value={form.razon_social} onChange={(e) => set('razon_social', e.target.value)} required />
        </Campo>
        <Campo etiqueta="RUT">
          <Texto value={form.rut} onChange={(e) => set('rut', e.target.value)} placeholder="Ej: 76.123.456-7" required />
        </Campo>
        <Campo etiqueta="Nombre de quien acepta">
          <Texto value={form.representante} onChange={(e) => set('representante', e.target.value)} required />
        </Campo>
        <Campo etiqueta="Correo para avisos legales" ayuda="Aquí te avisamos cambios en las condiciones o incidentes de seguridad.">
          <Texto type="email" value={form.email} onChange={(e) => set('email', e.target.value)} required />
        </Campo>
      </div>

      <div className="space-y-1">
        <Casilla marcada={casillas.acepta_terminos} onChange={(v) => setCasillas((c) => ({ ...c, acepta_terminos: v }))}>
          Leí y acepto los {enlace('terminos')} (versión del {doc('terminos')?.version}).
        </Casilla>
        <Casilla marcada={casillas.acepta_encargo} onChange={(v) => setCasillas((c) => ({ ...c, acepta_encargo: v }))}>
          Leí y acepto el {enlace('encargo')} (versión del {doc('encargo')?.version}): ComandaBot tratará los datos de mis
          clientes solo para atender sus pedidos y siguiendo mis instrucciones.
        </Casilla>
        <Casilla marcada={casillas.declara_facultado} onChange={(v) => setCasillas((c) => ({ ...c, declara_facultado: v }))}>
          Declaro que puedo aceptar estas condiciones en nombre de {form.razon_social.trim() || 'quien es titular del local'}.
        </Casilla>
      </div>

      {error && <p className="rounded-xl bg-rose-100 px-4 py-3 text-rose-800">⚠️ {error}</p>}

      <button
        type="submit"
        disabled={!completo || enviando}
        className="h-14 rounded-xl bg-emerald-600 px-6 text-lg font-black text-white hover:bg-emerald-700 disabled:opacity-50"
      >
        {enviando ? 'Guardando…' : 'Aceptar y continuar'}
      </button>
    </form>
  )
}
