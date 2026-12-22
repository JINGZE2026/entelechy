import { readFileSync } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const pkg = JSON.parse(
  readFileSync(new URL("./package.json", import.meta.url), "utf-8")
) as { version: string };

// Tauri expects a fixed dev port; the production bundle is emitted to ../dist
// and consumed by the Rust shell (src-tauri).
export default defineConfig({
  plugins: [react()],
  // Single source of truth for the version shown in the UI.
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  // Relative base so the built bundle works when opened from any path
  // (file://, preview panel, or a sub-path static host).
  base: "./",
  // Tauri CLI will inject env; don't clear so logs stay visible during dev.
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: "localhost",
  },
  build: {
    outDir: "dist",
    target: "es2021",
    sourcemap: false,
    rollupOptions: {
      output: {
        // Keep large, slow-changing dependencies out of the application
        // bundle. This improves repeat-load caching and prevents one monolithic
        // chunk from delaying the desktop/mobile shell.
        manualChunks(id) {
          if (!id.includes("node_modules")) return undefined;
          if (
            id.includes("/react/") ||
            id.includes("/react-dom/") ||
            id.includes("/scheduler/")
          ) {
            return "react-vendor";
          }
          if (id.includes("highlight.js")) return "syntax-highlight";
          if (
            id.includes("react-markdown") ||
            id.includes("remark-") ||
            id.includes("rehype-") ||
            id.includes("/unified/") ||
            id.includes("/micromark") ||
            id.includes("/mdast-") ||
            id.includes("/hast-")
          ) {
            return "markdown-vendor";
          }
          if (id.includes("@tauri-apps")) return "tauri-vendor";
          return "vendor";
        },
      },
    },
  },
});
