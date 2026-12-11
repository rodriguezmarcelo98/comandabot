import { useCallback, useEffect, useMemo, useState } from 'react'
import { actualizarProducto, crearProducto, eliminarProducto, mensajeDeError, obtenerProductos } from '../../api'
import { formatearPrecio } from '../../utils'
import { Campo, Monto, Seccion, Texto } from './controles'
import ImagenesMenu from './ImagenesMenu'
import ImportarMenu from './ImportarMenu'

const VACIO = { nombre: '', precio: '', categoria: '', descripcion: '' }

const ordenar = (lista) => [...lista].sort((a, b) => a.orden - b.orden || a.id - b.id)

function FormProducto({ inicial = VACIO, categorias, onGuardar, onCancelar, textoBoton }) {
  const [datos, setDatos] = useState(inicial)
  const [error, setError] = useState(null)
  const [guardando, setGuardando] = useState(false)
  const set = (campo) => (v) => setDatos((d) => ({ ...d, [campo]: v?.target ? v.target.value : v }))

  const enviar = async (e) => {
    e.preventDefault()
    setGuardando(true)
    setError(null)
    try {
      await onGuardar({ ...datos, nombre: datos.nombre.trim(), categoria: datos.categoria.trim() })
      if (!onCancelar) setDatos(VACIO) // en "agregar" se limpia para cargar el siguiente
    } catch (err) {
      setError(mensajeDeError(err))
    } finally {
      setGuardando(false)
    }
  }

  return (
    <form onSubmit={enviar} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <Campo etiqueta="Nombre">
        <Texto value={datos.nombre} onChange={set('nombre')} required placeholder="Ej: Pizza Napolitana" />
      </Campo>
      <Campo etiqueta="Precio">
        <Monto value={datos.precio} onChange={set('precio')} required />
      </Campo>
      <Campo etiqueta="Categoría" ayuda="Agrupa el menú (opcional)">
        <Texto value={datos.categoria} onChange={set('categoria')} list="categorias-menu" placeholder="Ej: Pizzas" />
        <datalist id="categorias-menu">
          {categorias.map((c) => (
            <option key={c} value={c} />
          ))}
        </datalist>
      </Campo>
      <Campo etiqueta="Descripción" ayuda="Opcional, la ve el cliente en el menú">
        <Texto value={datos.descripcion} onChange={set('descripcion')} placeholder="Ej: Tomate y mozzarella" />
      </Campo>
      {error && <p className="font-semibold text-rose-700 sm:col-span-2 lg:col-span-4">⚠️ {error}</p>}
      <div className="flex gap-2 sm:col-span-2 lg:col-span-4">
        <button
          type="submit"
          disabled={guardando}
          className="h-12 rounded-xl bg-emerald-600 px-6 text-lg font-black text-white hover:bg-emerald-700 disabled:opacity-60"
        >
          {guardando ? 'Guardando…' : textoBoton}
        </button>
        {onCancelar && (
          <button type="button" onClick={onCancelar} className="h-12 rounded-xl px-5 text-lg font-bold ring-1 ring-slate-300">
            Cancelar
          </button>
        )}
      </div>
    </form>
  )
}

function FilaProducto({ p, primero, ultimo, categorias, onCambiar, onMover, onEliminar, moneda }) {
  const [editando, setEditando] = useState(false)
  const [confirmando, setConfirmando] = useState(false)

  if (editando) {
    return (
      <li className="bg-amber-50 px-4 py-4">
        <FormProducto
          inicial={{ nombre: p.nombre, precio: p.precio, categoria: p.categoria, descripcion: p.descripcion }}
          categorias={categorias}
          textoBoton="Guardar"
          onGuardar={async (datos) => {
            await onCambiar(p, datos)
            setEditando(false)
          }}
          onCancelar={() => setEditando(false)}
        />
      </li>
    )
  }

  return (
    <li className={`flex flex-wrap items-center gap-3 px-4 py-3 ${p.disponible ? '' : 'bg-slate-50'}`}>
      <div className="flex flex-col">
        <button
          onClick={() => onMover(p, -1)}
          disabled={primero}
          className="px-2 text-lg leading-none text-slate-500 hover:text-slate-900 disabled:opacity-20"
          aria-label="Subir"
        >
          ▲
        </button>
        <button
          onClick={() => onMover(p, 1)}
          disabled={ultimo}
          className="px-2 text-lg leading-none text-slate-500 hover:text-slate-900 disabled:opacity-20"
          aria-label="Bajar"
        >
          ▼
        </button>
      </div>
      <div className="min-w-48 flex-1">
        <p className={`text-lg font-bold ${p.disponible ? '' : 'text-slate-400 line-through'}`}>{p.nombre}</p>
        {p.descripcion && <p className="text-sm text-slate-500">{p.descripcion}</p>}
      </div>
      <span className="text-xl font-black tabular-nums">{formatearPrecio(p.precio, moneda)}</span>
      <button
        onClick={() => onCambiar(p, { disponible: !p.disponible })}
        className={`h-10 w-32 rounded-xl text-sm font-bold ${
          p.disponible ? 'bg-emerald-100 text-emerald-900' : 'bg-slate-200 text-slate-600'
        }`}
        title="El bot no ofrece ni acepta productos agotados"
      >
        {p.disponible ? '✓ Disponible' : 'Agotado'}
      </button>
      {confirmando ? (
        <span className="flex gap-2">
          <button onClick={() => onEliminar(p)} className="h-10 rounded-xl bg-rose-600 px-3 text-sm font-bold text-white">
            Eliminar
          </button>
          <button onClick={() => setConfirmando(false)} className="h-10 rounded-xl px-3 text-sm font-bold ring-1 ring-slate-300">
            No
          </button>
        </span>
      ) : (
        <span className="flex gap-2">
          <button onClick={() => setEditando(true)} className="h-10 rounded-xl px-3 text-sm font-bold ring-1 ring-slate-300 hover:bg-slate-100">
            ✎ Editar
          </button>
          <button
            onClick={() => setConfirmando(true)}
            className="h-10 rounded-xl px-3 text-sm font-bold text-rose-700 ring-1 ring-slate-300 hover:bg-rose-50"
            aria-label={`Eliminar ${p.nombre}`}
          >
            🗑
          </button>
        </span>
      )}
    </li>
  )
}

