import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src")
    }
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      // 联调 Python 版 Agent 时设 AGENT_PROXY_TARGET=http://localhost:9091，不设就全部走 Java
      ...(process.env.AGENT_PROXY_TARGET
        ? { "/api/ragent/agent/v1": { target: process.env.AGENT_PROXY_TARGET, changeOrigin: true } }
        : {}),
      "/api": {
        target: "http://localhost:9090",
        changeOrigin: true,
        secure: false
      }
    }
  }
});
