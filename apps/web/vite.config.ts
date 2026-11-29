import { defineConfig } from 'vite'

const api = process.env.READING_API_ORIGIN || 'http://127.0.0.1:8000'
const proxy = { '/api': api }

export default defineConfig({
  server: { host: '127.0.0.1', strictPort: true, proxy },
  preview: { host: '127.0.0.1', strictPort: true, proxy },
})
