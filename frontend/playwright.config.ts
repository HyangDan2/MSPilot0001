import { defineConfig } from "@playwright/test";

// Tests run against the real backend on :8000, which serves the frontend
// production build (frontend/dist) at /. Seed the demo data first:
//   cd backend && MSP_DATA_DIR=../data .venv/bin/python scripts/seed_e2e.py
// The VM provides a sandboxed Chromium launcher; Playwright uses it as the
// browser binary. If it is unavailable, `npx playwright install chromium`
// provides the stock build instead.
export default defineConfig({
  testDir: "./tests",
  timeout: 60000,
  retries: 0,
  workers: 1,
  use: {
    baseURL: "http://127.0.0.1:8000",
    launchOptions: {
      executablePath: "/opt/hatch/bin/hatch-chromium-sandbox",
      // The VM sets an egress proxy in the environment; Chromium picks it
      // up but does not honour no_proxy for loopback, so bypass the proxy
      // for localhost explicitly.
      args: ["--no-sandbox", "--proxy-bypass-list=<-loopback>"],
    },
    trace: "off",
  },
});
