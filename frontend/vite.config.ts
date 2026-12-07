import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://localhost:8000" } },
  // The server forbids inline scripts, styles-as-data and remote assets, so keep everything as files.
  build: { assetsInlineLimit: 0 },
});
