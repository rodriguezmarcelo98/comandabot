import axios from 'axios'

const TOKEN_KEY = 'comandabot.token'

export const leerToken = () => {
  try {
    return localStorage.getItem(TOKEN_KEY)
  } catch {
    return null
  }
}

const guardarToken = (token) => {
  try {
    token ? localStorage.setItem(TOKEN_KEY, token) : localStorage.removeItem(TOKEN_KEY)
  } catch {
    /* almacenamiento bloqueado: la sesión dura lo que dure la pestaña */
  }
}

const api = axios.create({ baseURL: '/api', timeout: 15000 })

// Desbloqueo de Configuración: solo en memoria (recargar la página vuelve a bloquear)
let configToken = null
let configExpira = 0

export const configDesbloqueada = () => Boolean(configToken) && Date.now() < configExpira
export const segundosDesbloqueo = () => Math.max(0, Math.round((configExpira - Date.now()) / 1000))

export function bloquearConfig() {
  configToken = null
  configExpira = 0
}

/** Reingresa la contraseña: habilita los cambios de Configuración por unos minutos. */
export async function desbloquearConfig(password) {
  const { data } = await api.post('/auth/desbloquear-config/', { password })
  configToken = data.token
  configExpira = Date.now() + data.expira_en_segundos * 1000
}

// Cada request lleva el token del usuario: el backend filtra solo los pedidos de SUS locales.
api.interceptors.request.use((config) => {
  const token = leerToken()
  if (token) config.headers.Authorization = `Token ${token}`
  if (configToken) config.headers['X-Config-Token'] = configToken
  return config
})

// Estado de la conexión con el servidor: lo usa el aviso de "Sin conexión" (components/AvisoConexion.jsx).
// Sin respuesta (red caída, timeout) o 502/503/504 (el servidor se está reiniciando o actualizando) = sin conexión;
// cualquier otra respuesta, incluso un 4xx, significa que el servidor contestó.
let sinConexion = false
export const hayConexion = () => !sinConexion
const marcarConexion = (ok) => {
  if (sinConexion === !ok) return
  sinConexion = !ok
  window.dispatchEvent(new CustomEvent('comandabot:conexion', { detail: { ok } }))
}
const ESTADOS_SERVIDOR_CAIDO = [502, 503, 504]

api.interceptors.response.use(
  (res) => {
    marcarConexion(true)
    return res
  },
  (error) => {
    if (!axios.isCancel(error)) {
      marcarConexion(Boolean(error.response) && !ESTADOS_SERVIDOR_CAIDO.includes(error.response.status))
    }
    // Token vencido o revocado -> volver al login
    if (error.response?.status === 401) {
      guardarToken(null)
      bloquearConfig()
      window.dispatchEvent(new Event('comandabot:logout'))
    }
    // El desbloqueo de Configuración venció -> pedir la contraseña de nuevo
    if (error.response?.data?.code === 'config_bloqueada') {
      bloquearConfig()
      window.dispatchEvent(new Event('comandabot:config-bloqueada'))
    }
    return Promise.reject(error)
  },
)

/** Mensaje legible a partir de un error de axios/DRF. */
export function mensajeDeError(error) {
  const data = error.response?.data
  if (!error.response) return 'Sin conexión con el servidor'
  // El borde de Railway contesta 502/503/504 (con un JSON o HTML suyo) mientras la app se reinicia o se actualiza
  if ([502, 503, 504].includes(error.response.status)) return 'El servidor se está actualizando. Espera unos segundos e inténtalo de nuevo.'
  // Página de error de Django (HTML con DEBUG, o el 500 genérico): mostrarla tal cual llena la pantalla
  if (typeof data === 'string' && /^\s*<(!doctype|html)/i.test(data))
    return `Error del servidor (${error.response.status}). Revisa la consola de Django para ver el detalle.`
  if (typeof data === 'string') return data
  if (data?.detail) return data.detail
  if (data && typeof data === 'object') return Object.values(data).flat().join(' ')
  return `Error ${error.response.status}`
}

// --- Autenticación --------------------------------------------------------

export async function login(username, password) {
  const { data } = await api.post('/auth/token/', { username, password })
  guardarToken(data.token)
  return data.token
}

