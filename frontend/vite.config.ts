import { defineConfig } from 'vitest/config';
import { fileURLToPath, URL } from 'node:url';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// The backend it talks to: AE3GIS_API=http://localhost:8001 npm run dev -- --port 5174
const API = process.env.AE3GIS_API ?? 'http://localhost:8000';

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api/v1/topologies/ws': {
        target: API.replace('http', 'ws'),
        ws: true,
      },
      // An agent run's live stream (it can sit quiet while a tool waits).
      '/api/v1/agent/ws': {
        target: API.replace('http', 'ws'),
        ws: true,
      },
      // MCP (external agents): a tool call can wait on a deploy for minutes.
      '/api/v1/mcp': {
        target: API,
        timeout: 900000,
        proxyTimeout: 900000,
      },
      // Live pcap streams can sit idle for a long time: no proxy timeout.
      '^/api/v1/captures/[^/]+/pcap': {
        target: API,
      },
      // A dataset bundle streams for as long as its pcaps take.
      '^/api/v1/datasets/builds/[^/]+/download': {
        target: API,
      },
      '/api': {
        target: API,
        timeout: 300000,
        proxyTimeout: 300000,
      },
    },
  },
  build: {
    chunkSizeWarningLimit: 700,
    rollupOptions: {
      output: {
        manualChunks: {
          react: ['react', 'react-dom', 'react-router'],
          flow: ['@xyflow/react', '@dagrejs/dagre'],
          ui: ['radix-ui', 'cmdk', 'sonner', 'lucide-react', 'react-resizable-panels'],
          forms: ['react-hook-form', 'zod', '@hookform/resolvers'],
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    include: ['src/**/*.test.{ts,tsx}'], // e2e/ is Playwright's
    setupFiles: ['./src/test/setup.ts'],
    // Only the theme files, which tests read as text (themes.test.ts).
    css: { include: [/src\/styles\/themes\//] },
  },
});
