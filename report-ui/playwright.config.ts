import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/render.ts",
  outputDir: "test-results",
  fullyParallel: true,
  workers: 4,
  reporter: "list",
  timeout: 30_000,
  // Uses the Chrome that is already installed.
  use: { channel: "chrome", viewport: { width: 1440, height: 900 }, locale: "en-GB", timezoneId: "UTC" },
});
