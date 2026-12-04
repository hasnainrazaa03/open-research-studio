import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the API runs on :8000 and is proxied; in production FastAPI serves the built files.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: process.env.ORS_API_URL ?? "http://127.0.0.1:8000", changeOrigin: true } },
  },
});
