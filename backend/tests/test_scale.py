"""Stage 02 scale verification: full-universe batch ingestion efficiency.

Synthetic scale test (VM numbers, never Pi measurements): 2,500
instruments x 390 one-minute bars = 975,000 rows through the managed
write path, plus a 500-instrument Mock daily backfill through the
Collection Manager. Numbers are printed for the QA report.
"""

from __future__ import annotations

import shutil
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.models import Instrument
from app.providers import MockProvider


def _synthetic_rows(instruments: int, bars_per: int, day: date) -> list[dict]:
    base = datetime(day.year, day.month, day.day, 0, 0, tzinfo=UTC)
    rows = []
    for i in range(instruments):
        code = f"{i:06d}"
        for m in range(bars_per):
            start = base + timedelta(minutes=m)
            rows.append(
                {
                    "instrument_id": code,
                    "isin": None,
                    "ticker": code,
                    "exchange": "KRX",
                    "market": "KOSPI",
                    "open": Decimal(10000),
                    "high": Decimal(10100),
                    "low": Decimal(9900),
                    "close": Decimal(10050),
                    "volume": 1000 + m,
                    "amount": Decimal(10050000),
                    "interval": "1m",
                    "bar_start": start,
                    "event_ts": start,
                    "received_ts": start,
                    "available_ts": start,
                    "provider": "mock",
                    "revision": 1,
                    "dataset_id": "mock-scale",
                    "price_basis": "raw",
                    "quality_flags": [],
                    "content_hash": f"scale-{code}-{m}",
                }
            )
    return rows


def test_full_universe_batch_ingestion(tmp_services):
    rows = _synthetic_rows(2500, 390, date(2026, 9, 1))
    assert len(rows) == 975_000
    started = time.perf_counter()
    inserted = 0
    batch = 100_000
    for i in range(0, len(rows), batch):
        inserted += tmp_services.store.insert_bars(rows[i : i + batch])
    elapsed = time.perf_counter() - started
    assert inserted == 975_000
    # Dedup re-ingest of one batch inserts nothing.
    assert tmp_services.store.insert_bars(rows[:batch]) == 0
    db_bytes = tmp_services.settings.duckdb_path.stat().st_size
    print(
        f"\nSCALE 2500x390=975000 rows inserted in {elapsed:.2f}s "
        f"({975_000 / elapsed:,.0f} rows/s), duckdb file {db_bytes / 1e6:.1f} MB"
    )
    assert elapsed < 120  # generous bound; actual number recorded in QA report
    # Free the ~112 MB database immediately: /tmp may be a small tmpfs and
    # pytest retains recent tmp dirs.
    tmp_services.shutdown()
    shutil.rmtree(tmp_services.settings.data_dir, ignore_errors=True)


def test_500_instrument_mock_backfill(tmp_services):
    provider = MockProvider(tmp_services.settings)
    instruments = [
        Instrument(f"{i:06d}", None, f"{i:06d}", f"종목{i}", market="KOSPI") for i in range(500)
    ]
    started = time.perf_counter()
    result = tmp_services.collection.backfill(
        provider,
        instruments,
        ("1d",),
        date(2026, 9, 1),
        date(2026, 9, 3),
        "mock-scale-500",
    )
    elapsed = time.perf_counter() - started
    assert result["state"] == "done"
    assert result["rows_inserted"] == 1500
    print(f"\nSCALE 500 instruments x 3 days daily backfill in {elapsed:.2f}s")
