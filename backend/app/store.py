"""Storage layer (ARCHITECTURE.md §4, DATA_CONTRACT.md §2).

DuckDB is the analytical store (bars, features, signals, backtest outputs);
SQLite (WAL) is the metadata store (jobs, datasets, quality issues, events);
Parquet holds immutable dataset snapshots.

**Single managed write path:** all DuckDB writes go through
:class:`Store` methods called by the Data Engine. No engine, adapter, or
API handler writes to DuckDB directly. All access is serialized through
one lock per store because the underlying connections are not thread-safe.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from .config import Settings
from .models import MOCK_UNIVERSE

DUCKDB_SCHEMA = """
CREATE TABLE IF NOT EXISTS instruments (
    instrument_id VARCHAR PRIMARY KEY,
    isin VARCHAR, ticker VARCHAR, name VARCHAR,
    exchange VARCHAR, market VARCHAR, sector VARCHAR
);
CREATE TABLE IF NOT EXISTS price_bars (
    instrument_id VARCHAR, isin VARCHAR, ticker VARCHAR,
    exchange VARCHAR, market VARCHAR,
    open DECIMAL(18,2), high DECIMAL(18,2), low DECIMAL(18,2), close DECIMAL(18,2),
    volume BIGINT, amount DECIMAL(18,2),
    interval VARCHAR, bar_start TIMESTAMPTZ,
    event_ts TIMESTAMPTZ, received_ts TIMESTAMPTZ, available_ts TIMESTAMPTZ,
    provider VARCHAR, revision INTEGER, dataset_id VARCHAR,
    price_basis VARCHAR, quality_flags VARCHAR[], content_hash VARCHAR,
    PRIMARY KEY (instrument_id, interval, bar_start, provider, revision)
);
CREATE TABLE IF NOT EXISTS features (
    dataset_id VARCHAR, engine VARCHAR, instrument_id VARCHAR,
    decision_at TIMESTAMPTZ, spec_version VARCHAR,
    feature_json VARCHAR, input_available_ts TIMESTAMPTZ,
    PRIMARY KEY (dataset_id, engine, instrument_id, decision_at, spec_version)
);
CREATE TABLE IF NOT EXISTS signals (
    dataset_id VARCHAR, engine VARCHAR, strategy_id VARCHAR, strategy_version VARCHAR,
    instrument_id VARCHAR, decision_at TIMESTAMPTZ,
    signal VARCHAR, score DOUBLE, rationale VARCHAR, withheld_reason VARCHAR,
    PRIMARY KEY (dataset_id, engine, strategy_id, strategy_version, instrument_id, decision_at)
);
CREATE TABLE IF NOT EXISTS backtest_trades (
    run_id VARCHAR, trade_id INTEGER,
    instrument_id VARCHAR, side VARCHAR,
    entry_ts TIMESTAMPTZ, entry_price DECIMAL(18,2),
    exit_ts TIMESTAMPTZ, exit_price DECIMAL(18,2),
    quantity INTEGER, fee DECIMAL(18,2), slippage DECIMAL(18,2),
    pnl DECIMAL(18,2), return_pct DOUBLE,
    PRIMARY KEY (run_id, trade_id)
);
CREATE TABLE IF NOT EXISTS backtest_equity (
    run_id VARCHAR, ts TIMESTAMPTZ, equity DECIMAL(18,2), PRIMARY KEY (run_id, ts)
);
"""

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS providers (
    provider TEXT PRIMARY KEY, adapter_version TEXT, config_hash TEXT,
    rate_limit_policy TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS ingest_batches (
    batch_id TEXT PRIMARY KEY, provider TEXT, requested_range TEXT,
    rows_received INTEGER, rows_inserted INTEGER, rows_duplicate INTEGER,
    hash TEXT, source_location TEXT, retries INTEGER, exclusions TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS datasets (
    dataset_id TEXT PRIMARY KEY, kind TEXT, file_path TEXT, sha256 TEXT,
    row_count INTEGER, coverage TEXT, code_version TEXT,
    strategy_versions TEXT, cost_policy TEXT, seed INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY, job_type TEXT, target TEXT, window TEXT,
    identity_key TEXT UNIQUE, state TEXT, progress INTEGER,
    result_json TEXT, error TEXT, cancel_requested INTEGER,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS quality_issues (
    issue_id TEXT PRIMARY KEY, batch_id TEXT, target TEXT, time_range TEXT,
    check_code TEXT, severity TEXT, handling TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT,
    payload_json TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS experiment_runs (
    run_id TEXT PRIMARY KEY, strategy_id TEXT, strategy_version TEXT,
    config_json TEXT, dataset_id TEXT, seed INTEGER, result_json TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS schedules (
    schedule_id TEXT PRIMARY KEY, job_type TEXT, cron_expr TEXT,
    target TEXT, enabled INTEGER
);
"""


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    """Owns both database connections and every write to them."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        settings.ensure_dirs()
        self._duck_lock = threading.RLock()
        self._meta_lock = threading.RLock()
        self.duck = duckdb.connect(str(settings.duckdb_path))
        self.meta = sqlite3.connect(str(settings.sqlite_path), check_same_thread=False)
        self.meta.row_factory = sqlite3.Row
        self.meta.execute("PRAGMA journal_mode=WAL")
        self.meta.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    # -- schema ---------------------------------------------------------
    def _init_schema(self) -> None:
        with self._duck_lock:
            self.duck.execute(DUCKDB_SCHEMA)
            self._seed_instruments()
        with self._meta_lock:
            self.meta.executescript(SQLITE_SCHEMA)
            self.meta.commit()

    def _seed_instruments(self) -> None:
        for inst in MOCK_UNIVERSE:
            self.duck.execute(
                "INSERT OR IGNORE INTO instruments VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    inst.instrument_id,
                    inst.isin,
                    inst.ticker,
                    inst.name,
                    inst.exchange,
                    inst.market,
                    inst.sector,
                ],
            )

    # -- DuckDB: single managed write path ------------------------------
    def insert_bars(self, rows: list[dict[str, Any]]) -> int:
        """Insert bars; identical content is a no-op (dedup by PK + hash).

        Uses DuckDB's vectorized DataFrame ingest — ``executemany`` with
        Python objects is ~100x slower for this workload. Returns the
        number of rows actually inserted.
        """
        if not rows:
            return 0
        import pandas as pd

        with self._duck_lock:
            before = self.duck.execute("SELECT COUNT(*) FROM price_bars").fetchall()[0][0]
            df = pd.DataFrame(rows)
            # Vectorized ingest; Decimal -> float is exact for 2-decimal KRW prices
            # because the target column is DECIMAL(18,2).
            for col in ("open", "high", "low", "close", "amount"):
                df[col] = df[col].astype(float)
            self.duck.register("bars_df", df)
            try:
                self.duck.execute(
                    """INSERT OR IGNORE INTO price_bars
                       SELECT instrument_id, isin, ticker, exchange, market,
                              open::DECIMAL(18,2), high::DECIMAL(18,2),
                              low::DECIMAL(18,2), close::DECIMAL(18,2),
                              volume, amount::DECIMAL(18,2), interval, bar_start,
                              event_ts, received_ts, available_ts, provider,
                              revision, dataset_id, price_basis, quality_flags,
                              content_hash FROM bars_df"""
                )
            finally:
                self.duck.unregister("bars_df")
            after = self.duck.execute("SELECT COUNT(*) FROM price_bars").fetchall()[0][0]
        return after - before

    def query_bars(self, sql: str, params: list[Any] | None = None):
        with self._duck_lock:
            return self.duck.execute(sql, params or []).fetchall()

    def query_bars_df(self, sql: str, params: list[Any] | None = None):
        with self._duck_lock:
            return self.duck.execute(sql, params or []).fetchdf()

    def execute_duck(self, sql: str, params: list[Any] | None = None) -> None:
        with self._duck_lock:
            self.duck.execute(sql, params or [])

    def executemany_duck(self, sql: str, rows: list[list[Any]]) -> None:
        with self._duck_lock:
            self.duck.executemany(sql, rows)

    # -- SQLite metadata -------------------------------------------------
    def meta_execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self._meta_lock:
            cur = self.meta.execute(sql, params)
            self.meta.commit()
            return cur

    def meta_query(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._meta_lock:
            return self.meta.execute(sql, params).fetchall()

    def log_event(self, event_type: str, payload: dict[str, Any]) -> None:
        self.meta_execute(
            "INSERT INTO events (event_type, payload_json, created_at) VALUES (?, ?, ?)",
            (event_type, json.dumps(payload, ensure_ascii=False, default=str), _utcnow()),
        )

    def record_quality_issue(
        self,
        batch_id: str,
        target: str,
        time_range: str,
        check_code: str,
        severity: str,
        handling: str,
    ) -> None:
        import uuid

        self.meta_execute(
            """INSERT INTO quality_issues
               (issue_id, batch_id, target, time_range, check_code, severity, handling, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()),
                batch_id,
                target,
                time_range,
                check_code,
                severity,
                handling,
                _utcnow(),
            ),
        )

    # -- paths ------------------------------------------------------------
    def parquet_path(self, dataset_id: str) -> Path:
        return self.settings.parquet_dir / f"{dataset_id}.parquet"

    def close(self) -> None:
        with self._duck_lock:
            self.duck.close()
        with self._meta_lock:
            self.meta.close()
