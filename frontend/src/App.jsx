import { useCallback, useEffect, useState } from 'react'
import { actualizarEstado, avisarPedido, leerToken, logout, mensajeDeError, obtenerTicket, obtenerUsuario } from './api'
import Administracion from './components/Administracion'
import AvisoConexion from './components/AvisoConexion'
import Chats from './components/Chats'
import ContadorUso from './components/ContadorUso'
import ConfigProtegida from './components/config/ConfigProtegida'
import Configuracion from './components/config/Configuracion'
import Historial from './components/Historial'
import Login from './components/Login'
import PedidosActivos from './components/PedidosActivos'
import ProbarBot from './components/ProbarBot' // PROBAR-BOT (temporal)
import Sidebar from './components/Sidebar'
import Toast from './components/Toast'
import { useAtencion } from './hooks/useAtencion'
import { useCampana } from './hooks/useCampana'
import { usePedidosActivos } from './hooks/usePedidosActivos'
import { ESTADOS, nombreCliente } from './utils'

const LOCAL_KEY = 'comandabot.local'
const VISTA_KEY = 'comandabot.vista'

const leer = (k) => {
  try {
    return localStorage.getItem(k)
  } catch {
    return null
  }
}
const guardar = (k, v) => {
  try {
    localStorage.setItem(k, v)
  } catch {
    /* sin persistencia */
  }
}

// Letra para que las 32 columnas del ticket llenen el ancho imprimible del rollo (48 mm en 58, 72 mm en 80)
const LETRA_TICKET = { 58: '2.25mm', 80: '3.4mm' }

function imprimirTicket(pedido, anchoPapel) {
  // La ventana se abre en el mismo clic (si no, el navegador la bloquea) y se llena al llegar el ticket
  const ventana = window.open('', '_blank', 'width=380,height=640')
  if (!ventana) return Promise.reject(new Error('El navegador bloqueó la ventana de impresión'))
  ventana.document.write('<p style="font-family:sans-serif">Cargando ticket…</p>')
  return obtenerTicket(pedido.id).then((texto) => {
    ventana.document.open()
    ventana.document.write(
      `<title>Pedido #${pedido.numero}</title>
       <style>@page{margin:2mm}body{margin:0}pre{font:600 ${LETRA_TICKET[anchoPapel] ?? LETRA_TICKET[80]}/1.3 ui-monospace,monospace;margin:0;white-space:pre-wrap}</style>
       <pre></pre>`,
    )
    ventana.document.querySelector('pre').textContent = texto
    ventana.document.close()
    ventana.focus()
    ventana.print()
  })
}

