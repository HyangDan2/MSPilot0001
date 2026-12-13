import { test, expect } from "@playwright/test";

// G11: desktop (1440x900) and mobile (390x844) UI verification.
// Requires the backend running on :8000 with seeded Mock data
// (see docs/G11_LOCAL_CLOSURE.md for the exact local procedure).
// In the Muse VM this is BLOCKED: the sandboxed browser cannot reach
// the local server and Chromium download is policy-blocked. Run it on
// a local machine / approved environment; never report VM runs as PASS.

const PAGES = [
  "overview", "market", "screener", "strategy", "research", "alpha",
  "backtest", "paper", "data", "jobs", "settings",
];

test.describe("MSPilot workbench (desktop)", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("overview renders with Mock badge and server status", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator(".toolbar")).toContainText("MSPilot");
    await expect(page.locator(".badge.mock")).toBeVisible();
    await expect(page.locator(".page")).toBeVisible();
    await page.screenshot({ path: "tests/screenshots/desktop-overview.png" });
  });

  test("market page shows candlestick chart", async ({ page }) => {
    await page.goto("/#market");
    await expect(page.locator("canvas.chart")).toBeVisible();
    await page.screenshot({ path: "tests/screenshots/desktop-market.png" });
  });

  test("all 11 workbench screens render", async ({ page }) => {
    for (const hash of PAGES) {
      await page.goto(`/#${hash}`);
      await expect(page.locator(".page")).toBeVisible();
      await expect(page.locator(".badge.mock")).toBeVisible();
      await page.screenshot({ path: `tests/screenshots/desktop-${hash}.png` });
    }
  });

  test("settings shows provider configuration without secrets", async ({ page }) => {
    await page.goto("/#settings");
    await expect(page.locator(".page")).toContainText("Settings");
    const passwordInputs = page.locator('input[type="password"]');
    expect(await passwordInputs.count()).toBeGreaterThan(0);
    await page.screenshot({ path: "tests/screenshots/desktop-settings.png" });
  });
});

test.describe("mobile viewport", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("overview and market fit mobile width", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator(".toolbar")).toBeVisible();
    await expect(page.locator(".badge.mock")).toBeVisible();
    await page.screenshot({ path: "tests/screenshots/mobile-overview.png" });
    await page.goto("/#market");
    await expect(page.locator("canvas.chart")).toBeVisible();
    await page.screenshot({ path: "tests/screenshots/mobile-market.png" });
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(1);
  });

  test("all screens reachable on mobile without overflow", async ({ page }) => {
    for (const hash of PAGES) {
      await page.goto(`/#${hash}`);
      await expect(page.locator(".page")).toBeVisible();
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, `overflow on #${hash}`).toBeLessThanOrEqual(1);
    }
  });
});
