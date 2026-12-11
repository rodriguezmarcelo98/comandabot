import { useEffect, useRef, useState } from 'react'
import { aplicarImportacion, importarMenu, mensajeDeError, telefonoSoporte } from '../../api'
import { formatearPrecio } from '../../utils'
import { Seccion } from './controles'

const ESTADOS = {
  nuevo: { label: 'Nuevo', clase: 'bg-emerald-100 text-emerald-900' },
  actualiza_precio: { label: 'Cambia precio', clase: 'bg-amber-100 text-amber-900' },
  sin_cambios: { label: 'Ya existe', clase: 'bg-slate-200 text-slate-600' },
}

// Mensajes que van rotando mientras la IA lee la carta (segundo desde el que se muestran)
const PASOS_LECTURA = [
  [0, 'Subiendo fotos…'],
  [4, 'Leyendo productos…'],
  [10, 'Revisando precios…'],
  [18, 'Ordenando categorías…'],
  [25, 'Casi listo…'],
]
const SEGUNDOS_LENTO = 45

const nombreClave = (nombre) => nombre.trim().toLowerCase()

/** Errores de la lectura con IA, sin culpar al servidor ni a la conexión cuando el problema es la IA. */
function errorDeLectura(e) {
  if (e.code === 'ERR_CANCELED') return null
  if (!navigator.onLine) return { texto: 'Sin conexión a internet: revisa el wifi del dispositivo e intenta de nuevo.' }
  if (e.code === 'ECONNABORTED' || !e.response || e.response.status >= 500) {
    return {
      texto: 'La IA no está respondiendo en este momento. Prueba con menos fotos o inténtalo de nuevo en unos minutos.',
      soporte: true,
    }
  }
  return { texto: mensajeDeError(e) }
}

function ContactoSoporte() {
  const telefono = telefonoSoporte()
  if (!telefono) return <p className="mt-1 text-sm">Si el problema persiste, comunícate con soporte.</p>
  return (
    <p className="mt-1 text-sm">
      Si el problema persiste, escríbenos por WhatsApp al{' '}
      <a
        href={`https://wa.me/${telefono.replace(/\D/g, '')}`}
        target="_blank"
        rel="noreferrer"
        className="font-bold underline"
      >
        {telefono}
      </a>
      .
    </p>
  )
}

function Leyendo({ segundos, onCancelar }) {
  const paso = PASOS_LECTURA.filter(([desde]) => segundos >= desde).at(-1)[1]
  // Avanza rápido al principio y se frena cerca del final: nunca llega al 100% sola
  const progreso = Math.min(95, 100 * (1 - Math.exp(-segundos / 14)))
  return (
    <div className="flex flex-col items-center gap-3 rounded-2xl border-4 border-amber-300 bg-amber-50 px-6 py-8 text-center">
      <div className="size-12 animate-spin rounded-full border-4 border-amber-200 border-t-amber-600" aria-hidden />
      <p className="text-xl font-black" aria-live="polite">
        {paso}
      </p>
      <div className="h-3 w-full max-w-md overflow-hidden rounded-full bg-amber-200">
        <div className="h-full rounded-full bg-amber-500 transition-all duration-1000 ease-out" style={{ width: `${progreso}%` }} />
      </div>
      <p className="text-sm tabular-nums text-slate-500">{segundos} s · suele tardar unos 20 segundos</p>
      {segundos >= SEGUNDOS_LENTO && (
        <div className="w-full max-w-md rounded-xl bg-white px-4 py-3 text-amber-900 ring-1 ring-amber-300">
          <p className="font-bold">Está tardando más de lo normal…</p>
          <ContactoSoporte />
          <button onClick={onCancelar} className="mt-3 h-11 rounded-xl px-5 font-bold ring-1 ring-amber-400 hover:bg-amber-100">
            Cancelar
          </button>
        </div>
      )}
    </div>
  )
}

const celda = 'w-full rounded-lg border-2 border-slate-200 px-2 py-1.5 text-base focus:border-slate-900 focus:outline-none'

/**
 * Importar el menú desde fotos o PDF de la carta: la IA lee los productos UNA vez,
 * el dueño revisa y corrige la tabla, y recién ahí se guardan.
 */
