import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Desarrollo: `npm run dev` en :5173, con proxy de /api hacia Django (:8010).
// Producción: `npm run build` compila dentro de la app de Django y se sirve en /panel/.
export default defineConfig(({ command }) => ({
  plugins: [react(), tailwindcss()],
  base: command === 'build' ? '/static/panel/' : '/',
  server: {
    proxy: {
      '/api': process.env.API_URL || 'http://localhost:8010',
    },
  },
  build: {
    outDir: '../comandas/static/panel',
    emptyOutDir: true,
  },
}))
