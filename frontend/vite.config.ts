import react from '@vitejs/plugin-react';
import tailwind from '@tailwindcss/vite';
import { defineConfig } from 'vite';

export default defineConfig({
  plugins: [react(), tailwind()],
  server: {
    host: '127.0.0.1',
    proxy: {
      '^/api/(?:(?:health|metrics|network|transactions|alerts|proofs)|investigation/events(?:/[^/?]+(?:/execution)?)?|audit/(?:summary|proofs(?:/0x[0-9a-f]{64}(?:/(?:evidence|chain))?)?)|ml/(?:model|evaluation|datasets|features|explainability|shift|quality|coverage|explanations/[^/?]+)|infrastructure/(?:topology|status|performance)|proofs/0x[0-9a-f]{64}/verify|lab/(?:wallets(?:/0x[0-9a-fA-F]{40})?|runs(?:/[0-9a-fA-F-]{36})?))(?:\\?|$)': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
  build: {
    // The production CSP allows same-origin files only, so nothing may become a data: URL.
    assetsInlineLimit: 0,
    rollupOptions: {
      output: {
        manualChunks: {
          charts: ['recharts', 'd3'],
        },
      },
    },
  },
});
