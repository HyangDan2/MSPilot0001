import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { getQueryScope, setQueryScope } from "./state/query";
import { parseHash, useWorkspaceState, WorkspaceProvider } from "./state/workspace";
import { api, type Settings } from "./api";
import { AppContext } from "./context";
import { errText } from "./format";
import { KindBadge } from "./components/ui";
import { Login } from "./pages/Login";
// Pages are code-split: the chart engine and each screen load on demand.
const Overview = lazy(() => import("./pages/Overview").then((m) => ({ default: m.Overview })));
const Market = lazy(() => import("./pages/Market").then((m) => ({ default: m.Market })));
const Screener = lazy(() => import("./pages/Screener").then((m) => ({ default: m.Screener })));
const StrategyPage = lazy(() => import("./pages/Strategy").then((m) => ({ default: m.StrategyPage })));
const Research = lazy(() => import("./pages/Research").then((m) => ({ default: m.Research })));
const AlphaPage = lazy(() => import("./pages/Alpha").then((m) => ({ default: m.AlphaPage })));
const BacktestPage = lazy(() => import("./pages/Backtest").then((m) => ({ default: m.BacktestPage })));
const PaperPage = lazy(() => import("./pages/Paper").then((m) => ({ default: m.PaperPage })));
const DataManager = lazy(() => import("./pages/DataManager").then((m) => ({ default: m.DataManager })));
const JobManager = lazy(() => import("./pages/JobManager").then((m) => ({ default: m.JobManager })));
const SettingsPage = lazy(() => import("./pages/Settings").then((m) => ({ default: m.SettingsPage })));

const PAGES = [
  "overview", "market", "screener", "strategy", "research", "alpha",
  "backtest", "paper", "data", "jobs", "settings",
] as const;
type Page = (typeof PAGES)[number];
const LABELS: Record<Page, string> = {
  overview: "Overview",
  market: "Market",
  screener: "Screener",
  strategy: "Strategy",
  research: "Research",
  alpha: "Alpha",
  backtest: "Backtest",
  paper: "Paper",
  data: "Data",
  jobs: "Jobs",
  settings: "Settings",
};
const TITLES: Record<Page, string> = {
  ...LABELS,
  paper: "Paper Trading",
  data: "Data Manager",
  jobs: "Job Manager",
};

function pageFromHash(): Page {
  const h = parseHash(window.location.hash).page;
  return (PAGES as readonly string[]).includes(h) ? (h as Page) : "overview";
}

type AuthState = "checking" | "login" | "app" | "error";

