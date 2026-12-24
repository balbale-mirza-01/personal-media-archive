import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath, URL } from "node:url";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    // Phase 7: proxy API calls to the Django dev server (run it on :8000).
    // Override with VITE_PROXY_TARGET for a different host/port.
    proxy: {
      "/api": {
        target: process.env.VITE_PROXY_TARGET || "http://localhost:8000",
        changeOrigin: true,
        // Tells the backend where a request really came from: disk
        // endpoints only answer this computer.
        xfwd: true,
      },
    },
  },
});
