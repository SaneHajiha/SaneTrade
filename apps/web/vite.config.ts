import { defineConfig } from "vite"

export default defineConfig({
  server: {
    proxy: {
      "/ready": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
      "/v1": "http://127.0.0.1:8000",
    },
  },
})
