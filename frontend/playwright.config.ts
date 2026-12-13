import { defineConfig } from "@playwright/test";

// Browser E2E for the RC.2 workbench. Runs against the real backend
// (serving frontend/dist at /) with seeded Mock data:
//   cd backend && MSP_DATA_DIR=../data python scripts/seed_e2e.py
//   MSP_DATA_DIR=../data uvicorn app.main:app --port 8000
//   cd frontend && npx playwright install chromium && npx playwright test
// CI (.github/workflows/build-beta.yml, job "e2e") does exactly this on a
// GitHub-hosted runner and uploads screenshots + results as artifacts.
// MSP_CHROMIUM may point at a locally provided Chromium binary.
const executablePath = process.env.MSP_CHROMIUM || undefined;

export default defineConfig({
  testDir: "./tests",
  timeout: 120000,
  expect: { timeout: 20000 },
  retries: 0,
  workers: 1,
  reporter: [["list"], ["json", { outputFile: "tests/results/playwright-report.json" }]],
  use: {
    baseURL: process.env.MSP_BASE_URL || "http://127.0.0.1:8000",
    launchOptions: {
      executablePath,
      args: ["--proxy-bypass-list=<-loopback>"],
    },
    trace: "off",
  },
});