export function logout() {
  const token = leerToken()
  guardarToken(null)
  bloquearConfig()
  // Revoca el token también en el servidor (si falla la red, igual se cierra la sesión en este navegador)
  if (token) api.post('/auth/logout/', null, { headers: { Authorization: `Token ${token}` } }).catch(() => {})
}

// WhatsApp de soporte (SOPORTE_TELEFONO en el .env del servidor), se recibe junto con el usuario
let soporteTelefono = ''
export const telefonoSoporte = () => soporteTelefono

// App y configuración de Meta para "Conectar WhatsApp" (WHATSAPP_APP_ID / WHATSAPP_ES_CONFIG_ID del servidor)
let meta = { app_id: '', config_id: '' }
export const configMeta = () => meta

export const obtenerUsuario = () =>
  api.get('/me/').then((r) => {
    soporteTelefono = r.data.soporte_telefono || ''
    meta = r.data.meta || meta
    return r.data
  })

/** Mensajes del mes contra el tope del plan, y respuestas enviadas por la API (las que Meta cobra pasadas las gratis). */
export const obtenerUso = (localId) => api.get(`/locales/${localId}/uso/`).then((r) => r.data)

/**
 * Administración (solo superusuarios): métricas por local de un período.
 * `periodo` = { mes: 'AAAA-MM' } o { desde: 'AAAA-MM-DD', hasta: 'AAAA-MM-DD' } (ambos incluidos).
 */
export const obtenerResumenAdmin = (periodo) => api.get('/admin/resumen/', { params: periodo }).then((r) => r.data)

// --- Pedidos --------------------------------------------------------------

/** Pedidos pendientes de un local, del más antiguo al más nuevo. */
export const obtenerPedidosActivos = (localId) =>
  api
    .get('/ordenes/', { params: { local: localId, estado: 'activos', page_size: 200 } })
    .then((r) => r.data.results)

/**
 * Historial de pedidos cerrados.
 * filtros: { desde, hasta, estado: 'cerrados'|'retirado'|'enviado'|'cancelado', page }
 */
export const obtenerHistorial = (localId, filtros) =>
  api.get('/ordenes/', { params: { local: localId, page_size: 25, ...filtros } }).then((r) => r.data)

/** Total vendido, cantidad y desglose por estado con los mismos filtros del historial. */
export const obtenerResumen = (localId, { desde, hasta, estado }) =>
  api.get('/ordenes/resumen/', { params: { local: localId, desde, hasta, estado } }).then((r) => r.data)

/** Cierra (retirado/enviado/cancelado) o reabre (pendiente) un pedido. */
export const actualizarEstado = (ordenId, estado) =>
  api.patch(`/ordenes/${ordenId}/`, { estado }).then((r) => r.data)

/** Le avisa al cliente por WhatsApp "tu pedido está listo" (retiro) o "va en camino" (delivery). */
export const avisarPedido = (ordenId) => api.post(`/ordenes/${ordenId}/avisar/`).then((r) => r.data)

/**
 * Archivo del comprobante (imagen o PDF). Se pide con el token y se devuelve como Blob:
 * un <img src> directo no podría mandar la cabecera Authorization.
 */
export const obtenerArchivoComprobante = (comprobanteId) =>
  api.get(`/comprobantes/${comprobanteId}/archivo/`, { responseType: 'blob' }).then((r) => r.data)

/** Ticket de 32 columnas listo para impresora térmica (texto plano). */
export const obtenerTicket = (ordenId) =>
  api.post(`/ordenes/${ordenId}/imprimir/`, null, { responseType: 'text' }).then((r) => r.data)

// PROBAR-BOT (temporal): chat de prueba sin WhatsApp. Borrar junto con components/ProbarBot.jsx
export function simularMensaje(localId, { telefono, texto, nombre, archivo }) {
  const datos = new FormData()
  datos.append('telefono', telefono)
  datos.append('texto', texto)
  datos.append('nombre', nombre)
  if (archivo) datos.append('archivo', archivo)
  return api.post(`/locales/${localId}/simular/`, datos, { timeout: 120000 }).then((r) => r.data)
}

// --- Chats de WhatsApp ----------------------------------------------------

/** Conversaciones del local: primero las que necesitan atención, luego las más recientes. */
export const obtenerConversaciones = (localId) =>
  api.get('/conversaciones/', { params: { local: localId } }).then((r) => r.data)

