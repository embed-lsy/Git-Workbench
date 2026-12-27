import { resolve } from "node:path";
import { defineConfig } from "vite";

export default defineConfig({
  root: resolve(__dirname, "src/webview"),
  build: {
    outDir: resolve(__dirname, "dist/webview"),
    emptyOutDir: true,
    cssCodeSplit: false,
    rollupOptions: {
      input: resolve(__dirname, "src/webview/main.ts"),
      output: {
        format: "es",
        entryFileNames: "main.js",
        assetFileNames: (assetInfo) => (assetInfo.name?.endsWith(".css") ? "style.css" : "[name][extname]"),
      },
    },
  },
});
