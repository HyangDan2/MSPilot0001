import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";

/** Flow 11: after a server restart, persisted backtest runs and paper
 *  accounts are restored and their charts show the same numbers as before.
 *  Runs only in the second CI pass (after the server is restarted), using
 *  the state written by workbench.spec.ts F08 / F09. */
const RESULTS = "tests/results";

async function chartOption(page: Page, id: string): Promise<any> {
  await page.waitForFunction((k) => {
    const o = (window as any).__mspCharts?.[k]?.getOption?.();
    return !!o && Array.isArray(o.series) && o.series.length > 0;
  }, id);
  return page.evaluate((k) => JSON.parse(JSON.stringify((window as any).__mspCharts[k].getOption(), (_key, v) => (typeof v === "function" ? undefined : v))), id);
}

test("@restart F12 persisted backtest run and paper account survive a server restart", async ({ page }) => {
  test.skip(!fs.existsSync(`${RESULTS}/state-backtest.json`), "no pre-restart state");
  const bt = JSON.parse(fs.readFileSync(`${RESULTS}/state-backtest.json`, "utf8"));
  const pp = JSON.parse(fs.readFileSync(`${RESULTS}/state-paper.json`, "utf8"));
  const h = await (await page.request.get("/api/v1/health")).json();
  expect(h.status).toBe("ok");

  await page.goto("/#backtest");
  await page.getByTestId("backtest-run").selectOption(bt.runId);
  await page.waitForLoadState("networkidle");
  const o = await chartOption(page, "backtest-equity");
  expect(o.series[0].data.map((d: any) => d[1])).toEqual(bt.equity);

  await page.goto("/#paper");
  await page.getByTestId("paper-account").selectOption(pp.acct);
  await page.waitForLoadState("networkidle");
  const a = await (await page.request.get(`/api/v1/paper/accounts/${pp.acct}/analytics`)).json();
  expect(a.equity).toEqual(pp.equity);
  expect(a.events.length).toBe(pp.events);
  const p = await chartOption(page, "paper-equity");
  expect(p.series[0].data.map((d: any) => d[1])).toEqual(pp.equity);
  fs.writeFileSync(`${RESULTS}/restart-check.json`, JSON.stringify({ server_started_at: h.started_at, backtest_run: bt.runId, paper_account: pp.acct, result: "restored" }));
});
