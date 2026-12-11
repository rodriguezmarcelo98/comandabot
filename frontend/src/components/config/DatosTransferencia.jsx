/**
 * Datos para transferir, en campos separados. El backend guarda UN texto (Local.datos_transferencia) que se envía
 * tal cual al cliente: aquí se lee ese texto en campos y al editar se vuelve a armar con el mismo formato
 * ("Nombre: …", "RUT: …", "Banco: …", "Cuenta Corriente N° …", "Email: …").
 * Lo que no calce con ningún campo (texto escrito a mano antes) va a "Otros datos" para no perderlo.
 */
import { useEffect, useState } from 'react'
import { AreaTexto, Campo, Texto, claseInput } from './controles'

const TIPOS_CUENTA = ['Cuenta Corriente', 'Cuenta Vista', 'CuentaRUT', 'Cuenta de Ahorro']
const BANCOS = [
  'BancoEstado', 'Banco de Chile', 'Banco Santander', 'Banco BCI', 'Scotiabank', 'Banco Itaú', 'Banco BICE',
  'Banco Security', 'Banco Falabella', 'Banco Ripley', 'Banco Consorcio', 'Banco Internacional', 'Coopeuch',
  'Tenpo', 'Mercado Pago', 'MACH',
]

const VACIO = { nombre: '', rut: '', banco: '', tipo: 'Cuenta Corriente', numero: '', email: '', otros: '' }

export function leerDatos(texto) {
  const d = { ...VACIO }
  const otros = []
  for (const linea of (texto || '').split('\n')) {
    const l = linea.trim()
    if (!l) continue
    let m
    if ((m = l.match(/^(nombre|titular)\s*:\s*(.*)$/i))) d.nombre = m[2]
    else if ((m = l.match(/^rut\s*:\s*(.*)$/i))) d.rut = m[1]
    else if ((m = l.match(/^banco\s*:\s*(.*)$/i))) d.banco = m[1]
    else if ((m = l.match(/^(e-?mail|correo)\s*:\s*(.*)$/i))) d.email = m[2]
    else if ((m = l.match(/^(cuenta[\w\s]*?|cuentarut)\s*(n[°º]|nro\.?|n[úu]mero)\s*:?\s*(.+)$/i))) {
      d.tipo = TIPOS_CUENTA.find((t) => t.toLowerCase() === m[1].trim().toLowerCase()) || m[1].trim()
      d.numero = m[3]
    } else otros.push(l)
  }
  d.otros = otros.join('\n')
  return d
}

export function armarTexto(d) {
  return [
    d.nombre.trim() && `Nombre: ${d.nombre.trim()}`,
    d.rut.trim() && `RUT: ${d.rut.trim()}`,
    d.banco.trim() && `Banco: ${d.banco.trim()}`,
    d.numero.trim() && `${d.tipo} N° ${d.numero.trim()}`,
    d.email.trim() && `Email: ${d.email.trim()}`,
    d.otros.trim(),
  ]
    .filter(Boolean)
    .join('\n')
}

export default function DatosTransferencia({ valor, onChange }) {
  // Los campos viven aquí (con sus espacios mientras se escribe); al padre se le pasa el texto ya armado
  const [d, setD] = useState(() => leerDatos(valor))
  useEffect(() => {
    // Cambio desde afuera (ej. "Descartar"): volver a leer el texto guardado
    if ((valor || '') !== armarTexto(d)) setD(leerDatos(valor))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [valor])
  const set = (campo, v) => {
    const nuevo = { ...d, [campo]: v }
    setD(nuevo)
    onChange(armarTexto(nuevo))
  }
  const tipos = TIPOS_CUENTA.includes(d.tipo) ? TIPOS_CUENTA : [...TIPOS_CUENTA, d.tipo]

  return (
    <div className="space-y-4">
      <div className="grid gap-4 md:grid-cols-2">
        <Campo etiqueta="Nombre del titular">
          <Texto value={d.nombre} onChange={(e) => set('nombre', e.target.value)} placeholder="Ej: Pastelería Demo SpA" />
        </Campo>
        <Campo etiqueta="RUT">
          <Texto value={d.rut} onChange={(e) => set('rut', e.target.value)} placeholder="Ej: 76.123.456-7" />
        </Campo>
        <Campo etiqueta="Banco">
          <Texto list="bancos-chile" value={d.banco} onChange={(e) => set('banco', e.target.value)} placeholder="Ej: BancoEstado" />
          <datalist id="bancos-chile">
            {BANCOS.map((b) => (
              <option key={b} value={b} />
            ))}
          </datalist>
        </Campo>
        <Campo etiqueta="Tipo de cuenta">
          <select value={d.tipo} onChange={(e) => set('tipo', e.target.value)} className={claseInput}>
            {tipos.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </Campo>
        <Campo etiqueta="Número de cuenta">
          <Texto inputMode="numeric" value={d.numero} onChange={(e) => set('numero', e.target.value)} placeholder="Ej: 12345678" />
        </Campo>
        <Campo etiqueta="Correo para el comprobante" ayuda="Opcional">
          <Texto type="email" value={d.email} onChange={(e) => set('email', e.target.value)} placeholder="Ej: pagos@tulocal.cl" />
        </Campo>
      </div>
      {d.otros && (
        <Campo etiqueta="Otros datos" ayuda="Texto que no calzó en los campos de arriba: también se le envía al cliente.">
          <AreaTexto rows={2} value={d.otros} onChange={(e) => set('otros', e.target.value)} />
        </Campo>
      )}
      {valor?.trim() && (
        <div>
          <p className="mb-1 text-sm font-semibold text-slate-500">Así lo recibe el cliente:</p>
          <pre className="whitespace-pre-wrap rounded-xl bg-slate-50 px-4 py-3 font-sans text-base text-slate-800 ring-1 ring-slate-200">
            <b>🏦 Datos para transferir:</b>{'\n'}
            {valor.trim()}
          </pre>
        </div>
      )}
    </div>
  )
}
