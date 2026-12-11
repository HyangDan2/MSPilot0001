import { useEffect, useState } from "react";
import { api } from "./api";
import { Overview } from "./pages/Overview";
import { Market } from "./pages/Market";
import { Screener } from "./pages/Screener";
import { StrategyPage } from "./pages/Strategy";
import { BacktestPage } from "./pages/Backtest";
import { DataManager } from "./pages/DataManager";
import { Settings } from "./pages/Settings";

const PAGES = ["overview", "market", "screener", "strategy", "backtest", "data", "settings"] as const;
type Page = (typeof PAGES)[number];
const LABELS: Record<Page, string> = {
  overview: "Overview",
  market: "Market",
  screener: "Screener",
  strategy: "Strategy",
  backtest: "Backtest",
  data: "Data Manager",
  settings: "Settings",
};

function pageFromHash(): Page {
  const h = window.location.hash.replace("#", "");
  return (PAGES as readonly string[]).includes(h) ? (h as Page) : "overview";
}

export default function App() {
  const [page, setPage] = useState<Page>(pageFromHash());
  const [serverOk, setServerOk] = useState<boolean | null>(null);
  const [runningJobs, setRunningJobs] = useState(0);
  const [lastEvent, setLastEvent] = useState("");

  useEffect(() => {
    const onHash = () => setPage(pageFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Server status poll + SSE live updates.
  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        const h = await api.health();
        if (!alive) return;
        setServerOk(h.status === "ok");
        const jobs = await api.jobs();
        setRunningJobs(jobs.filter((j) => j.state === "running" || j.state === "queued").length);
      } catch {
        if (alive) setServerOk(false);
      }
    };
    poll();
    const timer = setInterval(poll, 10000);
    const es = new EventSource("/api/v1/stream");
    es.addEventListener("job.progress", (e) => setLastEvent(`job.progress ${e.data}`));
    es.addEventListener("job.completed", (e) => { setLastEvent(`job.completed ${e.data}`); poll(); });
    es.addEventListener("market.data.received", () => setLastEvent("market.data.received"));
    es.onerror = () => setLastEvent("stream reconnecting…");
    return () => {
      alive = false;
      clearInterval(timer);
      es.close();
    };
  }, []);

  const nav = (p: Page) => {
    window.location.hash = p;
    setPage(p);
  };

  return (
    <div>
      <header className="toolbar">
        <span className="logo">▦ MSPilot <span>Quant Server</span></span>
        <nav>
          {PAGES.map((p) => (
            <button key={p} className={page === p ? "active" : ""} onClick={() => nav(p)}>
              {LABELS[p]}
            </button>
          ))}
        </nav>
        <span className="spacer" />
        <span className="badge mock" title="All data in this PoC is synthetic Mock data">Mock ●</span>
        <span className="muted" style={{ color: "#c8ccd2" }}>
          {runningJobs > 0 ? `Jobs: ${runningJobs} running` : "Jobs: idle"}
        </span>
        <span className={`badge ${serverOk === false ? "bad" : "ok"}`}>
          Server {serverOk === null ? "…" : serverOk ? "●" : "○"}
        </span>
      </header>
      {lastEvent && <div className="muted" style={{ padding: "2px 12px 0" }}>SSE: {lastEvent}</div>}
      {page === "overview" && <Overview onNavigate={(p) => nav(p as Page)} />}
      {page === "market" && <Market />}
      {page === "screener" && <Screener />}
      {page === "strategy" && <StrategyPage />}
      {page === "backtest" && <BacktestPage />}
      {page === "data" && <DataManager />}
      {page === "settings" && <Settings />}
    </div>
  );
}
