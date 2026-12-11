// API client for the MSPilot backend (REST + SSE).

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
  data_kind: "mock" | "live";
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
}

export interface Health {
  status: string;
  version: string;
  started_at: string;
  dependencies: Record<string, boolean>;
  providers: { provider: string; version: string; configured: boolean }[];
}

async function get<T>(path: string): Promise<T> {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json() as Promise<T>;
}

async function post<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const text = await r.text();
    throw new Error(`${path}: ${r.status} ${text}`);
  }
  return r.json() as Promise<T>;
}

export const api = {
  health: () => get<Health>("/api/v1/health"),
  instruments: () => get<Instrument[]>("/api/v1/instruments"),
  bars: (id: string, interval: string, limit = 500) =>
    get<{ instrument_id: string; interval: string; bars: Bar[] }>(
      `/api/v1/instruments/${id}/bars?interval=${interval}&limit=${limit}`,
    ),
  coverage: () =>
    get<{ instrument_id: string; interval: string; bars: number; first_bar: string; last_bar: string }[]>(
      "/api/v1/coverage",
    ),
  jobs: () => get<Job[]>("/api/v1/jobs"),
  job: (id: string) => get<Job>(`/api/v1/jobs/${id}`),
  cancelJob: (id: string) => post<{ job_id: string; cancel_requested: boolean }>(`/api/v1/jobs/${id}/cancel`, {}),
  strategies: () =>
    get<{ strategy_id: string; version: string; name: string; params: Record<string, number> }[]>(
      "/api/v1/strategies",
    ),
  ranking: (strategyId: string) =>
    get<{ rank: number; instrument_id: string; signal: string; score: number; rationale: string }[]>(
      `/api/v1/ranking?strategy_id=${strategyId}`,
    ),
  datasets: () => get<any[]>("/api/v1/datasets"),
  qualityIssues: () => get<any[]>("/api/v1/quality-issues"),
  events: () => get<any[]>("/api/v1/events?limit=30"),
  collect: (day: string) => post<Job>("/api/v1/jobs/collection", { day }),
  evaluate: (strategyId: string) =>
    post<Job>("/api/v1/jobs/evaluate", { strategy_id: strategyId, instrument_id: "005930", interval: "1d" }),
  backtest: (body: { strategy_id: string; instrument_id: string; start: string; end: string; fee_rate: number; slippage_bp: number; seed: number }) =>
    post<Job>("/api/v1/jobs/backtest", body),
};

export async function waitJob(jobId: string, timeoutMs = 120000): Promise<Job> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const job = await api.job(jobId);
    if (["done", "failed", "cancelled"].includes(job.state)) return job;
    if (Date.now() > deadline) throw new Error(`job ${jobId} timed out`);
    await new Promise((r) => setTimeout(r, 300));
  }
}
