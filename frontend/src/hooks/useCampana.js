import { useCallback, useEffect, useRef, useState } from 'react'

const PREF_KEY = 'comandabot.sonido'

// Un sonido por tipo de aviso, para reconocerlos sin mirar la pantalla
export const SONIDOS = {
  pedido: { url: `${import.meta.env.BASE_URL}campana.wav`, label: 'Pedido nuevo' }, // campana "ding-ding-dong"
  atencion: { url: `${import.meta.env.BASE_URL}alerta.wav`, label: 'Cliente pide una persona' }, // llamado "ta-TÁ ta-TÁ"
}

function leerPreferencia() {
  try {
    return localStorage.getItem(PREF_KEY) !== 'off'
  } catch {
    return true
  }
}

// WAV de 0,05 s en silencio: sirve para probar el permiso de audio sin que se escuche nada
function urlSilencio() {
  const muestras = 400
  const buf = new ArrayBuffer(44 + muestras)
  const v = new DataView(buf)
  const texto = (pos, s) => [...s].forEach((c, i) => v.setUint8(pos + i, c.charCodeAt(0)))
  texto(0, 'RIFF')
  v.setUint32(4, 36 + muestras, true)
  texto(8, 'WAVEfmt ')
  v.setUint32(16, 16, true) // tamaño del bloque fmt
  v.setUint16(20, 1, true) // PCM
  v.setUint16(22, 1, true) // mono
  v.setUint32(24, 8000, true) // muestras por segundo
  v.setUint32(28, 8000, true) // bytes por segundo
  v.setUint16(32, 1, true)
  v.setUint16(34, 8, true) // 8 bits
  texto(36, 'data')
  v.setUint32(40, muestras, true)
  for (let i = 0; i < muestras; i++) v.setUint8(44 + i, 128) // 128 = silencio en 8 bits
  return URL.createObjectURL(new Blob([buf], { type: 'audio/wav' }))
}

/** ¿El navegador deja reproducir audio sin que el usuario haya tocado la página? */
async function puedeSonarSinToque() {
  if (navigator.userActivation?.hasBeenActive) return true
  // Firefox lo informa directo
  if (typeof navigator.getAutoplayPolicy === 'function') {
    try {
      return navigator.getAutoplayPolicy('mediaelement') === 'allowed'
    } catch {
      /* sigue con la prueba */
    }
  }
  // El resto: intentar reproducir el silencio (sin muted, para que cuente como audio real)
  const url = urlSilencio()
  const a = new Audio(url)
  try {
    await a.play()
    a.pause()
    return true
  } catch {
    return false
  } finally {
    URL.revokeObjectURL(url)
  }
}

/**
 * Sonidos del panel: campana de pedido nuevo y alerta de atención humana.
 * Los navegadores bloquean el audio hasta que el usuario interactúa con la página
 * (un clic o una tecla). `bloqueado` avisa a la UI para que pida ese primer toque.
 */
export function useCampana() {
  const audiosRef = useRef({})
  const [activado, setActivado] = useState(leerPreferencia)
  // Arranca en false: el aviso sale solo si la prueba de abajo confirma que el navegador bloquea
  const [bloqueado, setBloqueado] = useState(false)

  // Al entrar se comprueba si el navegador deja sonar sin un toque previo (Firefox con
  // "Permitir audio", Chrome en sitios muy usados o en app instalada). Si lo deja, no hay aviso.
  useEffect(() => {
    let vigente = true
    puedeSonarSinToque().then((puede) => {
      // Si justo tocó la pantalla mientras se probaba, ya quedó desbloqueado
      if (vigente && !puede && !navigator.userActivation?.hasBeenActive) setBloqueado(true)
    })
    return () => {
      vigente = false
    }
  }, [])

  const reproducir = useCallback((tipo = 'pedido') => {
    const a = (audiosRef.current[tipo] ??= new Audio(SONIDOS[tipo].url))
    a.currentTime = 0
    return a
      .play()
      .then(() => setBloqueado(false))
      .catch(() => setBloqueado(true))
  }, [])

  // El primer clic/tecla en cualquier parte de la página desbloquea el audio.
  // Se usa 'click' y no 'pointerdown': el aviso desaparece recién cuando el clic ya llegó
  // a su botón; con pointerdown el layout se movía y el primer toque caía en otro lado.
  useEffect(() => {
    if (!bloqueado) return
    const desbloquear = () => setBloqueado(false)
    window.addEventListener('click', desbloquear, { once: true })
    window.addEventListener('keydown', desbloquear, { once: true })
    return () => {
      window.removeEventListener('click', desbloquear)
      window.removeEventListener('keydown', desbloquear)
    }
  }, [bloqueado])

  const sonar = useCallback(
    (tipo = 'pedido') => {
      if (activado) reproducir(tipo)
    },
    [activado, reproducir],
  )

  const alternar = useCallback(() => {
    setActivado((prev) => {
      const nuevo = !prev
      try {
        localStorage.setItem(PREF_KEY, nuevo ? 'on' : 'off')
      } catch {
        /* sin persistencia */
      }
      if (nuevo) reproducir() // al activarlo, se escucha una muestra
      return nuevo
    })
  }, [reproducir])

  return { activado, bloqueado: activado && bloqueado, sonar, probar: reproducir, alternar }
}
