# ROADMAP.md — MSPilot0001 KRX Quantitative Analysis Server

- Work order: WO-MSP-0001 · PoC B0.1
- Status: Gate A **approved 2026-12-11 12:44 KST**; TASK-02–07 complete, Gate B verification done — see QA_REPORT.md (verdict: PARTIAL PASS — only G11 blocked by environment, see report).

## B0.1 tasks

| Task | Scope | Gate |
|---|---|---|
| **TASK-01 — Repository Bootstrap** | Identifier allocation, independent repo + `beta` branch, README / Architecture / Roadmap, dev-run-test environments, Gate A package | → **Gate A** |
| **TASK-02 — Data Engine** | Common data contract, provider interface, Mock provider (real), storage (DuckDB + SQLite WAL + Parquet), dedup, SHA-256 integrity, point-in-time query | Gate B |
| **TASK-03 — Dynamic Runtime** | Event dispatcher, scheduler, job manager, duplicate/restart/failure/cancel handling, SSE updates | Gate B |
| **TASK-04 — Baseline Analysis Engine** | Strategy A Momentum, Strategy B Mean Reversion (modular, versioned) | Gate B |
| **TASK-05 — Backtest PoC** | Backtest engine on the same data contract; metrics + lookahead/cost/reproducibility verification | Gate B |
| **TASK-06 — Web Dashboard** | Overview, Market, Screener, Strategy, Backtest, Data Manager, Settings | Gate B |
| **TASK-07 — Deployment Preparation** | Env-var config, systemd units, external data dir, health check, logs, install/run guide | Gate B |

## Gates

- **Gate A — Architecture Review** (after TASK-01): submit project identifier,
  repository configuration, architecture diagram, data contract, runtime and
  storage design, UI wireframe, expected resource usage. **No large-scale
  implementation before PO approval.** — **APPROVED 2026-12-11 12:44 KST.**
- **Gate B — Functional PoC** (after Gate A): TASK-02–07, then verify the full
  Mock-provider flow end to end:
  Mock Market Data → Ingestion → Storage → Feature Generation →
  Strategy Evaluation → Ranking / Backtest → Web Dashboard.
  — **Executed 2026-12-11; verdict PARTIAL PASS (12/13 gates PASS, G11 BLOCKED — environment). See QA_REPORT.md.**

## Acceptance criteria (WO-MSP-0001 §13)

G01 backend runs · G02 frontend runs · G03 mock quotes collected dynamically ·
G04 data persisted + recovered after restart · G05 dedup · G06 event-based
feature generation · G07 two baseline strategies work · G08 backtest
reproducibility · G09 lookahead-leakage prevention test · G10 SSE status
updates · G11 desktop/mobile UI verification · G12 failure/cancel/duplicate
handling · G13 CPU/RAM/storage usage measured.
Unexecuted verification is never reported as PASS.

## After B0.1 (not committed; PO decides)

- **B0.2** — One real provider adapter (KIS or Kiwoom) behind credentials,
  only after provider terms, rate limits, and cost are confirmed; live-data
  handling and redistribution rules resolved.
- **B0.3** — Additional strategies from the 24-candidate set, only after
  baseline strategies are independently validated.
- **Later** — ML comparison, regime classification, paper-trading simulation —
  each as its own gated work order. Automated live trading is out of scope
  for the MSPilot family unless a separate PO decision authorizes it.

## Non-goals

Real automated trading, real-account orders, return guarantees, large ML/DL,
all 24 strategies, LLM investment decisions, unauthorized production
deployment, unauthorized redistribution of real market data.