export default function EditorMenu({ localId, moneda, onAviso }) {
  const [productos, setProductos] = useState([])
  const [cargando, setCargando] = useState(true)
  const [error, setError] = useState(null)

  const cargar = useCallback(async () => {
    try {
      setProductos(ordenar(await obtenerProductos(localId)))
      setError(null)
    } catch (e) {
      setError(mensajeDeError(e))
    } finally {
      setCargando(false)
    }
  }, [localId])

  useEffect(() => {
    cargar()
  }, [cargar])

  const categorias = useMemo(() => [...new Set(productos.map((p) => p.categoria).filter(Boolean))], [productos])

  // Agrupado por categoría, en el orden del primer producto de cada una (igual que el menú del bot)
  const grupos = useMemo(() => {
    const g = new Map()
    productos.forEach((p) => {
      const c = p.categoria || 'Sin categoría'
      if (!g.has(c)) g.set(c, [])
      g.get(c).push(p)
    })
    return [...g.entries()]
  }, [productos])

  const agregar = async (datos) => {
    const orden = productos.length ? Math.max(...productos.map((p) => p.orden)) + 1 : 1
    const nuevo = await crearProducto({ ...datos, local: localId, orden })
    setProductos((prev) => ordenar([...prev, nuevo]))
    onAviso(`"${nuevo.nombre}" agregado al menú`)
  }

  const cambiar = async (p, cambios) => {
    try {
      const actualizado = await actualizarProducto(p.id, cambios)
      setProductos((prev) => ordenar(prev.map((x) => (x.id === p.id ? actualizado : x))))
    } catch (e) {
      if ('nombre' in cambios) throw e // el formulario de edición muestra el error
      onAviso(mensajeDeError(e), 'error')
    }
  }

  const eliminar = async (p) => {
    try {
      await eliminarProducto(p.id)
      setProductos((prev) => prev.filter((x) => x.id !== p.id))
      onAviso(`"${p.nombre}" eliminado`)
    } catch (e) {
      onAviso(mensajeDeError(e), 'error')
    }
  }

  /** Sube/baja dentro de su categoría. Renumera todo 1..n para que no haya empates. */
  const mover = async (p, delta) => {
    const lista = grupos.flatMap(([, items]) => items)
    const grupo = grupos.find(([, items]) => items.includes(p))[1]
    const vecino = grupo[grupo.indexOf(p) + delta]
    if (!vecino) return
    const i = lista.indexOf(p)
    const j = lista.indexOf(vecino)
    ;[lista[i], lista[j]] = [lista[j], lista[i]]
    const renumerada = lista.map((x, k) => ({ ...x, orden: k + 1 }))
    const cambiados = renumerada.filter((x) => productos.find((y) => y.id === x.id).orden !== x.orden)
    setProductos(renumerada)
    try {
      await Promise.all(cambiados.map((x) => actualizarProducto(x.id, { orden: x.orden })))
    } catch (e) {
      onAviso(mensajeDeError(e), 'error')
      cargar()
    }
  }

  return (
    <div className="space-y-6">
      <ImportarMenu localId={localId} moneda={moneda} onImportado={cargar} onAviso={onAviso} />

      <Seccion titulo="Agregar producto" descripcion="Los precios los usa el sistema para calcular los totales: el bot nunca los inventa.">
        <FormProducto categorias={categorias} onGuardar={agregar} textoBoton="+ Agregar al menú" />
      </Seccion>

      <Seccion
        titulo={`Menú (${productos.length} productos)`}
        descripcion="Marca como “Agotado” lo que no tengas hoy: el bot deja de ofrecerlo. Usa ▲▼ para ordenar."
      >
        {cargando && <p className="text-slate-400">Cargando…</p>}
        {error && <p className="font-semibold text-rose-700">⚠️ {error}</p>}
        {!cargando && productos.length === 0 && (
          <p className="rounded-xl bg-amber-50 px-4 py-6 text-center text-lg text-amber-900">
            Tu menú está vacío. Agrega tus productos arriba para que el bot pueda tomar pedidos.
          </p>
        )}
        {grupos.map(([categoria, items]) => (
          <div key={categoria}>
            <h4 className="mb-2 text-sm font-black uppercase tracking-wide text-slate-500">{categoria}</h4>
            <ul className="divide-y divide-slate-100 overflow-hidden rounded-xl ring-1 ring-slate-200">
              {items.map((p, k) => (
                <FilaProducto
                  key={p.id}
                  p={p}
                  primero={k === 0}
                  ultimo={k === items.length - 1}
                  categorias={categorias}
                  moneda={moneda}
                  onCambiar={cambiar}
                  onMover={mover}
                  onEliminar={eliminar}
                />
              ))}
            </ul>
          </div>
        ))}
      </Seccion>

      <ImagenesMenu localId={localId} onAviso={onAviso} />
    </div>
  )
}