export default function ImportarMenu({ localId, moneda, onImportado, onAviso }) {
  const [fase, setFase] = useState('inicio') // inicio | leyendo | revision | guardando
  const [filas, setFilas] = useState([])
  const [advertencias, setAdvertencias] = useState([])
  const [error, setError] = useState(null) // { texto, soporte? }
  const [segundos, setSegundos] = useState(0)
  const inputRef = useRef(null)
  const lecturaRef = useRef(null) // AbortController de la lectura en curso

  // Cronómetro de la lectura, y cancelarla si se sale de la pantalla
  useEffect(() => {
    if (fase !== 'leyendo') return
    const inicio = Date.now()
    setSegundos(0)
    const id = setInterval(() => setSegundos(Math.floor((Date.now() - inicio) / 1000)), 1000)
    return () => clearInterval(id)
  }, [fase])
  useEffect(() => () => lecturaRef.current?.abort(), [])

  const leer = async (archivos) => {
    if (!archivos.length) return
    lecturaRef.current = new AbortController()
    setFase('leyendo')
    setError(null)
    try {
      const r = await importarMenu(localId, archivos, lecturaRef.current.signal)
      // "Ya existe" sin cambios viene desmarcado: no hace falta volver a guardarlo
      setFilas(r.productos.map((p, i) => ({ ...p, clave: i, incluir: p.estado !== 'sin_cambios' })))
      setAdvertencias(r.advertencias)
      setFase(r.productos.length ? 'revision' : 'inicio')
      if (!r.productos.length) setError({ texto: 'No se encontraron productos en la imagen. Prueba con una foto más nítida.' })
    } catch (e) {
      setError(errorDeLectura(e))
      setFase('inicio')
    } finally {
      lecturaRef.current = null
      if (inputRef.current) inputRef.current.value = ''
    }
  }

  const cambiar = (clave, campo, valor) =>
    setFilas((prev) => prev.map((f) => (f.clave === clave ? { ...f, [campo]: valor } : f)))

  const seleccionadas = filas.filter((f) => f.incluir)
  const sinPrecio = seleccionadas.filter((f) => f.precio === null || f.precio === '' || Number(f.precio) < 0)
  // Nombres repetidos entre los seleccionados: el menú no admite dos productos con el mismo nombre
  const conteoNombres = seleccionadas.reduce((m, f) => m.set(nombreClave(f.nombre), (m.get(nombreClave(f.nombre)) || 0) + 1), new Map())
  const esRepetido = (f) => f.incluir && conteoNombres.get(nombreClave(f.nombre)) > 1
  const repetidos = seleccionadas.filter(esRepetido)

  const importar = async () => {
    setFase('guardando')
    setError(null)
    try {
      const r = await aplicarImportacion(
        localId,
        seleccionadas.map(({ nombre, precio, categoria, descripcion }) => ({ nombre, precio, categoria, descripcion })),
      )
      onAviso(`Menú importado: ${r.creados} nuevos, ${r.actualizados} actualizados ✓`)
      setFilas([])
      setFase('inicio')
      onImportado()
    } catch (e) {
      setError({ texto: mensajeDeError(e) })
      setFase('revision')
    }
  }

  return (
    <Seccion
      titulo="📷 Importar desde foto de la carta"
      descripcion="Sube fotos o PDF de tu carta: la IA detecta los productos y precios, tú revisas y confirmas. Si un producto ya existe, se actualiza su precio."
    >
      {fase === 'leyendo' && <Leyendo segundos={segundos} onCancelar={() => lecturaRef.current?.abort()} />}

      {fase === 'inicio' && (
        <label className="relative flex cursor-pointer flex-col items-center gap-2 rounded-2xl border-4 border-dashed border-slate-300 px-6 py-8 text-center transition hover:border-slate-500 hover:bg-slate-50">
          <span className="text-4xl">📷</span>
          <span className="text-xl font-black">Elegir fotos o PDF de la carta</span>
          <span className="text-sm text-slate-500">Hasta 5 archivos. Fotos nítidas y derechas dan mejores resultados.</span>
          <input
            ref={inputRef}
            type="file"
            accept="image/*,application/pdf"
            multiple
            className="sr-only"
            onChange={(e) => leer([...e.target.files])}
          />
        </label>
      )}

      {error && (
        <div className="rounded-xl bg-rose-100 px-4 py-3 text-rose-800">
          <p className="font-semibold">⚠️ {error.texto}</p>
          {error.soporte && <ContactoSoporte />}
        </div>
      )}

      {(fase === 'revision' || fase === 'guardando') && (
        <div className="space-y-4">
          {advertencias.length > 0 && (
            <div className="rounded-xl bg-amber-50 px-4 py-3 ring-1 ring-amber-200">
              <p className="font-bold text-amber-900">La IA marcó estas dudas, revísalas:</p>
              <ul className="mt-1 list-inside list-disc text-amber-900">
                {advertencias.map((a, i) => (
                  <li key={i}>{a}</li>
                ))}
              </ul>
            </div>
          )}

          <p className="text-base text-slate-600">
            Revisa nombres y precios contra tu carta. Desmarca lo que no quieras importar.
          </p>

          <div className="overflow-x-auto rounded-xl ring-1 ring-slate-200">
            <table className="w-full min-w-[60rem] text-left">
              <thead className="bg-slate-50 text-sm font-bold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="w-12 px-3 py-2">
                    <input
                      type="checkbox"
                      checked={seleccionadas.length === filas.length}
                      onChange={(e) => setFilas((prev) => prev.map((f) => ({ ...f, incluir: e.target.checked })))}
                      className="size-5 accent-emerald-600"
                      aria-label="Seleccionar todos"
                    />
                  </th>
                  <th className="w-72 px-2 py-2">Producto</th>
                  <th className="px-2 py-2">Categoría</th>
                  <th className="w-36 px-2 py-2">Precio</th>
                  <th className="px-2 py-2">Descripción</th>
                  <th className="px-2 py-2">Estado</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filas.map((f) => {
                  const faltaPrecio = f.incluir && (f.precio === null || f.precio === '')
                  const repetido = esRepetido(f)
                  return (
                    <tr key={f.clave} className={f.incluir ? '' : 'opacity-40'}>
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          checked={f.incluir}
                          onChange={(e) => cambiar(f.clave, 'incluir', e.target.checked)}
                          className="size-5 accent-emerald-600"
                        />
                      </td>
                      <td className="px-2 py-2">
                        <input
                          className={`${celda} ${repetido ? 'border-rose-400 bg-rose-50' : ''}`}
                          value={f.nombre}
                          onChange={(e) => cambiar(f.clave, 'nombre', e.target.value)}
                        />
                        {repetido && <span className="text-xs font-semibold text-rose-700">Nombre repetido</span>}
                      </td>
                      <td className="px-2 py-2">
                        <input className={celda} value={f.categoria} onChange={(e) => cambiar(f.clave, 'categoria', e.target.value)} />
                      </td>
                      <td className="px-2 py-2">
                        <input
                          type="number"
                          min="0"
                          className={`${celda} ${faltaPrecio ? 'border-rose-400 bg-rose-50' : ''}`}
                          value={f.precio ?? ''}
                          placeholder="¿Precio?"
                          onChange={(e) => cambiar(f.clave, 'precio', e.target.value === '' ? null : e.target.value)}
                        />
                        {f.estado === 'actualiza_precio' && (
                          <span className="text-xs text-amber-800">antes {formatearPrecio(f.precio_actual, moneda)}</span>
                        )}
                      </td>
                      <td className="px-2 py-2">
                        <input className={celda} value={f.descripcion} onChange={(e) => cambiar(f.clave, 'descripcion', e.target.value)} />
                      </td>
                      <td className="px-2 py-2">
                        <span className={`whitespace-nowrap rounded-full px-2.5 py-1 text-sm font-bold ${ESTADOS[f.estado].clase}`}>
                          {ESTADOS[f.estado].label}
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          {sinPrecio.length > 0 && (
            <p className="font-semibold text-rose-700">
              ⚠️ {sinPrecio.length} producto(s) seleccionado(s) sin precio: complétalo o desmárcalo.
            </p>
          )}

          {repetidos.length > 0 && (
            <p className="font-semibold text-rose-700">
              ⚠️ {repetidos.length} producto(s) con el nombre repetido: renómbralos (ej: "Dona de Chocolate") o desmarca uno.
            </p>
          )}

          <div className="flex flex-wrap gap-2">
            <button
              onClick={importar}
              disabled={fase === 'guardando' || seleccionadas.length === 0 || sinPrecio.length > 0 || repetidos.length > 0}
              className="h-12 rounded-xl bg-emerald-600 px-6 text-lg font-black text-white hover:bg-emerald-700 disabled:opacity-50"
            >
              {fase === 'guardando' ? 'Importando…' : `Importar ${seleccionadas.length} producto(s)`}
            </button>
            <button
              onClick={() => {
                setFilas([])
                setFase('inicio')
              }}
              className="h-12 rounded-xl px-5 text-lg font-bold ring-1 ring-slate-300"
            >
              Cancelar
            </button>
          </div>
        </div>
      )}
    </Seccion>
  )
}