export default function App() {
  const [page, setPage] = useState<Page>(pageFromHash());
  const [drawer, setDrawer] = useState(false);
  const [auth, setAuth] = useState<AuthState>("checking");
  const [authRequired, setAuthRequired] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [authErr, setAuthErr] = useState("");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [serverOk, setServerOk] = useState<boolean | null>(null);
  const [activeJobs, setActiveJobs] = useState(0);
  const [lastEvent, setLastEvent] = useState("");
  const authRef = useRef(auth);
  authRef.current = auth;

  const navigate = useCallback((p: string) => {
    if ((PAGES as readonly string[]).includes(p)) setPage(p as Page);
    setDrawer(false);
    window.scrollTo(0, 0);
  }, []);
  const workspace = useWorkspaceState(page, navigate);

  // Cache identity: every query key is scoped to the active provider, so a
  // provider switch can never show the previous provider's results.
  const scope = settings ? `${settings.active_provider}` : "";
  if (scope && getQueryScope() === "") setQueryScope(scope);
  useLayoutEffect(() => {
    if (scope) setQueryScope(scope);
  }, [scope]);

  const refreshSettings = useCallback(async () => {
    try {
      const s = await api.settings();
      setSettings(s);
      setAuthRequired(s.auth_required);
      setAuthenticated(s.authenticated);
    } catch {
      /* 401 is handled by the unauthorized listener; other errors keep
         the last known badge and surface via Server status. */
    }
  }, []);

  const checkAuth = useCallback(async () => {
    try {
      const s = await api.authStatus();
      setAuthRequired(s.auth_required);
      setAuthenticated(s.authenticated);
      setAuthErr("");
      setAuth(s.auth_required && !s.authenticated ? "login" : "app");
    } catch (e) {
      setAuthErr(errText(e));
      setAuth("error");
    }
  }, []);

  useEffect(() => {
    void checkAuth();
  }, [checkAuth]);

  useEffect(() => {
    const onHash = () => setPage(pageFromHash());
    window.addEventListener("hashchange", onHash);
    const onUnauth = () => {
      if (authRef.current === "app") {
        setAuthenticated(false);
        setAuth("login");
      }
    };
    window.addEventListener("msp:unauthorized", onUnauth);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDrawer(false);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("hashchange", onHash);
      window.removeEventListener("msp:unauthorized", onUnauth);
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  // Server status + jobs indicator poll, settings badge, SSE live updates.
  useEffect(() => {
    if (auth !== "app") return;
    let alive = true;
    void refreshSettings();
    const poll = async () => {
      try {
        const h = await api.health();
        if (!alive) return;
        setServerOk(h.status === "ok");
        const jobs = await api.jobs(50);
        if (!alive) return;
        setActiveJobs(jobs.filter((j) => j.state === "running" || j.state === "queued").length);
      } catch {
        if (alive) setServerOk(false);
      }
    };
    void poll();
    const timer = setInterval(() => void poll(), 10000);
    const settingsTimer = setInterval(() => void refreshSettings(), 30000);

    const es = new EventSource("/api/v1/stream");
    const types = [
      "job.progress", "job.completed", "job.started", "job.failed",
      "market.data.received", "alpha.updated", "paper.filled",
      "paper.order", "collection.completed",
    ];
    for (const t of types) {
      es.addEventListener(t, (e) => {
        const data = (e as MessageEvent).data ?? "";
        setLastEvent(`${t} ${String(data).slice(0, 120)}`);
        window.dispatchEvent(new CustomEvent("msp:sse", { detail: { type: t, data: String(data) } }));
        if (t.startsWith("job.")) void poll();
      });
    }
    es.onerror = () => setLastEvent("stream reconnecting…");
    return () => {
      alive = false;
      clearInterval(timer);
      clearInterval(settingsTimer);
      es.close();
    };
  }, [auth, refreshSettings]);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      /* session may already be gone; re-check status below */
    }
    setSettings(null);
    await checkAuth();
  }, [checkAuth]);

  if (auth === "checking") {
    return <div className="page muted">Checking session…</div>;
  }
  if (auth === "error") {
    return (
      <div className="login-wrap">
        <div className="card login-card">
          <h2>▦ MSPilot Quant Server</h2>
          <p className="err">Cannot reach the server: {authErr}</p>
          <button className="primary" onClick={() => { setAuth("checking"); void checkAuth(); }}>
            Retry
          </button>
        </div>
      </div>
    );
  }
  if (auth === "login") {
    return <Login onDone={() => { setAuthenticated(true); setAuth("app"); }} />;
  }

  const ctx = {
    settings,
    refreshSettings,
    navigate,
    authRequired,
    authenticated,
    logout,
  };

  return (
    <AppContext.Provider value={ctx}>
      <WorkspaceProvider value={workspace}>
      <header className="toolbar">
        <button className="hamburger" aria-label="Menu" onClick={() => setDrawer(true)}>
          ☰
        </button>
        <span className="logo">
          ▦ MSPilot <span>Quant Server</span>
        </span>
        <nav>
          {PAGES.map((p) => (
            <button
              key={p}
              className={page === p ? "active" : ""}
              title={TITLES[p]}
              onClick={() => navigate(p)}
            >
              {LABELS[p]}
            </button>
          ))}
        </nav>
        <span className="spacer" />
        {/* Mock/Live status is ALWAYS visible (from GET /settings). */}
        <span title={settings ? `Active provider: ${settings.active_provider}` : "Loading settings…"}>
          <KindBadge kind={settings?.data_kind} provider={settings?.active_provider} />
        </span>
        <button
          className="jobs-btn"
          title="Open Job Manager"
          onClick={() => navigate("jobs")}
        >
          {activeJobs > 0 ? `▶ ${activeJobs}` : "▶ 0"}
          <span className="jobs-label"> jobs</span>
        </button>
        <span
          className={`badge ${serverOk === false ? "bad" : "ok"}`}
          title={settings ? `Server ${settings.server.host}:${settings.server.port} · v${settings.version}` : "Server status"}
        >
          Server {serverOk === null ? "…" : serverOk ? "●" : "○"}
        </span>
        {authRequired && authenticated && (
          <button className="jobs-btn" onClick={() => void logout()}>
            Logout
          </button>
        )}
      </header>

      {drawer && (
        <>
          <div className="drawer-overlay" onClick={() => setDrawer(false)} />
          <aside className="drawer">
            <div className="drawer-head">
              <span>▦ MSPilot</span>
              <button className="hamburger" aria-label="Close menu" onClick={() => setDrawer(false)}>
                ✕
              </button>
            </div>
            {PAGES.map((p) => (
              <button
                key={p}
                className={`nav-item ${page === p ? "active" : ""}`}
                onClick={() => navigate(p)}
              >
                {TITLES[p]}
              </button>
            ))}
            <div className="drawer-foot">
              <KindBadge kind={settings?.data_kind} provider={settings?.active_provider} />
              <span>
                Server {serverOk === null ? "…" : serverOk ? "● up" : "○ down"} ·{" "}
                {activeJobs} active job{activeJobs === 1 ? "" : "s"}
              </span>
              {authRequired && authenticated && (
                <button className="nav-item" onClick={() => void logout()}>
                  Logout
                </button>
              )}
            </div>
          </aside>
        </>
      )}

      {lastEvent && <div className="sse-strip">SSE: {lastEvent}</div>}

      {!settings && <div className="page muted">Loading settings…</div>}
      <Suspense fallback={<div className="page muted">Loading…</div>}>
      {settings && page === "overview" && <Overview />}
      {settings && page === "market" && <Market />}
      {settings && page === "screener" && <Screener />}
      {settings && page === "strategy" && <StrategyPage />}
      {settings && page === "research" && <Research />}
      {settings && page === "alpha" && <AlphaPage />}
      {settings && page === "backtest" && <BacktestPage />}
      {settings && page === "paper" && <PaperPage />}
      {settings && page === "data" && <DataManager />}
      {settings && page === "jobs" && <JobManager />}
      {settings && page === "settings" && <SettingsPage />}
      </Suspense>
      </WorkspaceProvider>
    </AppContext.Provider>
  );
}
