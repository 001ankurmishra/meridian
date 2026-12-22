import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  timeout: 160000,
  expect: { timeout: 10000 },
  retries: 0,
  reporter: "list",
  use: {
    actionTimeout: 7000,
    baseURL: "http://127.0.0.1:13100",
    trace: "off",
    viewport: { width: 1440, height: 960 },
  },
});
