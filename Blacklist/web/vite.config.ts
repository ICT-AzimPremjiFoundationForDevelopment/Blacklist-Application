import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The API sets an httpOnly session cookie, so requests must be
    // same-origin in the browser's eyes. Proxying /api through the dev server
    // means the cookie behaves in development exactly as it will in
    // production, where one host serves both.
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: false,
      },
    },
  },
});
