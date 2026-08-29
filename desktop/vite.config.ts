import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { fileURLToPath } from "node:url";

const desktopDirectory = path.dirname(fileURLToPath(import.meta.url));
const repositoryRoot = path.resolve(desktopDirectory, "..");

export default defineConfig({
  base: "./",
  root: "desktop",
  // Keep the desktop shell on the repository's single public asset source.
  // This makes /landing/grid.svg available to the desktop build without
  // copying a second, potentially stale landing asset tree.
  publicDir: path.join(repositoryRoot, "public"),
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
