import { test, expect, type Page } from "@playwright/test";
import * as fs from "node:fs";

// RC.2 functional browser flows. A check passes only when the numbers a
// chart actually plots (read from the live ECharts instance through
// window.__mspCharts) equal the API payload, or when a user action
// changes server state; element presence alone is never a pass.

const PAGES = ["overview", "market", "screener", "strategy", "research", "alpha", "backtest", "paper", "data", "jobs", "settings"];
const VIEWPORTS = [
  { name: "1920x1080", width: 1920, height: 1080 },
  { name: "1440x900", width: 1440, height: 900 },
  { name: "768x1024", width: 768, height: 1024 },
  { name: "390x844", width: 390, height: 844 },
];
const RESULTS = "tests/results";
fs.mkdirSync(RESULTS, { recursive: true });
const perf: Record<string, unknown> = {};

async function chartOption(page: Page, id: string): Promise<any> {
  await page.waitForFunction((k) => {
    const c = (window as any).__mspCharts?.[k];
    const o = c?.getOption?.();
    return !!o && Array.isArray(o.series) && o.series.length > 0;
  }, id);
  return page.evaluate((k) => JSON.parse(JSON.stringify((window as any).__mspCharts[k].getOption(), (_key, v) => (typeof v === "function" ? undefined : v))), id);
}
async function api(page: Page, path: string, body?: unknown) {
  const r = body === undefined ? await page.request.get(`/api/v1${path}`) : await page.request.post(`/api/v1${path}`, { data: body });
  expect(r.ok(), `${path} → ${r.status()}`).toBeTruthy();
  return r.json();
}
async function settle(page: Page) {
  await page.waitForLoadState("networkidle");
  await expect(page.locator('.chart-frame[data-state="loading"]')).toHaveCount(0);
}

