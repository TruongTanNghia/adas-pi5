import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Build ra adas/static để FastAPI phục vụ trực tiếp (Pi không cần Node.js).
// Dev trên PC: npm run dev  (proxy về backend đang chạy ở PI_HOST)
const PI = process.env.PI_HOST || "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../adas/static", emptyOutDir: true },
  server: {
    proxy: {
      "/api": PI,
      "/stream.mjpg": PI,
      "/snapshot.jpg": PI,
      "/ws": { target: PI.replace("http", "ws"), ws: true },
    },
  },
});
