import process from 'node:process'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'
import { netlifyHeaders, securityHeaders } from './securityHeaders.js'

export default defineConfig(({ mode }) => {
  const headers = securityHeaders(loadEnv(mode, process.cwd(), 'VITE_'));
  return {
    plugins: [react(), {
      name: 'techgear-production-security-headers',
      apply: 'build',
      generateBundle() {
        this.emitFile({ type: 'asset', fileName: '_headers', source: netlifyHeaders(headers) });
      },
    }],
    preview: { headers },
    // Development HMR needs its own scripts and websocket; production policy
    // is exercised with vite preview, not the development server.
    server: {
      host: '0.0.0.0',
      allowedHosts: ['motherboard-given-mins-electron.trycloudflare.com'],
    },
  };
})
