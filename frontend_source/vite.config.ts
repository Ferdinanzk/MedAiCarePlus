import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    // Vite's own default, and Chrome 88 for the dashboard on Kebbi (postcss.config.js)
    target: ['chrome88', 'edge111', 'firefox114', 'safari16.4'],
  },
})