/** Chats que necesitan a una persona (o atendidos por una persona con mensajes sin leer). */
export const obtenerAtencionPendiente = (localId) =>
  api.get('/conversaciones/atencion/', { params: { local: localId } }).then((r) => r.data)

export const obtenerConversacion = (clienteId) => api.get(`/conversaciones/${clienteId}/`).then((r) => r.data)

export const obtenerMensajes = (clienteId) => api.get(`/conversaciones/${clienteId}/mensajes/`).then((r) => r.data)

export const marcarLeido = (clienteId) => api.post(`/conversaciones/${clienteId}/leido/`)

/** Envía un WhatsApp escrito por una persona. Pausa el bot para ese cliente. */
export const responderCliente = (clienteId, texto) =>
  api.post(`/conversaciones/${clienteId}/responder/`, { texto }).then((r) => r.data)

/** Una persona toma la conversación (el bot deja de responder). */
export const tomarConversacion = (clienteId) => api.post(`/conversaciones/${clienteId}/tomar/`).then((r) => r.data)

/** Cierra el aviso y devuelve la conversación al bot. */
export const resolverConversacion = (clienteId) =>
  api.post(`/conversaciones/${clienteId}/resolver/`).then((r) => r.data)

export const obtenerArchivoMensaje = (mensajeId) =>
  api.get(`/mensajes/${mensajeId}/archivo/`, { responseType: 'blob' }).then((r) => r.data)

// --- Configuración del local ----------------------------------------------

export const obtenerLocal = (localId) => api.get(`/locales/${localId}/`).then((r) => r.data)

/** Guarda solo los campos enviados (PATCH). */
export const actualizarLocal = (localId, cambios) => api.patch(`/locales/${localId}/`, cambios).then((r) => r.data)

/**
 * Termina "Conectar WhatsApp": manda al servidor el código y los IDs que entregó el popup de Meta.
 * datos = { code, phone_number_id, waba_id, business_id, coexistencia }. Devuelve el resumen y el local actualizado.
 */
export const obtenerLegal = (localId) => api.get(`/locales/${localId}/legal/`).then((r) => r.data)

/** Acepta términos y contrato de encargo de datos (paso previo a conectar WhatsApp). Devuelve el estado actualizado. */
export const aceptarLegal = (localId, datos) => api.post(`/locales/${localId}/aceptar_legal/`, datos).then((r) => r.data)

export const conectarWhatsApp = (localId, datos) =>
  api.post(`/locales/${localId}/conectar_whatsapp/`, datos, { timeout: 60000 }).then((r) => r.data)

export const obtenerProductos = (localId) => api.get('/productos/', { params: { local: localId } }).then((r) => r.data)

export const crearProducto = (datos) => api.post('/productos/', datos).then((r) => r.data)

export const actualizarProducto = (id, cambios) => api.patch(`/productos/${id}/`, cambios).then((r) => r.data)

export const eliminarProducto = (id) => api.delete(`/productos/${id}/`)

// --- Menú desde fotos -------------------------------------------------------

/** Lee fotos/PDF de la carta con IA y devuelve los productos detectados (no guarda nada). */
export function importarMenu(localId, archivos, signal) {
  const datos = new FormData()
  archivos.forEach((a) => datos.append('archivos', a))
  return api.post(`/locales/${localId}/importar_menu/`, datos, { timeout: 120000, signal }).then((r) => r.data)
}

/** Guarda los productos revisados (crea nuevos, actualiza existentes por nombre). */
export const aplicarImportacion = (localId, productos) =>
  api.post(`/locales/${localId}/aplicar_importacion/`, { productos }).then((r) => r.data)

export const obtenerImagenesMenu = (localId) =>
  api.get('/imagenes-menu/', { params: { local: localId } }).then((r) => r.data)

export function subirImagenMenu(localId, archivo) {
  const datos = new FormData()
  datos.append('local', localId)
  datos.append('archivo', archivo)
  return api.post('/imagenes-menu/', datos, { timeout: 60000 }).then((r) => r.data)
}

export const eliminarImagenMenu = (id) => api.delete(`/imagenes-menu/${id}/`)

export const obtenerArchivoImagenMenu = (id) =>
  api.get(`/imagenes-menu/${id}/archivo/`, { responseType: 'blob' }).then((r) => r.data)
