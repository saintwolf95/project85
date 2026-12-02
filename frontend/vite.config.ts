import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      input: {
        app: fileURLToPath(new URL('./index.html', import.meta.url)),
        microsoft: fileURLToPath(new URL('./powerbi-auth.html', import.meta.url)),
      },
    },
  },
  server: {
    port: 4000,
  }
})
