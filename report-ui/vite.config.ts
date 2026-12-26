import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import { devFixture, singleFile } from "./single-file.ts";

export default defineConfig({
  plugins: [react(), singleFile(), devFixture()],
  build: { assetsInlineLimit: 1_000_000, modulePreload: false, cssCodeSplit: false },
  test: { include: ["tests/**/*.test.ts"] },
});
