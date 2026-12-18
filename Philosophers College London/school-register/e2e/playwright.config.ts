import { defineConfig } from "@playwright/test";

/**
 * Runs against a live stack seeded with the demo data:
 *   - local development: API on :8000 and `npm run dev` in frontend (http://localhost:5173), the default
 *   - Docker Compose:    E2E_BASE_URL=http://localhost:8080
 */
export default defineConfig({
  testDir: "./tests",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:5173",
    viewport: { width: 1440, height: 900 },
    trace: "off",
  },
});
