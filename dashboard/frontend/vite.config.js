import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    host: true,
    strictPort: true,
    hmr: {
      // When the dev server is reached through a tunnel/port-forward (VS Code
      // Remote, Codespaces, gcloud), Vite's default HMR WebSocket URL can't
      // be auto-detected. Pinning clientPort to the same port the browser
      // already uses keeps the page from hanging on a failed ws handshake.
      clientPort: 5173,
    },
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
