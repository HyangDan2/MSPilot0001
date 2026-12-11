"""Data Engine (TASK-02) — the single managed write path to DuckDB.

Responsibilities: fetch through the provider interface, validate every
bar (fail-closed), dedup by natural key + content hash, write through
:class:`Store` only, record ingest batches and quality issues in SQLite,
build immutable Parquet dataset snapshots with SHA-256, and answer
point-in-time queries (only rows with ``available_ts <= decision_time``).
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

from ..models import Bar, Instrument
from ..providers import ProviderAdapter
from ..store import Store


class ValidationError(ValueError):
    """A bar failed validation; the whole batch is withheld (fail-closed)."""


def validate_bar(bar: Bar) -> list[str]:
    """Return a list of validation problems (empty = valid)."""
    problems: list[str] = []
    if bar.high < max(bar.open, bar.close):
        problems.append("high_below_max_oc")
    if bar.low > min(bar.open, bar.close):
        problems.append("low_above_min_oc")
    if bar.volume < 0:
        problems.append("negative_volume")
    if bar.open <= 0 or bar.high <= 0 or bar.low <= 0 or bar.close <= 0:
        problems.append("non_positive_price")
    if bar.available_ts is not None and bar.available_ts < bar.event_ts:
        problems.append("available_before_event")
    if not bar.instrument_id or len(bar.instrument_id) != 6:
        problems.append("bad_instrument_id")
    return problems


class DataEngine:
    def __init__(self, store: Store) -> None:
        self.store = store

    # -- ingestion -------------------------------------------------------
    def ingest_day(
        self,
        provider: ProviderAdapter,
        instrument: Instrument,
        interval: str,
        day: date,
        dataset_id: str,
    ) -> dict:
        """Fetch one day of bars and store them. Returns ingest statistics."""
        batch_id = str(uuid.uuid4())
        bars = provider.fetch_bars(instrument, interval, day)
        problems: list[tuple[Bar, list[str]]] = []
        for bar in bars:
            found = validate_bar(bar)
            if found:
                problems.append((bar, found))
        if problems:
            # Fail-closed: withhold the whole batch, record why.
            self.store.record_quality_issue(
                batch_id,
                instrument.instrument_id,
                f"{day.isoformat()} {interval}",
                "validation_failed",
                "error",
                f"{len(problems)} bars failed validation; batch withheld",
            )
            raise ValidationError(
                f"{len(problems)} of {len(bars)} bars failed validation (first: {problems[0][1]})"
            )
        rows = [self._bar_row(b, dataset_id) for b in bars]
        inserted = self.store.insert_bars(rows)
        duplicates = len(rows) - inserted
        batch_hash = hashlib.sha256("".join(b.content_hash() for b in bars).encode()).hexdigest()
        self.store.meta_execute(
            """INSERT INTO ingest_batches
               (batch_id, provider, requested_range, rows_received, rows_inserted,
                rows_duplicate, hash, source_location, retries, exclusions, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)""",
            (
                batch_id,
                provider.name,
                f"{instrument.instrument_id} {interval} {day.isoformat()}",
                len(bars),
                inserted,
                duplicates,
                batch_hash,
                f"provider:{provider.name}",
                datetime.now(UTC).isoformat(),
            ),
        )
        return {
            "batch_id": batch_id,
            "provider": provider.name,
            "instrument_id": instrument.instrument_id,
            "interval": interval,
            "day": day.isoformat(),
            "rows_received": len(bars),
            "rows_inserted": inserted,
            "rows_duplicate": duplicates,
            "sha256": batch_hash,
        }

    @staticmethod
    def _bar_row(bar: Bar, dataset_id: str) -> dict:
        return {
            "instrument_id": bar.instrument_id,
            "isin": bar.isin,
            "ticker": bar.ticker,
            "exchange": bar.exchange,
            "market": bar.market,
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
            "amount": bar.amount if bar.amount is not None else Decimal(0),
            "interval": bar.interval,
            "bar_start": bar.bar_start,
            "event_ts": bar.event_ts,
            "received_ts": bar.received_ts,
            "available_ts": bar.available_ts,
            "provider": bar.provider,
            "revision": bar.revision,
            "dataset_id": dataset_id,
            "price_basis": bar.price_basis,
            "quality_flags": list(bar.quality_flags),
            "content_hash": bar.content_hash(),
        }

    # -- point-in-time query ----------------------------------------------
    def bars_as_of(
        self,
        instrument_id: str,
        interval: str,
        decision_time: datetime,
        limit: int = 500,
    ) -> pd.DataFrame:
        """Bars usable at ``decision_time`` — only rows with
        ``available_ts <= decision_time`` (point-in-time discipline)."""
        return self.store.query_bars_df(
            """SELECT * FROM price_bars
               WHERE instrument_id = ? AND interval = ?
                 AND available_ts IS NOT NULL AND available_ts <= ?
               ORDER BY bar_start DESC LIMIT ?""",
            [instrument_id, interval, decision_time, limit],
        ).sort_values("bar_start")

    def latest_bars(self, instrument_id: str, interval: str, limit: int = 500) -> pd.DataFrame:
        return self.store.query_bars_df(
            """SELECT * FROM price_bars
               WHERE instrument_id = ? AND interval = ?
               ORDER BY bar_start DESC LIMIT ?""",
            [instrument_id, interval, limit],
        ).sort_values("bar_start")

    def coverage(self, instrument_id: str, interval: str) -> dict:
        rows = self.store.query_bars(
            """SELECT COUNT(*), MIN(bar_start), MAX(bar_start)
               FROM price_bars WHERE instrument_id = ? AND interval = ?""",
            [instrument_id, interval],
        )
        count, first, last = rows[0]
        return {
            "instrument_id": instrument_id,
            "interval": interval,
            "bars": count,
            "first_bar": str(first) if first else None,
            "last_bar": str(last) if last else None,
        }

    # -- snapshots ---------------------------------------------------------
    def snapshot_dataset(
        self,
        dataset_id: str,
        kind: str,
        sql: str,
        code_version: str,
        seed: int,
    ) -> dict:
        """Write an immutable Parquet snapshot of a query result and record
        its SHA-256 in SQLite. Never modified in place."""
        df = self.store.query_bars_df(sql)
        path: Path = self.store.parquet_path(dataset_id)
        df.to_parquet(path, index=False)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.store.meta_execute(
            """INSERT OR REPLACE INTO datasets
               (dataset_id, kind, file_path, sha256, row_count, coverage,
                code_version, strategy_versions, cost_policy, seed, created_at)
               VALUES (?, ?, ?, ?, ?, '', ?, '', '', ?, ?)""",
            (
                dataset_id,
                kind,
                str(path),
                digest,
                len(df),
                code_version,
                seed,
                datetime.now(UTC).isoformat(),
            ),
        )
        return {"dataset_id": dataset_id, "file": str(path), "sha256": digest, "rows": len(df)}

    def verify_dataset(self, dataset_id: str) -> bool:
        """Recompute the snapshot SHA-256 and compare with the record."""
        rows = self.store.meta_query(
            "SELECT file_path, sha256 FROM datasets WHERE dataset_id = ?", (dataset_id,)
        )
        if not rows:
            return False
        path = Path(rows[0]["file_path"])
        if not path.exists():
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == rows[0]["sha256"]
