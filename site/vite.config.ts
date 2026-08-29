import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const siteDirectory = path.dirname(fileURLToPath(import.meta.url));
const repositoryRoot = path.resolve(siteDirectory, "..");

export default defineConfig({
  root: siteDirectory,
  base: "./",
  publicDir: path.join(repositoryRoot, "public"),
  build: {
    outDir: path.join(siteDirectory, "dist"),
    emptyOutDir: true,
    target: "es2020",
    sourcemap: false,
  },
  server: {
    host: "127.0.0.1",
    port: 4173,
    strictPort: true,
  },
});
