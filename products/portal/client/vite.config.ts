import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// The enterprise portal, served at / (each product under its own path, e.g. /ingestiq/).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": path.resolve(__dirname, "./src") },
  },
  server: {
    port: 5174,
    // The API and the products' paths go to the Python server, which serves the built products. Without it, a
    // product tile would open the portal again. Keep the list in step with the paths in @prooflix/ui's products.ts.
    proxy: { "^/(api|ingestiq|insightiq|settings|monitoring)(/|$)": "http://127.0.0.1:8000" },
  },
})
