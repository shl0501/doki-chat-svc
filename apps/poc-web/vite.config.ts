import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import { resolveLocalLiveProxy } from './src/config/localLiveProxy.js'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const proxy = resolveLocalLiveProxy(loadEnv(mode, process.cwd(), ''))

  return {
    plugins: [react()],
    server: proxy
      ? {
          proxy: {
            '/api': {
              target: proxy.target,
              changeOrigin: true,
              rewrite: proxy.rewrite,
              headers: proxy.headers,
            },
          },
        }
      : undefined,
  }
})
