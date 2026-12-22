import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

export default defineConfig({
  // served under /monitoring/; the portal is at /
  base: "/monitoring/",
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": path.resolve(__dirname, "./src") },
  },
  server: {
    port: 5177,
    // Everything outside /monitoring/ (the API, the portal's sign-in at /, the other products) goes to the Python
    // server, which serves the built portal and products. Without it, / would redirect back here and loop.
    proxy: { "^/(?!monitoring(/|$))": "http://127.0.0.1:8000" },
  },
})
