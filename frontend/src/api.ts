// API client for the MSPilot backend (REST + SSE), Stage 06 contract.
//
// Auth: HttpOnly cookie set by POST /auth/login. No token or credential
// is ever stored in JS storage. Any 401 (outside the login call itself)
// broadcasts "msp:unauthorized" so the app shell can show the login
// screen.

export type DataKind = "mock" | "live";

export interface Instrument {
  instrument_id: string;
  isin: string | null;
  ticker: string;
  name: string;
  exchange: string;
  market: string;
  sector: string;
}

export interface Bar {
  instrument_id: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  amount: number | null;
  interval: string;
  bar_start: string;
  available_ts: string | null;
  provider: string;
  dataset_id: string;
  data_kind: DataKind;
}

export interface Job {
  job_id: string;
  job_type: string;
  target: string;
  window: string;
  state: string;
  progress: number;
  result: any;
  error: string | null;
  duplicate?: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface Health {
  status: string;
  version: string;
  started_at: string;
  dependencies: Record<string, boolean>;
  providers: any[];
}

export interface CredentialField {
  field: string;
  label: string;
  secret: boolean;
  set: boolean;
  masked: string | null;
}

export interface Capability {
  capability: string;
  supported: boolean;
  intervals?: string[] | string | null;
  notes?: string | null;
}

export interface ProviderSettings {
  provider: string;
  data_kind: DataKind;
  enabled: boolean;
  configured: boolean;
  credential_source: "vault" | "env" | "none";
  paper_mode: boolean | null;
  rate_limit_rps: number | null;
  rate_limit_default: number | null;
  fields: CredentialField[];
  capabilities: Capability[];
  health: { state: string; ok?: boolean; message?: string; [k: string]: any };
  live_verified: boolean;
  version?: string;
}

export interface Settings {
  active_provider: string;
  data_kind: DataKind;
  auth_required: boolean;
  authenticated: boolean;
  version: string;
  providers: ProviderSettings[];
  mock: { scenario: string; seed: number };
  server: { host: string; port: number };
}

export interface Overview {
  version: string;
  active_provider: string;
  data_kind: DataKind;
  providers: { provider: string; enabled: boolean; configured: boolean; health_state: string }[];
  coverage: {
    instruments: number;
    bars_1m: number;
    bars_5m: number;
    bars_1d: number;
    last_bar: string | null;
  };
  datasets: number;
  quality_issues: number;
  jobs: { running: number; queued: number; recent: Job[] };
  regime: any | null;
  ranking_top: any[];
  alpha: { models: number; latest_model_id: string | null };
  paper: { accounts: number; total_equity: number };
  strategies: number;
}

export interface MarketSummaryRow {
  instrument_id: string;
  name: string;
  market: string;
  sector: string;
  close: number | null;
  change_pct: number | null;
  volume: number | null;
  bar_start: string | null;
  bars: number;
}

export interface Schedule {
  schedule_id: string;
  job_type: string;
  cron_expr: string;
  target: string;
  enabled: boolean;
  last_run_at: string | null;
  next_run_at: string | null;
}

export interface StrategyInfo {
  strategy_id: string;
  version: string;
  name: string;
  policy?: string;
  policies?: string[];
  params?: Record<string, any>;
  required_features?: string[];
  required_capabilities?: string[];
  signal_contract?: string;
  entry_rules?: string;
  exit_rules?: string;
  risk_conditions?: string;
  withheld_conditions?: string;
  limitations?: string;
  profitability_status?: string;
}

export interface IndicatorSeries {
  instrument_id: string;
  interval: string;
  provider: string;
  data_kind: DataKind;
  bars_used: number;
  timestamps: string[];
  ohlcv: { open: (number | null)[]; high: (number | null)[]; low: (number | null)[]; close: (number | null)[]; volume: (number | null)[] };
  dataset_ids: string[];
  series: Record<string, (number | null)[]>;
  specs: Record<string, { definition: string; warmup: number }>;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function isAbort(e: unknown): boolean {
  return e instanceof DOMException ? e.name === "AbortError" : (e as any)?.name === "AbortError";
}

async function req<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let r: Response;
  try {
    r = await fetch(path, {
      method,
      headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: "same-origin",
      signal,
    });
  } catch (e) {
    // Aborted requests (superseded by a newer one) are not errors.
    if (isAbort(e)) throw e;
    throw new ApiError(0, `network error: ${String(e)}`);
  }
  if (!r.ok) {
    let detail = "";
    try {
      const text = await r.text();
      try {
        const j = JSON.parse(text);
        detail =
          typeof j?.detail === "string"
            ? j.detail
            : Array.isArray(j?.detail)
              ? j.detail.map((d: any) => d?.msg ?? JSON.stringify(d)).join("; ")
              : text;
      } catch {
        detail = text;
      }
    } catch {
      /* body unreadable */
    }
    if (r.status === 401 && !path.endsWith("/auth/login")) {
      window.dispatchEvent(new CustomEvent("msp:unauthorized"));
    }
    throw new ApiError(r.status, detail ? `${r.status}: ${detail}` : `${path}: ${r.status}`);
  }
  if (r.status === 204) return undefined as T;
  return r.json() as Promise<T>;
}

const get = <T,>(path: string, signal?: AbortSignal) => req<T>("GET", path, undefined, signal);
const post = <T,>(path: string, body: unknown = {}, signal?: AbortSignal) =>
  req<T>("POST", path, body, signal);
const put = <T,>(path: string, body: unknown) => req<T>("PUT", path, body);
const del = <T,>(path: string) => req<T>("DELETE", path);

const enc = encodeURIComponent;

export const api = {
  health: () => get<Health>("/api/v1/health"),
  authStatus: () => get<{ auth_required: boolean; authenticated: boolean }>("/api/v1/auth/status"),
  login: (password: string) => post<{ authenticated: boolean }>("/api/v1/auth/login", { password }),
  logout: () => post<any>("/api/v1/auth/logout", {}),
  settings: () => get<Settings>("/api/v1/settings"),
  updateProvider: (name: string, body: { enabled?: boolean; paper_mode?: boolean; rate_limit_rps?: number | null }) =>
    put<ProviderSettings>(`/api/v1/settings/providers/${enc(name)}`, body),
  saveCredentials: (name: string, fields: Record<string, string>) =>
    put<{ provider: string; fields: CredentialField[] }>(
      `/api/v1/settings/providers/${enc(name)}/credentials`,
      { fields },
    ),
  deleteCredentials: (name: string) =>
    del<{ provider: string; fields: CredentialField[] }>(
      `/api/v1/settings/providers/${enc(name)}/credentials`,
    ),
  testProvider: (name: string) =>
    post<{ provider: string; ok: boolean; state: string; message: string; checked_at: string; live_verified: boolean }>(
      `/api/v1/settings/providers/${enc(name)}/test`,
      {},
    ),
  setActiveProvider: (provider: string) =>
    put<{ active_provider: string; data_kind: DataKind }>("/api/v1/settings/active-provider", { provider }),
  setMock: (scenario: string, seed: number) =>
    put<{ scenario: string; seed: number }>("/api/v1/settings/mock", { scenario, seed }),
  setAdminPassword: (currentPassword: string | undefined, newPassword: string) =>
    put<{ auth_required: boolean }>("/api/v1/settings/admin-password", {
      ...(currentPassword ? { current_password: currentPassword } : {}),
      new_password: newPassword,
    }),

  overview: (signal?: AbortSignal) => get<Overview>("/api/v1/overview", signal),
  marketSummary: (interval: string, signal?: AbortSignal) =>
    get<{ provider: string; data_kind: DataKind; interval: string; rows: MarketSummaryRow[] }>(
      `/api/v1/market/summary?interval=${enc(interval)}`,
      signal,
    ),
  instruments: (signal?: AbortSignal) => get<Instrument[]>("/api/v1/instruments", signal),
  bars: (id: string, interval: string, limit = 500, signal?: AbortSignal) =>
    get<{ instrument_id: string; interval: string; provider?: string; bars: Bar[] }>(
      `/api/v1/instruments/${enc(id)}/bars?interval=${enc(interval)}&limit=${limit}`,
      signal,
    ),
  indicators: (id: string, interval: string, signal?: AbortSignal) =>
    get<any>(`/api/v1/instruments/${enc(id)}/indicators?interval=${enc(interval)}`, signal),
  regime: (instrumentId = "005930", interval = "1d", signal?: AbortSignal) =>
    get<any>(
      `/api/v1/market/regime?instrument_id=${enc(instrumentId)}&interval=${enc(interval)}`,
      signal,
    ),
  correlation: (instrumentIds: string[], interval: string, limit: number, signal?: AbortSignal) =>
    post<{ provider: string; data_kind: DataKind; interval: string; instrument_ids: string[]; matrix: (number | null)[][]; observations: number }>(
      "/api/v1/research/correlation",
      { instrument_ids: instrumentIds, interval, limit },
      signal,
    ),
  descriptive: (instrumentId: string, interval: string, signal?: AbortSignal) =>
    get<any>(
      `/api/v1/research/descriptive?instrument_id=${enc(instrumentId)}&interval=${enc(interval)}`,
      signal,
    ),
  indexBars: (code: string, interval = "1d", limit = 250, signal?: AbortSignal) =>
    get<any>(`/api/v1/indices/${enc(code)}/bars?interval=${enc(interval)}&limit=${limit}`, signal),
  investorFlow: (id: string, signal?: AbortSignal) =>
    get<any>(`/api/v1/instruments/${enc(id)}/investor-flow`, signal),
  disclosures: (id: string, signal?: AbortSignal) =>
    get<any>(`/api/v1/disclosures?instrument_id=${enc(id)}`, signal),
  corporateActions: (id: string, signal?: AbortSignal) =>
    get<any>(`/api/v1/corporate-actions?instrument_id=${enc(id)}`, signal),

  // RC.2 read-only visualization views (backend/app/api/viz.py).
  indexSeries: (code: string, interval = "1d", limit = 250, signal?: AbortSignal) =>
    get<any>(`/api/v1/indices/${enc(code)}/series?interval=${enc(interval)}&limit=${limit}`, signal),
  indicatorSeries: (id: string, interval: string, limit = 300, signal?: AbortSignal) =>
    get<IndicatorSeries>(
      `/api/v1/instruments/${enc(id)}/indicators/series?interval=${enc(interval)}&limit=${limit}`,
      signal,
    ),
  regimeSeries: (id: string, interval: string, limit = 400, signal?: AbortSignal) =>
    get<any>(
      `/api/v1/market/regime/series?instrument_id=${enc(id)}&interval=${enc(interval)}&limit=${limit}`,
      signal,
    ),
  breadth: (interval: string, signal?: AbortSignal) =>
    get<any>(`/api/v1/market/breadth?interval=${enc(interval)}`, signal),
  researchReturns: (id: string, interval: string, limit = 500, signal?: AbortSignal) =>
    get<any>(
      `/api/v1/research/returns?instrument_id=${enc(id)}&interval=${enc(interval)}&limit=${limit}`,
      signal,
    ),
  riskReturn: (interval: string, limit = 250, signal?: AbortSignal) =>
    get<any>(`/api/v1/research/risk-return?interval=${enc(interval)}&limit=${limit}`, signal),
  regression: (instrumentId: string, benchmarkId: string, interval: string, limit = 250, signal?: AbortSignal) =>
    post<any>(
      "/api/v1/research/regression",
      { instrument_id: instrumentId, benchmark_id: benchmarkId, interval, limit },
      signal,
    ),
  backtestAnalytics: (runId: string, signal?: AbortSignal) =>
    get<any>(`/api/v1/backtests/${enc(runId)}/analytics`, signal),
  backtestPrices: (runId: string, instrumentId?: string, signal?: AbortSignal) =>
    get<any>(
      `/api/v1/backtests/${enc(runId)}/prices${instrumentId ? `?instrument_id=${enc(instrumentId)}` : ""}`,
      signal,
    ),
  backtestBenchmark: (runId: string, signal?: AbortSignal) =>
    get<any>(`/api/v1/backtests/${enc(runId)}/benchmark`, signal),
  paperAnalytics: (id: string, signal?: AbortSignal) =>
    get<any>(`/api/v1/paper/accounts/${enc(id)}/analytics`, signal),
  dailyCounts: (interval: string, days = 60, signal?: AbortSignal, provider?: string) =>
    get<any>(`/api/v1/data/daily-counts?interval=${enc(interval)}&days=${days}${provider ? `&provider=${enc(provider)}` : ""}`, signal),

  strategies: () => get<StrategyInfo[]>("/api/v1/strategies"),
  ranking: (strategyId: string) =>
    get<any[]>(`/api/v1/ranking?strategy_id=${enc(strategyId)}`),
  evaluate: (strategyId: string, instrumentId: string, interval: string) =>
    post<Job>("/api/v1/jobs/evaluate", {
      strategy_id: strategyId,
      instrument_id: instrumentId,
      interval,
    }),
  alphaModels: () => get<any[]>("/api/v1/alpha/models"),
  alphaModel: (id: string) => get<any>(`/api/v1/alpha/models/${enc(id)}`),
  alphaRanking: (interval: string, modelId?: string, strategyId?: string) => {
    const q = new URLSearchParams({ interval });
    if (modelId) q.set("model_id", modelId);
    if (strategyId) q.set("strategy_id", strategyId);
    return get<any>(`/api/v1/alpha/ranking?${q.toString()}`);
  },
  trainAlpha: (body: { provider?: string; interval?: string; horizon?: number; strategy_id?: string }) =>
    post<Job>("/api/v1/jobs/alpha-train", body),

  backtest: (body: any) => post<Job>("/api/v1/jobs/backtest", body),
  portfolioBacktest: (body: any) => post<Job>("/api/v1/jobs/portfolio-backtest", body),
  backtestCompare: (body: any) => post<Job>("/api/v1/jobs/backtest-compare", body),
  backtestRuns: () => get<any[]>("/api/v1/backtests?limit=50"),
  backtestRun: (id: string) => get<any>(`/api/v1/backtests/${enc(id)}`),

  paperAccounts: () => get<any[]>("/api/v1/paper/accounts"),
  createPaperAccount: (body: any) => post<any>("/api/v1/paper/accounts", body),
  paperAccount: (id: string) => get<any>(`/api/v1/paper/accounts/${enc(id)}`),
  deletePaperAccount: (id: string) => del<any>(`/api/v1/paper/accounts/${enc(id)}`),
  paperOrder: (id: string, body: any) => post<any>(`/api/v1/paper/accounts/${enc(id)}/orders`, body),
  paperOrders: (id: string) => get<any[]>(`/api/v1/paper/accounts/${enc(id)}/orders`),
  cancelPaperOrder: (id: string, orderId: string) =>
    post<any>(`/api/v1/paper/accounts/${enc(id)}/orders/${enc(orderId)}/cancel`, {}),
  paperFills: (id: string) => get<any[]>(`/api/v1/paper/accounts/${enc(id)}/fills`),
  paperValuations: (id: string) => get<any[]>(`/api/v1/paper/accounts/${enc(id)}/valuations`),
  paperProcess: (id: string) => post<any>(`/api/v1/paper/accounts/${enc(id)}/process`, {}),
  paperEmergencyStop: (id: string) => post<any>(`/api/v1/paper/accounts/${enc(id)}/emergency-stop`, {}),
  paperResume: (id: string) => post<any>(`/api/v1/paper/accounts/${enc(id)}/resume`, {}),
  paperAutoTrade: (id: string, enabled: boolean) =>
    post<any>(`/api/v1/paper/accounts/${enc(id)}/auto-trade`, { enabled }),

  providers: () => get<any[]>("/api/v1/providers"),
  coverage: () => get<any[]>("/api/v1/coverage"),
  datasets: () => get<any[]>("/api/v1/datasets"),
  verifyDataset: (id: string) =>
    get<{ dataset_id: string; sha256_ok: boolean }>(`/api/v1/datasets/${enc(id)}/verify`),
  qualityIssues: () => get<any[]>("/api/v1/quality-issues?limit=100"),
  events: () => get<any[]>("/api/v1/events?limit=30"),
  collect: (day: string, provider?: string) =>
    post<Job>("/api/v1/jobs/collection", { day, ...(provider ? { provider } : {}) }),
  backfill: (body: { provider: string; start: string; end: string; intervals: string[] }) =>
    post<Job>("/api/v1/jobs/backfill", body),
  incremental: (body: { provider: string; intervals: string[] }) =>
    post<Job>("/api/v1/jobs/incremental", body),
  collectMaster: (provider: string) => post<Job>("/api/v1/jobs/collect-master", { provider }),
  collectAux: (body: { provider: string; start: string; end: string }) =>
    post<Job>("/api/v1/jobs/collect-aux", body),
  snapshot: (datasetId: string, provider: string) =>
    post<Job>("/api/v1/jobs/snapshot", { dataset_id: datasetId, provider }),
  retention: (dryRun: boolean) => post<Job>("/api/v1/jobs/retention", { dry_run: dryRun }),

  jobs: (limit = 100) => get<Job[]>(`/api/v1/jobs?limit=${limit}`),
  job: (id: string) => get<Job>(`/api/v1/jobs/${enc(id)}`),
  cancelJob: (id: string) =>
    post<{ job_id: string; cancel_requested: boolean }>(`/api/v1/jobs/${enc(id)}/cancel`, {}),
  schedules: () => get<Schedule[]>("/api/v1/schedules"),
  updateSchedule: (id: string, body: { enabled?: boolean; cron_expr?: string; target?: string }) =>
    put<Schedule>(`/api/v1/schedules/${enc(id)}`, body),
};

export async function waitJob(
  jobId: string,
  opts: { timeoutMs?: number; onProgress?: (job: Job) => void } = {},
): Promise<Job> {
  const deadline = Date.now() + (opts.timeoutMs ?? 300000);
  for (;;) {
    const job = await api.job(jobId);
    opts.onProgress?.(job);
    if (["done", "failed", "cancelled"].includes(job.state)) return job;
    if (Date.now() > deadline) throw new Error(`job ${jobId} timed out (still ${job.state})`);
    await new Promise((r) => setTimeout(r, 400));
  }
}

/** Submit a job and wait for it, surfacing progress; throws on failure. */
export async function runJob(
  submit: () => Promise<Job>,
  onProgress?: (job: Job) => void,
  timeoutMs?: number,
): Promise<Job> {
  const job = await submit();
  onProgress?.(job);
  const done = await waitJob(job.job_id, { onProgress, timeoutMs });
  if (done.state !== "done") {
    throw new Error(done.error ?? `job ${done.job_type} ${done.state}`);
  }
  return done;
}
