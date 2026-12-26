import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../../genii_code/api/web", emptyOutDir: true, chunkSizeWarningLimit: 6000 },
  // `npm run dev` talks to a running `genii-code serve`.
  server: { proxy: { "/api": { target: "http://127.0.0.1:8765", ws: true, changeOrigin: true } } },
});
