import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { fileURLToPath } from "node:url";

const desktopDirectory = path.dirname(fileURLToPath(import.meta.url));
const repositoryRoot = path.resolve(desktopDirectory, "..");

export default defineConfig({
  base: "./",
  root: "desktop",
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.join(repositoryRoot, "src"),
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
  },
  build: {
    target: "es2020",
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
  },
});