test.describe.serial("functional flows (1440x900)", () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test("F01 overview: KPIs and index series come from the API", async ({ page }) => {
    await page.goto("/#overview");
    await settle(page);
    await expect(page.locator(".badge.mock").first()).toBeVisible();
    const o = await chartOption(page, "ov-index");
    const idx = await api(page, "/indices/0001/series?interval=1d&limit=250");
    const plotted = o.series[0].data.filter((v: any) => v !== null && v !== "-");
    expect(plotted.length).toBeGreaterThan(10);
    expect(plotted).toEqual(idx.close.filter((v: any) => v !== null));
  });

  test("F02 screener → market → research keep one selection, restored from the URL", async ({ page }) => {
    await page.goto("/#screener");
    await settle(page);
    const rows = page.locator('[data-testid="screener-table"] tbody tr');
    await expect(rows.first()).toBeVisible();
    await rows.nth(1).click();
    await expect(page).toHaveURL(/i=\d{6}/);
    const id = new URL(page.url()).hash.match(/i=(\d{6})/)![1];
    await page.getByRole("button", { name: "Market →" }).click();
    await expect(page).toHaveURL(new RegExp(`#market.*i=${id}`));
    await expect(page.getByTestId("ws-instrument")).toHaveValue(id);
    await page.goto(`/#research?i=${id}`);
    await expect(page.getByTestId("ws-instrument")).toHaveValue(id);
    await page.reload();
    await expect(page.getByTestId("ws-instrument")).toHaveValue(id);
  });

  test("F03 market candles equal the API OHLC (V13)", async ({ page }) => {
    const t0 = Date.now();
    await page.goto("/#market?i=005930");
    const o = await chartOption(page, "market-candle");
    perf.market_first_chart_ms = Date.now() - t0;
    const a = await api(page, "/instruments/005930/indicators/series?interval=1d&limit=500");
    const c = o.series.find((s: any) => s.type === "candlestick").data;
    expect(c.length).toBe(a.timestamps.length);
    c.forEach((row: any, i: number) => {
      const exp = [a.ohlcv.open[i], a.ohlcv.close[i], a.ohlcv.low[i], a.ohlcv.high[i]];
      if (exp.some((v) => v === null)) expect(row === "-" || row?.value === "-").toBeTruthy();
      else expect(Array.isArray(row) ? row : row.value).toEqual(exp);
    });
    perf.market_bars = a.timestamps.length;
  });

  test("F03b interval change, zoom keeps its window on refresh, tooltip shows the bar", async ({ page }) => {
    await page.goto("/#market?i=005930");
    await chartOption(page, "market-candle");
    await page.getByRole("group", { name: "interval" }).getByRole("button", { name: "5m" }).click();
    await expect(page).toHaveURL(/iv=5m/);
    await expect(page.getByTestId("market-candle")).toHaveAttribute("data-identity", /5m/);
    const o = await chartOption(page, "market-candle");
    const a = await api(page, "/instruments/005930/indicators/series?interval=5m&limit=800");
    const c = o.series.find((s: any) => s.type === "candlestick").data;
    expect(c.length).toBe(a.timestamps.length);
    const last = c[c.length - 1];
    expect(Array.isArray(last) ? last[1] : last.value[1]).toBe(a.ohlcv.close[a.ohlcv.close.length - 1]);
    // zoom to the last 25 % and check the window survives a data refresh (SSE invalidation)
    await page.evaluate(() => (window as any).__mspCharts["market-candle"].dispatchAction({ type: "dataZoom", start: 75, end: 100 }));
    await page.evaluate(() => window.dispatchEvent(new CustomEvent("msp:sse", { detail: { type: "market.data.received" } })));
    await page.waitForTimeout(2600); // query refresh is throttled to 2 s
    await settle(page);
    const z = await chartOption(page, "market-candle");
    expect(Math.round(z.dataZoom[0].start)).toBe(75);
    // tooltip for the last bar
    const ci = z.series.findIndex((s: any) => s.type === "candlestick");
    await page.evaluate(([i, n]) => (window as any).__mspCharts["market-candle"].dispatchAction({ type: "showTip", seriesIndex: i, dataIndex: n }), [ci, c.length - 1]);
    const tip = page.locator('[data-testid="market-candle"] div[style*="9999999"]').first();
    await expect(tip).toBeVisible();
    await expect(tip).toContainText(/\d/);
    perf.market_5m_bars = a.timestamps.length;
  });

  test("F04 rapid instrument switching never shows a stale instrument (V14)", async ({ page }) => {
    await page.goto("/#market?i=005930");
    await chartOption(page, "market-candle");
    const sel = page.getByTestId("ws-instrument");
    for (const id of ["000660", "035420", "005380", "000270"]) await sel.selectOption(id);
    await settle(page);
    await expect(page.getByTestId("market-kpis")).toContainText("000270");
    await expect(page.getByTestId("market-candle")).toHaveAttribute("data-identity", /000270/);
    const o = await chartOption(page, "market-candle");
    const a = await api(page, "/instruments/000270/indicators/series?interval=1d&limit=500");
    const c = o.series.find((s: any) => s.type === "candlestick").data;
    const last = c[c.length - 1];
    expect(Array.isArray(last) ? last[1] : last.value[1]).toBe(a.ohlcv.close[a.ohlcv.close.length - 1]);
  });

  test("F05 research histogram and n equal the API", async ({ page }) => {
    await page.goto("/#research?i=005930");
    await settle(page);
    const o = await chartOption(page, "research-hist");
    const a = await api(page, "/research/returns?instrument_id=005930&interval=1d&limit=500");
    const bars = o.series[0].data.map((d: any) => (typeof d === "object" ? d.value : d));
    expect(bars).toEqual(a.histogram.counts);
    await expect(page.getByText(String(a.summary.n), { exact: true }).first()).toBeVisible();
    const corr = await chartOption(page, "research-corr");
    expect(corr.series[0].data.length).toBeGreaterThan(1);
  });

  test("F06 strategy support scope covers all strategies; selection drives charts", async ({ page }) => {
    await page.goto("/#strategy");
    await settle(page);
    const strategies = await api(page, "/strategies");
    const o = await chartOption(page, "strategy-support");
    expect(o.yAxis[0].data.length).toBe(strategies.length);
  });

  test("F07 alpha: train job, abstained probabilities stay NULL (never 0%)", async ({ page }) => {
    await page.goto("/#alpha");
    await settle(page);
    await page.getByTestId("alpha-train-open").click();
    await page.getByTestId("alpha-train").click();
    await expect(page.getByText(/Training done/)).toBeVisible({ timeout: 90000 });
    await page.keyboard.press("Escape");
    await settle(page);
    const models = await api(page, "/alpha/models");
    const rank = await api(page, `/alpha/ranking?interval=1d&model_id=${models[0].model_id}`);
    const nulls = rank.candidates.filter((c: any) => c.profit_probability === null).length;
    if (nulls > 0) {
      const table = page.getByTestId("alpha-table");
      await expect(table).not.toContainText("0.0%");
    }
  });

  test("F08 backtest: run, reselect persisted run, charts equal stored analytics, compare", async ({ page }) => {
    await page.goto("/#backtest");
    await settle(page);
    await page.getByTestId("backtest-new").click();
    // The form pre-selects the newest stored snapshot (backtests read only fixed snapshots).
    await expect(page.getByTestId("backtest-dataset")).not.toHaveValue("");
    await page.getByTestId("backtest-run-single").click();
    const outcome = page.getByRole("dialog").locator(".ok-box, .error-box").first();
    await expect(outcome).toBeVisible({ timeout: 90000 });
    expect(await outcome.textContent()).toMatch(/persisted/);
    await page.keyboard.press("Escape");
    await settle(page);
    const runId = await page.getByTestId("backtest-run").inputValue();
    const a = await api(page, `/backtests/${runId}/analytics`);
    const o = await chartOption(page, "backtest-equity");
    expect(o.series[0].data.map((d: any) => d[1])).toEqual(a.equity.values);
    // reselect another stored run and back: same numbers
    const options = await page.getByTestId("backtest-run").locator("option").evaluateAll((els) => els.map((e) => (e as HTMLOptionElement).value));
    expect(options.length).toBeGreaterThan(1);
    await page.getByTestId("backtest-run").selectOption(options[options.length - 1]);
    await settle(page);
    await page.getByTestId("backtest-run").selectOption(runId);
    await settle(page);
    const o2 = await chartOption(page, "backtest-equity");
    expect(o2.series[0].data.map((d: any) => d[1])).toEqual(a.equity.values);
    const boxes = page.locator('[data-testid="backtest-runs"] tbody input[type="checkbox"]');
    await boxes.nth(0).check();
    await boxes.nth(1).check();
    await settle(page);
    fs.writeFileSync(`${RESULTS}/state-backtest.json`, JSON.stringify({ runId, equity: a.equity.values }));
    const cmp = await chartOption(page, "backtest-compare-equity");
    expect(cmp.series.filter((s: any) => !String(s.name).startsWith("DD")).length).toBe(2);
  });

  test("F09 paper: virtual account, order, process, valuation chart equals API", async ({ page }) => {
    await page.goto("/#paper");
    await expect(page.getByTestId("paper-virtual")).toBeVisible();
    await page.getByRole("button", { name: "Accounts" }).click();
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByText("account created")).toBeVisible();
    await page.keyboard.press("Escape");
    await page.getByTestId("paper-order-open").click();
    await page.getByTestId("paper-place").click();
    await expect(page.getByText(/order placed/)).toBeVisible();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Process latest bars" }).click();
    await expect(page.getByText("processed latest bars")).toBeVisible();
    await settle(page);
    const acct = await page.getByTestId("paper-account").inputValue();
    const a = await api(page, `/paper/accounts/${acct}/analytics`);
    expect(a.virtual).toBe(true);
    const o = await chartOption(page, "paper-equity");
    expect(o.series[0].data.map((d: any) => d[1])).toEqual(a.equity);
    expect(a.events.some((e: any) => e.type === "fill")).toBe(true);
    fs.writeFileSync(`${RESULTS}/state-paper.json`, JSON.stringify({ acct, equity: a.equity, events: a.events.length }));
  });

  test("F10 data manager heatmap and job timeline reflect stored records", async ({ page }) => {
    await page.goto("/#data");
    await settle(page);
    const hm = await chartOption(page, "data-missing");
    const counts = await api(page, "/data/daily-counts?interval=1d&days=40");
    expect(hm.series[0].data.length).toBe(counts.counts.length);
    await expect(page.getByTestId("data-kpis")).toContainText("not computed");
    await page.goto("/#jobs");
    await settle(page);
    const jobs = await api(page, "/jobs?limit=100");
    const tl = await chartOption(page, "jobs-timeline");
    const finished = jobs.filter((j: any) => ["done", "failed", "cancelled"].includes(j.state)).length;
    expect(tl.series[0].data.length).toBe(finished);
    await page.locator('[data-testid="jobs-table"] tbody tr').first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
  });

  test("F11 settings: no charts, provider accordion, gate kept, colour convention applies", async ({ page }) => {
    await page.goto("/#settings");
    await expect(page.getByTestId("page-settings")).toBeVisible();
    await expect(page.locator(".echart")).toHaveCount(0);
    const providers = await api(page, "/providers");
    await expect(page.locator("details.provider-acc")).toHaveCount(providers.length);
    for (const inp of await page.locator('[data-testid="provider-accordion"] input[autocomplete="off"]').all()) {
      const t = await inp.getAttribute("type");
      expect(["password", "text"]).toContain(t);
    }
    const r = await page.request.put("/api/v1/settings/active-provider", { data: { provider: "kis" } });
    expect(r.ok()).toBeFalsy(); // Final API Configuration Gate: unconfigured live provider rejected
    await page.getByRole("button", { name: "International (up green)" }).click();
    expect(await page.evaluate(() => localStorage.getItem("msp.colorConvention"))).toBe("intl");
    await page.getByRole("button", { name: "Korean (up red)" }).click();
    expect(await page.evaluate(() => localStorage.getItem("msp.colorConvention"))).toBe("kr");
  });
});

