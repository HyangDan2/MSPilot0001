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
from typing import Any, ClassVar

import duckdb

from .config import Settings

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
    PRIMARY KEY (instrument_id, interval, bar_start, provider, revision, dataset_id)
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
    policy VARCHAR DEFAULT 'swing',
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
-- Stage 02 data platform tables.
CREATE TABLE IF NOT EXISTS instrument_history (
    instrument_id VARCHAR, isin VARCHAR, event_type VARCHAR,
    effective_date DATE, market_from VARCHAR, market_to VARCHAR,
    provider VARCHAR, detail VARCHAR,
    PRIMARY KEY (instrument_id, event_type, effective_date, provider)
);
CREATE TABLE IF NOT EXISTS index_bars (
    index_code VARCHAR, open DECIMAL(18,2), high DECIMAL(18,2),
    low DECIMAL(18,2), close DECIMAL(18,2), volume BIGINT,
    amount DECIMAL(18,2), interval VARCHAR, bar_start TIMESTAMPTZ,
    event_ts TIMESTAMPTZ, received_ts TIMESTAMPTZ, available_ts TIMESTAMPTZ,
    provider VARCHAR, revision INTEGER, dataset_id VARCHAR,
    content_hash VARCHAR,
    PRIMARY KEY (index_code, interval, bar_start, provider, revision, dataset_id)
);
CREATE TABLE IF NOT EXISTS investor_flows (
    instrument_id VARCHAR, day DATE, investor_class VARCHAR,
    net_buy_amount DECIMAL(20,2), net_buy_volume BIGINT,
    provider VARCHAR, available_ts TIMESTAMPTZ, revision INTEGER,
    dataset_id VARCHAR,
    PRIMARY KEY (instrument_id, day, investor_class, provider, revision, dataset_id)
);
CREATE TABLE IF NOT EXISTS financial_statements (
    instrument_id VARCHAR, corp_code VARCHAR, fiscal_year INTEGER,
    report_code VARCHAR, statement VARCHAR, account_id VARCHAR,
    account_name VARCHAR, amount DECIMAL(24,2), currency VARCHAR,
    period_end DATE, available_ts TIMESTAMPTZ, provider VARCHAR,
    fs_div VARCHAR, revision INTEGER, dataset_id VARCHAR,
    PRIMARY KEY (instrument_id, fiscal_year, report_code, statement,
                 account_id, fs_div, provider, revision, dataset_id)
);
CREATE TABLE IF NOT EXISTS disclosures (
    instrument_id VARCHAR, corp_code VARCHAR, receipt_no VARCHAR,
    report_name VARCHAR, receipt_date DATE, filer VARCHAR,
    provider VARCHAR, available_ts TIMESTAMPTZ, dataset_id VARCHAR,
    PRIMARY KEY (receipt_no, provider, dataset_id)
);
CREATE TABLE IF NOT EXISTS corporate_actions (
    instrument_id VARCHAR, action_type VARCHAR, effective_date DATE,
    provider VARCHAR, ratio DOUBLE, cash_amount DECIMAL(18,2),
    detail VARCHAR, available_ts TIMESTAMPTZ, dataset_id VARCHAR,
    PRIMARY KEY (instrument_id, action_type, effective_date, provider, dataset_id)
);
-- Stage 04 alpha predictions: score and calibrated probabilities are
-- separate columns; probabilities stay NULL without calibration.
CREATE TABLE IF NOT EXISTS alpha_predictions (
    model_id VARCHAR, model_version VARCHAR, algorithm VARCHAR,
    instrument_id VARCHAR, decision_at TIMESTAMPTZ, interval VARCHAR,
    strategy_id VARCHAR, strategy_version VARCHAR,
    dataset_id VARCHAR, provider VARCHAR, data_kind VARCHAR,
    revision INTEGER, experiment_id VARCHAR,
    score DOUBLE, profit_probability DOUBLE, target_hit_probability DOUBLE,
    expected_avg_profit DOUBLE, expected_avg_loss DOUBLE,
    gross_expected_return DOUBLE, trading_cost DOUBLE,
    net_expected_return DOUBLE, risk_std DOUBLE, risk_downside_q10 DOUBLE,
    bin_support INTEGER, abstain BOOLEAN, abstain_reason VARCHAR,
    rank INTEGER,
    PRIMARY KEY (model_id, instrument_id, decision_at, strategy_id)
);
-- Stage 05 portfolio backtest fills with full identity (Mock/Live isolation).
CREATE TABLE IF NOT EXISTS backtest_fills (
    run_id VARCHAR, seq INTEGER, instrument_id VARCHAR, side VARCHAR,
    ts TIMESTAMPTZ, price DECIMAL(18,2), reference_price DECIMAL(18,2),
    quantity INTEGER, requested_quantity INTEGER,
    commission DECIMAL(18,2), tax DECIMAL(18,2), slippage_cost DECIMAL(18,2),
    reason VARCHAR, dataset_id VARCHAR, provider VARCHAR, data_kind VARCHAR,
    revision INTEGER, experiment_id VARCHAR, strategy_version VARCHAR,
    PRIMARY KEY (run_id, seq)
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
    target TEXT, enabled INTEGER, last_run_at TEXT, next_run_at TEXT
);
CREATE TABLE IF NOT EXISTS processed_events (
    dedup_key TEXT PRIMARY KEY, event_type TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS collection_runs (
    run_id TEXT PRIMARY KEY, provider TEXT, mode TEXT, dataset_id TEXT,
    request_json TEXT, state TEXT, units_total INTEGER, units_done INTEGER,
    rows_inserted INTEGER, rows_duplicate INTEGER, error TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS collection_checkpoints (
    checkpoint_key TEXT PRIMARY KEY, run_id TEXT, provider TEXT,
    instrument_id TEXT, interval TEXT, day TEXT, state TEXT,
    rows_inserted INTEGER, updated_at TEXT
);
-- Stage 04 alpha model registry (SQLite metadata): every model version
-- records its training dataset identity and holdout metrics.
CREATE TABLE IF NOT EXISTS alpha_models (
    model_id TEXT PRIMARY KEY, algorithm TEXT, model_version TEXT,
    status TEXT, interval TEXT, strategy_id TEXT,
    dataset_id TEXT, provider TEXT, data_kind TEXT, revision_max INTEGER,
    experiment_id TEXT, label_spec_json TEXT, config_json TEXT,
    selected_features_json TEXT, metrics_json TEXT, artifact_json TEXT,
    created_at TEXT
);
-- Stage 05 paper trading (internal only; no real order API exists).
CREATE TABLE IF NOT EXISTS paper_accounts (
    account_id TEXT PRIMARY KEY, name TEXT, provider TEXT, data_kind TEXT,
    initial_cash REAL, cash REAL, status TEXT, auto_trade_enabled INTEGER,
    max_position_pct REAL, max_exposure_pct REAL, cost_json TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS paper_positions (
    account_id TEXT, instrument_id TEXT, quantity INTEGER,
    cost_basis REAL, entry_notional REAL, opened_at TEXT,
    PRIMARY KEY (account_id, instrument_id)
);
CREATE TABLE IF NOT EXISTS paper_orders (
    order_id TEXT PRIMARY KEY, account_id TEXT, instrument_id TEXT,
    side TEXT, quantity INTEGER, filled_quantity INTEGER, status TEXT,
    source TEXT, strategy_id TEXT, identity_json TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS paper_fills (
    fill_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT,
    account_id TEXT, instrument_id TEXT, side TEXT, ts TEXT,
    price REAL, reference_price REAL, quantity INTEGER,
    commission REAL, tax REAL, slippage_cost REAL, realized_pnl REAL
);
CREATE TABLE IF NOT EXISTS paper_valuations (
    account_id TEXT, ts TEXT, cash REAL, positions_value REAL, equity REAL
);
-- Stage 06 workbench settings. Credentials are Fernet ciphertext only
-- (app.security.Vault); plaintext never touches disk or the API.
CREATE TABLE IF NOT EXISTS provider_settings (
    provider TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1,
    paper_mode INTEGER, rate_limit_rps REAL, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS provider_credentials (
    provider TEXT, field TEXT, ciphertext TEXT, masked TEXT,
    updated_at TEXT, PRIMARY KEY (provider, field)
);
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY, value TEXT, updated_at TEXT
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
            self._migrate_price_bars_pk()
            # F08: policy column on pre-existing signals tables.
            self.duck.execute(
                "ALTER TABLE signals ADD COLUMN IF NOT EXISTS policy VARCHAR DEFAULT 'swing'"
            )
            # Stage 03: signal identity (Mock/Live isolation, §3.4).
            for col, typ in (
                ("provider", "VARCHAR"),
                ("data_kind", "VARCHAR"),
                ("revision", "INTEGER"),
                ("experiment_id", "VARCHAR"),
            ):
                self.duck.execute(f"ALTER TABLE signals ADD COLUMN IF NOT EXISTS {col} {typ}")
            # Stage 05: portfolio backtest trade/equity extensions.
            for col, typ in (
                ("tax", "DECIMAL(18,2)"),
                ("exit_reason", "VARCHAR"),
                ("dividend_income", "DECIMAL(18,2)"),
            ):
                self.duck.execute(
                    f"ALTER TABLE backtest_trades ADD COLUMN IF NOT EXISTS {col} {typ}"
                )
            for col, typ in (("cash", "DECIMAL(18,2)"), ("exposure", "DOUBLE")):
                self.duck.execute(
                    f"ALTER TABLE backtest_equity ADD COLUMN IF NOT EXISTS {col} {typ}"
                )
            # Stage 02: instrument master extensions.
            for col, typ in (
                ("listed_date", "DATE"),
                ("delisted_date", "DATE"),
                ("par_value", "DECIMAL(18,2)"),
                ("listed_shares", "BIGINT"),
                ("provider", "VARCHAR"),
                ("data_kind", "VARCHAR"),
            ):
                self.duck.execute(f"ALTER TABLE instruments ADD COLUMN IF NOT EXISTS {col} {typ}")
        with self._meta_lock:
            self.meta.executescript(SQLITE_SCHEMA)
            cols = {r[1] for r in self.meta.execute("PRAGMA table_info(schedules)")}
            for col in ("last_run_at", "next_run_at"):
                if col not in cols:
                    self.meta.execute(f"ALTER TABLE schedules ADD COLUMN {col} TEXT")
            # Stage 05: experiment run identity (Mock/Live isolation).
            ecols = {r[1] for r in self.meta.execute("PRAGMA table_info(experiment_runs)")}
            for col, typ in (
                ("provider", "TEXT"),
                ("data_kind", "TEXT"),
                ("revision", "INTEGER"),
                ("experiment_id", "TEXT"),
                ("policy", "TEXT"),
                ("kind", "TEXT"),
            ):
                if col not in ecols:
                    self.meta.execute(f"ALTER TABLE experiment_runs ADD COLUMN {col} {typ}")
            # Stage 02: dataset provenance (Mock/Live isolation).
            dcols = {r[1] for r in self.meta.execute("PRAGMA table_info(datasets)")}
            for col in ("provider", "data_kind"):
                if col not in dcols:
                    self.meta.execute(f"ALTER TABLE datasets ADD COLUMN {col} TEXT")
            self.meta.commit()

    def _migrate_price_bars_pk(self) -> None:
        """F06: dataset_id joins the price_bars PK so the same bar can exist
        under multiple datasets/providers/revisions without colliding.
        Recreates pre-Stage-01 tables in place, preserving rows."""
        rows = self.duck.execute(
            "SELECT constraint_column_names FROM duckdb_constraints() "
            "WHERE table_name = 'price_bars' AND constraint_type = 'PRIMARY KEY'"
        ).fetchall()
        pk_cols = list(rows[0][0]) if rows else []
        if "dataset_id" in pk_cols:
            return
        self.duck.execute("ALTER TABLE price_bars RENAME TO price_bars_legacy")
        self.duck.execute(
            DUCKDB_SCHEMA.split("CREATE TABLE IF NOT EXISTS features")[0]
            .split("CREATE TABLE IF NOT EXISTS price_bars")[1]
            .join(["CREATE TABLE price_bars", ""])
        )
        self.duck.execute("INSERT INTO price_bars SELECT * FROM price_bars_legacy")
        self.duck.execute("DROP TABLE price_bars_legacy")

    def upsert_instrument(self, inst, provider: str = "") -> None:
        """Instrument master rows arrive from providers (F04), not seeding."""
        with self._duck_lock:
            self.duck.execute(
                """INSERT OR REPLACE INTO instruments
                   (instrument_id, isin, ticker, name, exchange, market, sector,
                    listed_date, delisted_date, par_value, listed_shares,
                    provider, data_kind)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    inst.instrument_id,
                    inst.isin,
                    inst.ticker,
                    inst.name,
                    inst.exchange,
                    inst.market,
                    inst.sector,
                    getattr(inst, "listed_date", None),
                    getattr(inst, "delisted_date", None),
                    float(inst.par_value) if getattr(inst, "par_value", None) is not None else None,
                    getattr(inst, "listed_shares", None),
                    provider,
                    "mock" if provider == "mock" else ("live" if provider else ""),
                ],
            )

    def list_instruments(self) -> list[dict]:
        rows = self.query_bars(
            "SELECT instrument_id, isin, ticker, name, exchange, market, sector, "
            "listed_date, delisted_date, par_value, listed_shares, provider, data_kind "
            "FROM instruments ORDER BY instrument_id"
        )
        keys = (
            "instrument_id",
            "isin",
            "ticker",
            "name",
            "exchange",
            "market",
            "sector",
            "listed_date",
            "delisted_date",
            "par_value",
            "listed_shares",
            "provider",
            "data_kind",
        )
        out = []
        for r in rows:
            d = dict(zip(keys, r, strict=True))
            for k in ("listed_date", "delisted_date"):
                d[k] = str(d[k]) if d[k] else None
            d["par_value"] = float(d["par_value"]) if d["par_value"] is not None else None
            out.append(d)
        return out

    # -- Stage 02 generic record ingest ----------------------------------
    _RECORD_TABLES: ClassVar[dict[str, str]] = {
        "instrument_history": (
            "instrument_id, isin, event_type, effective_date, market_from, "
            "market_to, provider, detail"
        ),
        "index_bars": (
            "index_code, open, high, low, close, volume, amount, interval, "
            "bar_start, event_ts, received_ts, available_ts, provider, "
            "revision, dataset_id, content_hash"
        ),
        "investor_flows": (
            "instrument_id, day, investor_class, net_buy_amount, "
            "net_buy_volume, provider, available_ts, revision, dataset_id"
        ),
        "financial_statements": (
            "instrument_id, corp_code, fiscal_year, report_code, statement, "
            "account_id, account_name, amount, currency, period_end, "
            "available_ts, provider, fs_div, revision, dataset_id"
        ),
        "disclosures": (
            "instrument_id, corp_code, receipt_no, report_name, receipt_date, "
            "filer, provider, available_ts, dataset_id"
        ),
        "corporate_actions": (
            "instrument_id, action_type, effective_date, provider, ratio, "
            "cash_amount, detail, available_ts, dataset_id"
        ),
    }

    def insert_records(self, table: str, rows: list[dict[str, Any]]) -> int:
        """Insert-or-ignore record dicts into a Stage 02 table (dedup by PK)."""
        if table not in self._RECORD_TABLES:
            raise ValueError(f"unknown record table: {table}")
        if not rows:
            return 0
        import pandas as pd

        cols = [c.strip() for c in self._RECORD_TABLES[table].split(",")]
        with self._duck_lock:
            before = self.duck.execute(f"SELECT COUNT(*) FROM {table}").fetchall()[0][0]
            df = pd.DataFrame([{c: r.get(c) for c in cols} for r in rows])
            from decimal import Decimal

            for col in df.columns:
                if df[col].map(lambda v: isinstance(v, Decimal)).any():
                    df[col] = df[col].map(lambda v: float(v) if isinstance(v, Decimal) else v)
            self.duck.register("rec_df", df)
            try:
                self.duck.execute(
                    f"INSERT OR IGNORE INTO {table} ({', '.join(cols)}) "
                    f"SELECT {', '.join(cols)} FROM rec_df"
                )
            finally:
                self.duck.unregister("rec_df")
            after = self.duck.execute(f"SELECT COUNT(*) FROM {table}").fetchall()[0][0]
        return after - before

    def delete_bars_before(self, interval: str, cutoff_iso: str) -> int:
        """Retention: delete bars of one interval starting before cutoff."""
        with self._duck_lock:
            before = self.duck.execute("SELECT COUNT(*) FROM price_bars").fetchall()[0][0]
            self.duck.execute(
                "DELETE FROM price_bars WHERE interval = ? AND bar_start < ?::TIMESTAMPTZ",
                [interval, cutoff_iso],
            )
            after = self.duck.execute("SELECT COUNT(*) FROM price_bars").fetchall()[0][0]
        return before - after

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

    def insert_signals(self, rows: list[dict[str, Any]]) -> None:
        """Vectorized signal upsert (executemany is ~100x slower here)."""
        if not rows:
            return
        import pandas as pd

        df = pd.DataFrame(rows)
        with self._duck_lock:
            self.duck.register("signals_df", df)
            try:
                self.duck.execute(
                    """INSERT OR REPLACE INTO signals
                       SELECT dataset_id, engine, strategy_id, strategy_version,
                              instrument_id, decision_at, signal, score, rationale,
                              withheld_reason, policy, provider, data_kind,
                              revision, experiment_id
                       FROM signals_df"""
                )
            finally:
                self.duck.unregister("signals_df")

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
        if getattr(self, "_closed", False):
            return
        self._closed = True
        with self._duck_lock:
            self.duck.close()
        with self._meta_lock:
            self.meta.close()
