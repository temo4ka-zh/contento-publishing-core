import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60000,
  use: {
    baseURL: "http://127.0.0.1:8087",
    headless: true,
    trace: "off",
    screenshot: "only-on-failure",
  },
  reporter: "list",
});
