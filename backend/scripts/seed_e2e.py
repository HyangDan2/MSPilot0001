"""Seed the PoC demo dataset + run the full Mock flow end to end.

Usage (from backend/):
    MSP_DATA_DIR=../data .venv/bin/python scripts/seed_e2e.py

Ingests 111 weekdays of Mock 1m/5m/1d bars from 2026-09-01, evaluates both
strategies as of the last available bar, runs one backtest per strategy,
and snapshots the daily-bars dataset. Prints a summary with the numbers
the QA report records. Idempotent: re-running inserts nothing new.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import load_settings
from app.services import AppServices


def weekdays(start: date, count: int) -> list[date]:
    days: list[date] = []
    d = start
    while len(days) < count:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Seed the PoC demo dataset + run the full Mock flow."
    )
    parser.add_argument(
        "--days", type=int, default=111, help="weekdays to ingest from --start (default 111)"
    )
    parser.add_argument("--start", type=str, default="2026-09-01", help="first day YYYY-MM-DD")
    args = parser.parse_args()
    settings = load_settings()
    services = AppServices(settings)
    days = weekdays(date.fromisoformat(args.start), args.days)
    print(f"Seeding {len(days)} weekdays ({days[0]}..{days[-1]}) into {settings.data_dir}")
    total_inserted = 0
    for day in days:
        stats = services.collect_day(day, "mock")
        total_inserted += sum(b["rows_inserted"] for b in stats["batches"])
    print(f"Ingested: {total_inserted} new rows (dedup keeps re-runs at 0)")

    # Auxiliary Mock data (index bars, investor flow, disclosures,
    # financials) so the RC.2 chart screens have real stored inputs.
    aux_id = f"mock-aux-{days[0].isoformat()}..{days[-1].isoformat()}"
    aux = services.job_collect_aux(
        "seed-aux", _NoCancel(), "mock", days[0].isoformat(), days[-1].isoformat(), aux_id
    )
    print(f"Aux {aux_id}: " + ", ".join(f"{k} {v.get('inserted')}" for k, v in aux["aux"].items()))

    # Decision time: latest available bar.
    rows = services.store.query_bars(
        "SELECT MAX(available_ts) FROM price_bars WHERE interval = '1d'"
    )
    decision = rows[0][0]
    print(f"Decision time (latest 1d available_ts): {decision}")

    dataset_id = f"mock-{days[0].isoformat()}..{days[-1].isoformat()}"
    for strategy_id in ("momentum", "mean_reversion"):
        result = services.job_evaluate(
            f"seed-{strategy_id}",
            _NoCancel(),
            strategy_id,
            "1d",
            str(decision),
            dataset_id,
        )
        top = result["ranking"][:3]
        print(f"[{strategy_id}] evaluated 10 instruments; top 3:")
        for r in top:
            print(f"  #{r['rank']} {r['instrument_id']} {r['signal']} score {r['score']}")

    # Fixed dataset snapshot FIRST (F01): backtests read only this snapshot.
    snap = services.data_engine.snapshot_dataset(
        dataset_id,
        "mock",
        "SELECT * FROM price_bars WHERE interval = '1d' AND provider = 'mock' "
        f"AND bar_start >= DATE '{days[0].isoformat()}' "
        f"AND bar_start < DATE '{days[-1].isoformat()}' + INTERVAL 1 DAY",
        code_version="mspilot-0.1.0",
        seed=42,
    )
    print(f"Snapshot {snap['dataset_id']}: {snap['rows']} rows, sha256 {snap['sha256'][:16]}…")

    # Backtests on the fixed snapshot dataset.
    for strategy_id in ("momentum", "mean_reversion"):
        result = services.job_backtest(
            f"seed-bt-{strategy_id}",
            _NoCancel(),
            strategy_id,
            "005930",
            days[0].isoformat(),
            days[-1].isoformat(),
            0.00015,
            5.0,
            42,
            dataset_id,
        )
        print(
            f"[backtest {strategy_id} 005930] run {result['run_id']} "
            f"cum_return {result['cumulative_return']:+.2%} "
            f"win_rate {result['win_rate']:.0%} trades {result['trade_count']} "
            f"max_dd {result['max_drawdown']:.2%} costs {result['trading_costs']}"
        )

    print("OK")
    services.store.close()
    return 0


class _NoCancel:
    def is_set(self) -> bool:
        return False


if __name__ == "__main__":
    raise SystemExit(main())
