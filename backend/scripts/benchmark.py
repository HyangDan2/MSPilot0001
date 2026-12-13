"""Stage 07 resource benchmark (WO-MSP-0002 R1.0 RC).

Measures, per universe scale (10 / 100 / 500 / 2,500 instruments), on
synthetic deterministic daily bars (250 sessions):

- ingestion throughput through the managed store write path + storage size
- feature computation for the full universe (real ``compute_features``)
- ranking sort of the universe by feature score
- portfolio backtest wall time (universe capped at 100 instruments for the
  backtest leg; the cap is reported, not hidden)
- process peak RSS

Numbers are whatever machine runs this script. VM numbers must never be
reported as Raspberry Pi 5 measurements.

Usage (from backend/):
    .venv/bin/python scripts/benchmark.py [--scales 10,100,500,2500] [--json out.json]
"""

from __future__ import annotations

import argparse
import json
import resource
import shutil
import sys
import tempfile
import threading
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd

from app.config import Settings
from app.engines.features import compute_features
from app.services import AppServices

SESSIONS = 250
BACKTEST_CAP = 100


def weekdays(start: date, count: int) -> list[date]:
    days: list[date] = []
    d = start
    while len(days) < count:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def synthetic_universe(n: int, days: list[date]):
    """Deterministic geometric-random-walk daily bars for n instruments."""
    rng = np.random.default_rng(20261213)
    rows: list[dict] = []
    frames: dict[str, pd.DataFrame] = {}
    for i in range(n):
        code = f"{i:06d}"
        drift = rng.normal(0.0002, 0.0006)
        vol = rng.uniform(0.008, 0.03)
        rets = rng.normal(drift, vol, len(days))
        close = 10000.0 * np.exp(np.cumsum(rets))
        volume = rng.integers(10_000, 1_000_000, len(days))
        frames[code] = pd.DataFrame({"close": close, "volume": volume})
        for j, day in enumerate(days):
            ts = datetime(day.year, day.month, day.day, tzinfo=UTC)
            c = Decimal(str(round(float(close[j]), 2)))
            rows.append(
                {
                    "instrument_id": code,
                    "isin": None,
                    "ticker": code,
                    "exchange": "KRX",
                    "market": "KOSPI",
                    "open": c,
                    "high": c,
                    "low": c,
                    "close": c,
                    "volume": int(volume[j]),
                    "amount": c * int(volume[j]),
                    "interval": "1d",
                    "bar_start": ts,
                    "event_ts": ts,
                    "received_ts": ts,
                    "available_ts": ts,
                    "provider": "mock",
                    "revision": 1,
                    "dataset_id": "mock-benchmark",
                    "price_basis": "raw",
                    "quality_flags": [],
                    "content_hash": f"bench-{code}-{j}",
                }
            )
    return rows, frames


def bench_scale(n: int, days: list[date]) -> dict:
    data_dir = Path(tempfile.mkdtemp(prefix=f"msp-bench-{n}-"))
    services = AppServices(Settings(data_dir=data_dir))
    try:
        rows, frames = synthetic_universe(n, days)

        t0 = time.perf_counter()
        inserted = 0
        batch = 100_000
        for i in range(0, len(rows), batch):
            inserted += services.store.insert_bars(rows[i : i + batch])
        ingest_s = time.perf_counter() - t0
        assert inserted == len(rows), (inserted, len(rows))
        duckdb_mb = services.settings.duckdb_path.stat().st_size / 1e6

        decision = datetime(days[-1].year, days[-1].month, days[-1].day, tzinfo=UTC)
        t0 = time.perf_counter()
        scores = {}
        for code, frame in frames.items():
            feats = compute_features(frame, decision)
            scores[code] = feats["z_score"]
        feature_s = time.perf_counter() - t0

        t0 = time.perf_counter()
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        ranking_s = time.perf_counter() - t0
        assert len(ranked) == n

        bt_ids = [code for code, _ in ranked[: min(n, BACKTEST_CAP)]]
        t0 = time.perf_counter()
        result = services.job_portfolio_backtest(
            "bench",
            threading.Event(),
            "momentum",
            bt_ids,
            days[0].isoformat(),
            days[-1].isoformat(),
            "mock-benchmark",
            policy_name="swing",
        )
        backtest_s = time.perf_counter() - t0
        assert "metrics" in result or "run_id" in result, list(result)[:10]

        rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        return {
            "instruments": n,
            "sessions": len(days),
            "rows": len(rows),
            "ingest_s": round(ingest_s, 3),
            "ingest_rows_per_s": round(len(rows) / ingest_s),
            "duckdb_mb": round(duckdb_mb, 2),
            "feature_universe_s": round(feature_s, 3),
            "ranking_s": round(ranking_s, 4),
            "backtest_instruments": len(bt_ids),
            "backtest_s": round(backtest_s, 3),
            "peak_rss_mb": round(rss_mb, 1),
        }
    finally:
        services.store.close()
        shutil.rmtree(data_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scales", default="10,100,500,2500")
    parser.add_argument("--json", default=None, help="also write JSON results here")
    args = parser.parse_args()
    days = weekdays(date(2025, 12, 1), SESSIONS)
    results = []
    for n in [int(s) for s in args.scales.split(",") if s.strip()]:
        r = bench_scale(n, days)
        results.append(r)
        print(
            f"n={r['instruments']:>5} rows={r['rows']:>7} "
            f"ingest={r['ingest_s']:.2f}s ({r['ingest_rows_per_s']:,} rows/s) "
            f"duckdb={r['duckdb_mb']:.1f}MB feature={r['feature_universe_s']:.2f}s "
            f"ranking={r['ranking_s']:.3f}s "
            f"backtest[{r['backtest_instruments']}]={r['backtest_s']:.2f}s "
            f"rss={r['peak_rss_mb']:.0f}MB"
        )
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
