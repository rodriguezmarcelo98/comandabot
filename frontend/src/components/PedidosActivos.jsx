import { useEffect, useState } from 'react'
import { minutosDesde } from '../utils'
import TarjetaPedido from './TarjetaPedido'

// Mismo color que la etiqueta de cada tarjeta (TarjetaPedido): violeta = retiro, azul = delivery
const COLUMNAS = [
  { tipo: 'retiro', titulo: '🏪 Para retirar', vacio: 'Nada para retirar', color: 'text-violet-800', chip: 'bg-violet-600' },
  { tipo: 'delivery', titulo: '🛵 Delivery', vacio: 'Nada para enviar', color: 'text-sky-800', chip: 'bg-sky-600' },
]

/**
 * Tablero de pedidos pendientes, en dos columnas según el tipo de entrega.
 * Los datos llegan por props desde usePedidosActivos (polling en App), así la
 * campana sigue funcionando aunque se esté mirando otra vista.
 */
export default function PedidosActivos({ pedidos, cargando, error, destacados, moneda, onCerrar, onAvisar, onImprimir, onAbrirChat }) {
  // Reloj para refrescar "hace X min" sin pedirle nada a la API
  const [ahora, setAhora] = useState(Date.now())
  useEffect(() => {
    const t = setInterval(() => setAhora(Date.now()), 30_000)
    return () => clearInterval(t)
  }, [])

  if (cargando) {
    return <p className="p-10 text-center text-2xl text-slate-400">Cargando pedidos…</p>
  }

  return (
    <div className="space-y-4">
      {error && (
        <p className="rounded-2xl bg-rose-100 px-5 py-4 text-lg font-semibold text-rose-800">
          ⚠️ {error}. Se reintenta automáticamente; los pedidos de abajo pueden no estar al día.
        </p>
      )}

      {pedidos.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-3xl border-4 border-dashed border-slate-300 px-6 py-24 text-center">
          <p className="text-6xl">🎉</p>
          <p className="mt-4 text-3xl font-black text-slate-700">Sin pedidos pendientes</p>
          <p className="mt-2 text-xl text-slate-500">Los pedidos nuevos aparecen solos y suena la campana.</p>
        </div>
      ) : (
        <div className="grid gap-6 xl:grid-cols-2">
          {COLUMNAS.map((col) => {
            const deColumna = pedidos.filter((p) => p.tipo_entrega === col.tipo)
            return (
              <section key={col.tipo} className="min-w-0">
                <h2 className={`mb-3 flex items-center gap-3 text-2xl font-black ${col.color}`}>
                  {col.titulo}
                  <span className={`rounded-full px-3 py-0.5 text-lg text-white ${col.chip}`}>{deColumna.length}</span>
                </h2>
                {deColumna.length === 0 ? (
                  <p className="rounded-2xl bg-white/60 px-5 py-8 text-center text-xl text-slate-400 ring-1 ring-slate-200">
                    {col.vacio}
                  </p>
                ) : (
                  <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
                    {deColumna.map((pedido) => (
                      <TarjetaPedido
                        key={pedido.id}
                        pedido={pedido}
                        moneda={moneda}
                        minutos={minutosDesde(pedido.creado, ahora)}
                        destacado={destacados.has(pedido.id)}
                        onCerrar={onCerrar}
                        onAvisar={onAvisar}
                        onImprimir={onImprimir}
                        onAbrirChat={onAbrirChat}
                      />
                    ))}
                  </div>
                )}
              </section>
            )
          })}
        </div>
      )}
    </div>
  )
}