function Panel({ onSalir }) {
  const [usuario, setUsuario] = useState(null)
  const [errorUsuario, setErrorUsuario] = useState(null)
  const [localId, setLocalId] = useState(() => Number(leer(LOCAL_KEY)) || null)
  // Configuración no se recuerda: al recargar, el tablet vuelve a Pedidos activos
  const [vista, setVista] = useState(() => (leer(VISTA_KEY) === 'config' ? null : leer(VISTA_KEY)) || 'activos')
  const [toast, setToast] = useState(null)

  const [chatClienteId, setChatClienteId] = useState(null)

  // PROBAR-BOT (temporal): si la pestaña quedó guardada de antes y el servidor ya no la habilita, volver a Pedidos activos
  useEffect(() => {
    if (usuario && vista === 'probar' && !usuario.meta?.simulacion) setVista('activos')
  }, [usuario, vista])

  const campana = useCampana()
  // Sonido distinto para cada aviso: campana = pedido nuevo, alerta = un cliente necesita a una persona
  const activos = usePedidosActivos(localId, { onNuevos: () => campana.sonar('pedido') })
  const atencion = useAtencion(localId, { onNuevo: () => campana.sonar('atencion') })
  const refrescarAtencion = atencion.refrescar

  const cargarUsuario = useCallback(() => {
    obtenerUsuario()
      .then((u) => {
        setUsuario(u)
        // Si el local guardado ya no es accesible, usar el primero
        setLocalId((actual) => (u.locales.some((l) => l.id === actual) ? actual : (u.locales[0]?.id ?? null)))
      })
      .catch((e) => setErrorUsuario(mensajeDeError(e)))
  }, [])

  useEffect(() => {
    cargarUsuario()
  }, [cargarUsuario])

  useEffect(() => {
    const n = activos.pedidos.length
    const a = atencion.pendientes.length
    const partes = [a && `🙋${a}`, n && `(${n}) Pedidos`].filter(Boolean)
    document.title = partes.length ? `${partes.join(' ')} · ComandaBot` : 'ComandaBot · Panel'
  }, [activos.pedidos.length, atencion.pendientes.length])

  const cambiarLocal = (id) => {
    setLocalId(id)
    guardar(LOCAL_KEY, id)
  }
  const cambiarVista = (v) => {
    setVista(v)
    guardar(VISTA_KEY, v)
  }
  // Administración es solo para superusuarios: si quedó guardada en otro usuario, vuelve a Pedidos activos
  useEffect(() => {
    if (usuario && !usuario.es_admin && vista === 'admin') {
      setVista('activos')
      guardar(VISTA_KEY, 'activos')
    }
  }, [usuario, vista])

  // Desde Administración: ir al panel de ese local
  const abrirLocal = (id) => {
    cambiarLocal(id)
    cambiarVista('activos')
  }
  const abrirChat = (clienteId) => {
    setChatClienteId(clienteId)
    cambiarVista('chats')
  }
  // Refresca avisos y pedidos (la marca 🙋 de las tarjetas) después de responder/resolver
  const alCambiarChat = useCallback(() => {
    refrescarAtencion()
    activos.refrescar()
  }, [refrescarAtencion, activos.refrescar])

  const cerrarToast = useCallback(() => setToast(null), [])
  // Estable entre renders: Configuración la usa en dependencias de efectos
  const avisar = useCallback((mensaje, tipo) => setToast({ mensaje, tipo, duracion: 3000 }), [])
  const mostrarError = (e) => setToast({ tipo: 'error', mensaje: mensajeDeError(e) })

  const reabrir = async (pedido) => {
    try {
      await actualizarEstado(pedido.id, 'pendiente')
      activos.marcarVisto(pedido.id)
      activos.refrescar()
      setToast({ mensaje: `Pedido #${pedido.numero} volvió a pendientes`, duracion: 3000 })
    } catch (e) {
      mostrarError(e)
    }
  }

  /** Cierra el caso: la tarjeta desaparece al instante y se ofrece deshacer. */
  const cerrarPedido = async (pedido, estado) => {
    activos.quitar(pedido.id)
    try {
      await actualizarEstado(pedido.id, estado)
      setToast({
        mensaje: `Pedido #${pedido.numero} → ${ESTADOS[estado].label}`,
        accion: { label: 'Deshacer', fn: () => reabrir(pedido) },
      })
    } catch (e) {
      mostrarError(e)
      activos.refrescar() // vuelve a mostrar la tarjeta si no se pudo cerrar
    }
  }

  /** "Pedido listo" / "Va en camino": avisa al cliente por WhatsApp; el pedido sigue en el tablero. */
  const avisarCliente = async (pedido) => {
    try {
      const r = await avisarPedido(pedido.id)
      const quien = pedido.cliente.nombre?.split(' ')[0] || 'al cliente'
      const aviso =
        pedido.tipo_entrega === 'delivery'
          ? `🛵 Le avisamos a ${quien} que su pedido #${pedido.numero} va en camino`
          : `📣 Le avisamos a ${quien} que su pedido #${pedido.numero} está listo`
      // Local sin WhatsApp conectado (o envío desactivado): el aviso quedó solo en el chat del panel
      setToast({ mensaje: r.solo_en_chat ? `${aviso} (no salió por WhatsApp: ${r.motivo})` : aviso, duracion: 4000 })
    } catch (e) {
      mostrarError(e)
    } finally {
      activos.refrescar()
    }
  }

  const imprimir = (pedido) => imprimirTicket(pedido, local?.ancho_papel).catch(mostrarError)

  if (errorUsuario) {
    return <p className="p-10 text-center text-xl text-rose-700">No se pudo cargar el usuario: {errorUsuario}</p>
  }
  if (usuario && usuario.locales.length === 0) {
    return (
      <div className="p-10 text-center text-xl">
        Tu usuario no tiene locales asignados. Pídele al administrador que te agregue a uno.
        <button onClick={onSalir} className="ml-3 underline">
          Salir
        </button>
      </div>
    )
  }

  const local = usuario?.locales.find((l) => l.id === localId)
  const moneda = local?.moneda ?? 'CLP'

  return (
    <div className="flex min-h-full flex-col lg:h-full lg:flex-row">
      <Sidebar
        usuario={usuario}
        localId={localId}
        onCambiarLocal={cambiarLocal}
        vista={vista}
        onCambiarVista={cambiarVista}
        cantidadActivos={activos.pedidos.length}
        cantidadAtencion={atencion.pendientes.length}
        campana={campana}
        conexion={{ error: activos.error, ultimaActualizacion: activos.ultimaActualizacion }}
        onSalir={onSalir}
      />

      <main className="min-w-0 flex-1 px-4 py-6 lg:overflow-y-auto lg:px-8">
        {campana.bloqueado && (
          <button
            onClick={() => campana.probar('pedido')}
            className="mb-6 w-full rounded-2xl bg-amber-400 px-5 py-4 text-left text-xl font-black text-slate-900 shadow-md hover:bg-amber-300"
          >
            🔔 Toca aquí para activar el sonido de pedidos nuevos
            <span className="block text-base font-semibold">El navegador no permite sonar hasta que toques la pantalla.</span>
          </button>
        )}

        {/* En la vista de chats no hace falta: la lista ya los marca en rojo */}
        {atencion.pendientes.length > 0 && vista !== 'chats' && (
          <div className="mb-6 space-y-2">
            {atencion.pendientes.map((c) => (
              <button
                key={c.id}
                onClick={() => abrirChat(c.id)}
                className="flex w-full items-center justify-between gap-4 rounded-2xl bg-rose-600 px-5 py-3 text-left text-white shadow-md hover:bg-rose-700"
              >
                <span className="min-w-0">
                  <span className="block truncate text-xl font-black">
                    🙋 {nombreCliente(c)}
                    {c.no_leidos > 0 && ` · ${c.no_leidos} mensaje${c.no_leidos > 1 ? 's' : ''} sin leer`}
                  </span>
                  <span className="block truncate text-base font-semibold text-rose-100">
                    {c.necesita_humano ? c.motivo_atencion || 'Necesita atención' : 'Te escribió mientras lo atiendes'}
                  </span>
                </span>
                <span className="shrink-0 rounded-xl bg-white px-4 py-2 text-lg font-black text-rose-700">Responder</span>
              </button>
            ))}
          </div>
        )}

        <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
          <h2 className="text-3xl font-black tracking-tight">
            {{ activos: 'Pedidos activos', historial: 'Historial de pedidos', chats: 'Chats de WhatsApp', config: 'Configuración', admin: '📊 Administración', probar: '🧪 Probar bot' /* PROBAR-BOT (temporal) */ }[vista]}
            {local && vista !== 'admin' && <span className="ml-3 text-xl font-semibold text-slate-400">{local.nombre}</span>}
          </h2>
          {localId && vista !== 'admin' && <ContadorUso key={localId} localId={localId} nombreLocal={local?.nombre ?? ''} />}
        </div>

        {vista === 'admin' && usuario?.es_admin ? (
          <Administracion onAbrirLocal={abrirLocal} />
        ) : localId &&
          (vista === 'activos' ? (
            <PedidosActivos
              pedidos={activos.pedidos}
              cargando={activos.cargando}
              error={activos.error}
              destacados={activos.destacados}
              moneda={moneda}
              onCerrar={cerrarPedido}
              onAvisar={avisarCliente}
              onImprimir={imprimir}
              onAbrirChat={abrirChat}
            />
          ) : vista === 'config' ? (
            <ConfigProtegida usuario={usuario?.usuario} onSalir={() => cambiarVista('activos')}>
              <Configuracion
                key={localId}
                localId={localId}
                moneda={moneda}
                onAviso={avisar}
                onLocalActualizado={cargarUsuario}
              />
            </ConfigProtegida>
          ) : vista === 'probar' && usuario?.meta?.simulacion ? ( // PROBAR-BOT (temporal)
            <ProbarBot key={localId} localId={localId} />
          ) : vista === 'chats' ? (
            <Chats localId={localId} clienteId={chatClienteId} onSeleccionar={setChatClienteId} onCambio={alCambiarChat} />
          ) : (
            <Historial localId={localId} moneda={moneda} onReabrir={reabrir} />
          ))}
      </main>

      <Toast toast={toast} onCerrar={cerrarToast} />
    </div>
  )
}

export default function App() {
  const [autenticado, setAutenticado] = useState(() => Boolean(leerToken()))

  useEffect(() => {
    const salir = () => setAutenticado(false)
    window.addEventListener('comandabot:logout', salir)
    return () => window.removeEventListener('comandabot:logout', salir)
  }, [])

  return (
    <>
      <AvisoConexion />
      {autenticado ? (
        <Panel
          onSalir={() => {
            logout()
            setAutenticado(false)
          }}
        />
      ) : (
        <Login onLogin={() => setAutenticado(true)} />
      )}
    </>
  )
}
