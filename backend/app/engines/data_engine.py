"""Data Engine (TASK-02) — the single managed write path to DuckDB.

Responsibilities: fetch through the provider interface, validate every
bar (fail-closed), dedup by natural key + content hash, write through
:class:`Store` only, record ingest batches and quality issues in SQLite,
build immutable Parquet dataset snapshots with SHA-256, and answer
point-in-time queries (only rows with ``available_ts <= decision_time``).
"""

from __future__ import annotations

import hashlib
import itertools
import uuid
from datetime import UTC, date, datetime, timedelta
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
    def ingest_bars(
        self,
        provider_name: str,
        bars: list[Bar],
        dataset_id: str,
        *,
        instrument: Instrument | None = None,
        expected_count: int | None = None,
        source_location: str = "",
    ) -> dict:
        """Validate + store a batch of bars (Stage 02 generic ingest).

        Fail-closed on validation errors. Dedup by natural key + content
        hash; a republication with different content becomes the next
        revision (never overwrites history). Quality warnings (missing
        bars vs expectation, in-batch duplicates, >30% jumps) are
        recorded, not silently dropped.
        """
        batch_id = str(uuid.uuid4())
        problems: list[tuple[Bar, list[str]]] = []
        for bar in bars:
            found = validate_bar(bar)
            if found:
                problems.append((bar, found))
        if problems:
            target = (
                instrument.instrument_id if instrument else (bars[0].instrument_id if bars else "")
            )
            self.store.record_quality_issue(
                batch_id,
                target,
                dataset_id,
                "validation_failed",
                "error",
                f"{len(problems)} bars failed validation; batch withheld",
            )
            raise ValidationError(
                f"{len(problems)} of {len(bars)} bars failed validation (first: {problems[0][1]})"
            )
        if instrument is not None:
            self.store.upsert_instrument(instrument, provider=provider_name)
        # In-batch duplicates (same natural key + content).
        seen: set[tuple] = set()
        unique: list[Bar] = []
        in_batch_dup = 0
        for bar in bars:
            key = (bar.instrument_id, bar.interval, bar.bar_start, bar.content_hash())
            if key in seen:
                in_batch_dup += 1
                continue
            seen.add(key)
            unique.append(bar)
        if in_batch_dup:
            self.store.record_quality_issue(
                batch_id,
                instrument.instrument_id if instrument else unique[0].instrument_id,
                dataset_id,
                "duplicate_bars",
                "warning",
                f"{in_batch_dup} duplicate bars in batch deduplicated",
            )
        if expected_count is not None and len(unique) < expected_count:
            self.store.record_quality_issue(
                batch_id,
                instrument.instrument_id if instrument else "",
                dataset_id,
                "missing_bars",
                "warning",
                f"expected {expected_count} bars, received {len(unique)}",
            )
        # Price-jump sanity (KRX daily limit is 30%; intraday jumps beyond
        # that indicate bad ticks or unadjusted corporate actions).
        ordered = sorted(unique, key=lambda b: b.bar_start)
        for prev, cur in itertools.pairwise(ordered):
            if prev.close > 0 and abs(cur.close / prev.close - 1) > Decimal("0.30"):
                self.store.record_quality_issue(
                    batch_id,
                    cur.instrument_id,
                    dataset_id,
                    "price_jump",
                    "warning",
                    f"close jump {prev.close} -> {cur.close} at {cur.bar_start}",
                )
                break
        rows = self._revision_rows(unique, dataset_id)
        inserted = self.store.insert_bars(rows)
        duplicates = len(rows) - inserted + in_batch_dup
        batch_hash = hashlib.sha256("".join(b.content_hash() for b in bars).encode()).hexdigest()
        self.store.meta_execute(
            """INSERT INTO ingest_batches
               (batch_id, provider, requested_range, rows_received, rows_inserted,
                rows_duplicate, hash, source_location, retries, exclusions, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?)""",
            (
                batch_id,
                provider_name,
                dataset_id,
                len(bars),
                inserted,
                duplicates,
                batch_hash,
                source_location or f"provider:{provider_name}",
                datetime.now(UTC).isoformat(),
            ),
        )
        return {
            "batch_id": batch_id,
            "provider": provider_name,
            "data_kind": "mock" if provider_name == "mock" else "live",
            "dataset_id": dataset_id,
            "rows_received": len(bars),
            "rows_inserted": inserted,
            "rows_duplicate": duplicates,
            "sha256": batch_hash,
            "last_available_ts": str(max(b.available_ts for b in bars if b.available_ts))
            if bars
            else None,
        }

    def _revision_rows(self, bars: list[Bar], dataset_id: str) -> list[dict]:
        """Assign next revision when content changed for an existing bar."""
        if not bars:
            return []
        keys = {(b.instrument_id, b.interval) for b in bars}
        existing: dict[tuple, list[tuple[int, str]]] = {}
        for instrument_id, interval in keys:
            for bar_start, revision, content_hash in self.store.query_bars(
                """SELECT bar_start, revision, content_hash FROM price_bars
                   WHERE instrument_id = ? AND interval = ? AND dataset_id = ?""",
                [instrument_id, interval, dataset_id],
            ):
                existing.setdefault((instrument_id, interval, str(bar_start)), []).append(
                    (revision, content_hash)
                )
        rows = []
        for bar in bars:
            row = self._bar_row(bar, dataset_id)
            prior = existing.get((bar.instrument_id, bar.interval, str(bar.bar_start)), [])
            if prior and all(h != bar.content_hash() for _, h in prior):
                max_rev = max(r for r, _ in prior)
                if row["revision"] <= max_rev:
                    row["revision"] = max_rev + 1
            rows.append(row)
        return rows

    def ingest_day(
        self,
        provider: ProviderAdapter,
        instrument: Instrument,
        interval: str,
        day: date,
        dataset_id: str,
    ) -> dict:
        """Fetch one day of bars and store them. Returns ingest statistics."""
        bars = provider.fetch_bars(instrument, interval, day)
        expected = {"1m": 390, "5m": 78}.get(interval)
        result = self.ingest_bars(
            provider.name,
            bars,
            dataset_id,
            instrument=instrument,
            expected_count=expected if bars else None,
        )
        return {
            **result,
            "instrument_id": instrument.instrument_id,
            "interval": interval,
            "day": day.isoformat(),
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

    # -- point-in-time query (F01/F06 isolation) --------------------------
    @staticmethod
    def _isolation(provider: str | None, dataset_id: str | None) -> tuple[str, list]:
        clauses, params = [], []
        if provider:
            clauses.append("provider = ?")
            params.append(provider)
        if dataset_id:
            clauses.append("dataset_id = ?")
            params.append(dataset_id)
        return (" AND " + " AND ".join(clauses)) if clauses else "", params

    def bars_as_of(
        self,
        instrument_id: str,
        interval: str,
        decision_time: datetime,
        limit: int = 500,
        provider: str | None = None,
        dataset_id: str | None = None,
    ) -> pd.DataFrame:
        """Bars usable at ``decision_time`` within one provider/dataset scope.

        Point-in-time discipline: only rows with ``available_ts <=
        decision_time``; when several revisions of the same bar were
        available by then, the highest revision wins (a later revision
        never leaks into an earlier decision)."""
        iso, params = self._isolation(provider, dataset_id)
        return self.store.query_bars_df(
            f"""SELECT * FROM (
                  SELECT *, ROW_NUMBER() OVER (
                      PARTITION BY bar_start
                      ORDER BY revision DESC, available_ts DESC) AS _rn
                  FROM price_bars
                  WHERE instrument_id = ? AND interval = ?
                    AND available_ts IS NOT NULL AND available_ts <= ?{iso}
                ) WHERE _rn = 1
                ORDER BY bar_start DESC LIMIT ?""",
            [instrument_id, interval, decision_time, *params, limit],
        ).sort_values("bar_start")

    def latest_bars(
        self,
        instrument_id: str,
        interval: str,
        limit: int = 500,
        provider: str | None = None,
        dataset_id: str | None = None,
    ) -> pd.DataFrame:
        iso, params = self._isolation(provider, dataset_id)
        return self.store.query_bars_df(
            f"""SELECT * FROM (
                  SELECT *, ROW_NUMBER() OVER (
                      PARTITION BY bar_start
                      ORDER BY revision DESC, available_ts DESC) AS _rn
                  FROM price_bars
                  WHERE instrument_id = ? AND interval = ?{iso}
                ) WHERE _rn = 1
                ORDER BY bar_start DESC LIMIT ?""",
            [instrument_id, interval, *params, limit],
        ).sort_values("bar_start")

    def coverage(
        self,
        instrument_id: str,
        interval: str,
        provider: str | None = None,
        dataset_id: str | None = None,
    ) -> dict:
        iso, params = self._isolation(provider, dataset_id)
        rows = self.store.query_bars(
            f"""SELECT COUNT(*), MIN(bar_start), MAX(bar_start)
                FROM price_bars WHERE instrument_id = ? AND interval = ?{iso}""",
            [instrument_id, interval, *params],
        )
        count, first, last = rows[0]
        return {
            "instrument_id": instrument_id,
            "interval": interval,
            "provider": provider,
            "dataset_id": dataset_id,
            "bars": count,
            "first_bar": str(first) if first else None,
            "last_bar": str(last) if last else None,
        }

    def dataset_bars(
        self,
        dataset_id: str,
        instrument_id: str,
        interval: str,
        start: str,
        end: str,
    ) -> pd.DataFrame:
        """F01: bars of the *specified fixed dataset* only.

        Resolution order: (1) immutable Parquet snapshot recorded for
        ``dataset_id`` (SHA verified), (2) price_bars rows carrying exactly
        this dataset_id. Never falls back to unscoped table scans — an
        unknown dataset is an error, not silently other data."""
        rows = self.store.meta_query(
            "SELECT file_path, sha256 FROM datasets WHERE dataset_id = ?", (dataset_id,)
        )
        if rows:
            path = Path(rows[0]["file_path"])
            if not path.exists():
                raise ValueError(f"dataset snapshot file missing for {dataset_id}: {path}")
            if not self.verify_dataset(dataset_id):
                raise ValueError(f"dataset snapshot SHA-256 mismatch for {dataset_id}")
            df = pd.read_parquet(path)
            if len(df):
                df = df[
                    (df["instrument_id"] == instrument_id) & (df["interval"] == interval)
                ].copy()
                starts = pd.to_datetime(df["bar_start"], utc=True)
                lo = pd.Timestamp(start, tz="UTC")
                hi = pd.Timestamp(end, tz="UTC") + timedelta(days=1)
                df = df[(starts >= lo) & (starts < hi)]
            return self._latest_revision(df)
        df = self.store.query_bars_df(
            """SELECT * FROM price_bars
               WHERE dataset_id = ? AND instrument_id = ? AND interval = ?
                 AND bar_start >= ? AND bar_start < ?::DATE + INTERVAL 1 DAY
               ORDER BY bar_start""",
            [dataset_id, instrument_id, interval, start, end],
        )
        if len(df) == 0:
            raise ValueError(
                f"fixed dataset {dataset_id!r} has no {interval} bars for "
                f"{instrument_id} in {start}..{end}; collect/snapshot it first "
                "(backtest never substitutes unscoped bars)"
            )
        return self._latest_revision(df)

    @staticmethod
    def _latest_revision(df: pd.DataFrame) -> pd.DataFrame:
        if len(df) == 0 or "revision" not in df.columns:
            return df.sort_values("bar_start").reset_index(drop=True) if len(df) else df
        df = df.sort_values(["bar_start", "revision"]).drop_duplicates("bar_start", keep="last")
        return df.sort_values("bar_start").reset_index(drop=True)

    # -- snapshots ---------------------------------------------------------
    def snapshot_dataset(
        self,
        dataset_id: str,
        kind: str,
        sql: str,
        code_version: str,
        seed: int,
        provider: str = "",
    ) -> dict:
        """Write an immutable Parquet snapshot of a query result and record
        its SHA-256 in SQLite. Never modified in place. Provider/data_kind
        provenance is recorded for Mock/Live isolation."""
        df = self.store.query_bars_df(sql)
        path: Path = self.store.parquet_path(dataset_id)
        df.to_parquet(path, index=False)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        data_kind = "mock" if provider == "mock" else ("live" if provider else kind)
        self.store.meta_execute(
            """INSERT OR REPLACE INTO datasets
               (dataset_id, kind, file_path, sha256, row_count, coverage,
                code_version, strategy_versions, cost_policy, seed, created_at,
                provider, data_kind)
               VALUES (?, ?, ?, ?, ?, '', ?, '', '', ?, ?, ?, ?)""",
            (
                dataset_id,
                kind,
                str(path),
                digest,
                len(df),
                code_version,
                seed,
                datetime.now(UTC).isoformat(),
                provider,
                data_kind,
            ),
        )
        return {
            "dataset_id": dataset_id,
            "file": str(path),
            "sha256": digest,
            "rows": len(df),
            "provider": provider,
            "data_kind": data_kind,
        }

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
