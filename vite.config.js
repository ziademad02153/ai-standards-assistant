import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The interface source is in frontend/. In development it runs on Vite (http://localhost:5173) and
// every /api call goes to the Python server; `npm run build` writes the finished site to
// frontend/dist, which the Python server serves on its own port (run.bat).
export default defineConfig({
  root: 'frontend',
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { '/api': { target: 'http://127.0.0.1:8900', changeOrigin: true } },
  },
  build: { outDir: 'dist', emptyOutDir: true },
});
