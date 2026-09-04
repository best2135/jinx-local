import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const siteDirectory = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  root: siteDirectory,
  base: "./",
  // Keep acquisition assets (when verified) inside the static-site target.
  // Never copy the repository-wide public/ directory into the app or site.
  publicDir: path.join(siteDirectory, "public"),
  build: {
    outDir: path.join(siteDirectory, "dist"),
    emptyOutDir: true,
    modulePreload: { polyfill: false },
    target: "es2020",
    sourcemap: false,
  },
  server: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
  },
});
