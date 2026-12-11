import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run dev` sends API calls to the web container from `docker compose up`.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8095" } },
});