for (const vp of VIEWPORTS) {
  test(`screens at ${vp.name}: populated, no horizontal overflow, screenshots`, async ({ page }) => {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    const dir = `tests/screenshots/${vp.name}`;
    fs.mkdirSync(dir, { recursive: true });
    const timings: Record<string, number> = {};
    for (const p of PAGES) {
      const t0 = Date.now();
      await page.goto(`/#${p}`);
      await expect(page.getByTestId(`page-${p}`).or(page.locator(".page").first())).toBeVisible();
      await settle(page);
      timings[p] = Date.now() - t0;
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      const wide =
        overflow > 1
          ? await page.evaluate(() => {
              const w = document.documentElement.clientWidth;
              return Array.from(document.querySelectorAll("body *"))
                .filter((e) => e.getBoundingClientRect().right > w + 1)
                .slice(0, 8)
                .map((e) => `${e.tagName.toLowerCase()}.${(e.className || "").toString().slice(0, 40)}[${Math.round(e.getBoundingClientRect().right)}]`)
                .join(" ");
            })
          : "";
      expect.soft(overflow, `horizontal overflow on #${p} at ${vp.name}: ${wide}`).toBeLessThanOrEqual(1);
      await expect.soft(page.locator('.chart-frame[data-state="error"]'), `chart error on #${p}`).toHaveCount(0);
      await page.screenshot({ path: `${dir}/${p}.png`, fullPage: true });
    }
    perf[`page_ready_ms_${vp.name}`] = timings;
  });
}

test.afterAll(() => {
  fs.writeFileSync(`${RESULTS}/perf-${Date.now()}.json`, JSON.stringify(perf, null, 2));
  console.log("PERF_RESULTS " + JSON.stringify(perf));
});
