import { test, expect } from "@playwright/test";

// G11: desktop (1440x900) and mobile (390x844) UI verification.
// Requires the backend running on :8000 with seeded Mock data
// (see backend/tests or run the E2E seed script first).

test.describe("MSPilot dashboard", () => {
  test("overview renders with Mock badge and server status", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator(".toolbar")).toContainText("MSPilot");
    await expect(page.locator(".badge.mock")).toBeVisible();
    await expect(page.locator(".card").first()).toBeVisible();
    await page.screenshot({ path: "tests/screenshots/desktop-overview.png" });
  });

  test("market page shows candlestick chart", async ({ page }) => {
    await page.goto("/#market");
    await expect(page.locator("canvas.chart")).toBeVisible();
    await page.screenshot({ path: "tests/screenshots/desktop-market.png" });
  });

  test("screener, strategy, backtest, data manager pages render", async ({ page }) => {
    for (const hash of ["screener", "strategy", "backtest", "data"]) {
      await page.goto(`/#${hash}`);
      await expect(page.locator(".page")).toBeVisible();
      await page.screenshot({ path: `tests/screenshots/desktop-${hash}.png` });
    }
  });
});

test.describe("mobile viewport", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test("overview and market fit mobile width", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator(".toolbar")).toBeVisible();
    await page.screenshot({ path: "tests/screenshots/mobile-overview.png" });
    await page.goto("/#market");
    await expect(page.locator("canvas.chart")).toBeVisible();
    await page.screenshot({ path: "tests/screenshots/mobile-market.png" });
    // No horizontal overflow beyond the viewport.
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
  });
});
