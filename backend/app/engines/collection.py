"""Collection Manager (Stage 02 B0.2) — backfill / incremental /
scheduled / event-driven collection with checkpoint-resume.

Units of work are (provider, instrument, interval, day). Each completed
unit is checkpointed in SQLite, so an interrupted backfill resumes
where it stopped instead of refetching (restart recovery). Dedup and
revision handling live in the Data Engine; this layer owns planning,
progress, cancellation, and run records.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta

from ..models import Instrument
from ..providers.base import ProviderAdapter
from ..providers.contract import Capability, UnsupportedCapability
from ..store import Store
from .data_engine import DataEngine


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _weekdays(start: date, end: date):
    day = start
    while day <= end:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


class CollectionManager:
    def __init__(self, store: Store, data_engine: DataEngine, dispatcher=None) -> None:
        self.store = store
        self.data = data_engine
        self.dispatcher = dispatcher

    # -- run/checkpoint bookkeeping ---------------------------------------
    def _start_run(self, provider: str, mode: str, dataset_id: str, request: dict, total: int):
        run_id = str(uuid.uuid4())
        self.store.meta_execute(
            """INSERT INTO collection_runs
               (run_id, provider, mode, dataset_id, request_json, state,
                units_total, units_done, rows_inserted, rows_duplicate,
                error, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'running', ?, 0, 0, 0, NULL, ?, ?)""",
            (
                run_id,
                provider,
                mode,
                dataset_id,
                json.dumps(request, ensure_ascii=False, default=str),
                total,
                _now(),
                _now(),
            ),
        )
        return run_id

    def _finish_run(
        self, run_id: str, state: str, done: int, ins: int, dup: int, error: str | None = None
    ) -> None:
        self.store.meta_execute(
            """UPDATE collection_runs SET state = ?, units_done = ?,
               rows_inserted = ?, rows_duplicate = ?, error = ?, updated_at = ?
               WHERE run_id = ?""",
            (state, done, ins, dup, error, _now(), run_id),
        )

    @staticmethod
    def _checkpoint_key(
        provider: str, dataset_id: str, instrument_id: str, interval: str, day: date
    ) -> str:
        return f"{provider}|{dataset_id}|{instrument_id}|{interval}|{day.isoformat()}"

    def _checkpoint_done(self, key: str) -> bool:
        rows = self.store.meta_query(
            "SELECT state FROM collection_checkpoints WHERE checkpoint_key = ?", (key,)
        )
        return bool(rows) and rows[0]["state"] == "done"

    def _checkpoint(
        self,
        key: str,
        run_id: str,
        provider: str,
        instrument_id: str,
        interval: str,
        day: date,
        state: str,
        inserted: int,
    ) -> None:
        self.store.meta_execute(
            """INSERT OR REPLACE INTO collection_checkpoints
               (checkpoint_key, run_id, provider, instrument_id, interval, day,
                state, rows_inserted, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                key,
                run_id,
                provider,
                instrument_id,
                interval,
                day.isoformat(),
                state,
                inserted,
                _now(),
            ),
        )

    def list_runs(self, limit: int = 50) -> list[dict]:
        rows = self.store.meta_query(
            "SELECT * FROM collection_runs ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [dict(r) for r in rows]

    # -- backfill / incremental ---------------------------------------------
    def backfill(
        self,
        provider: ProviderAdapter,
        instruments: list[Instrument],
        intervals: tuple[str, ...],
        start: date,
        end: date,
        dataset_id: str,
        *,
        cancel_flag=None,
        progress_cb=None,
        resume: bool = True,
    ) -> dict:
        """Historical backfill with checkpoint/resume and cancellation."""
        days = list(_weekdays(start, end))
        units = [
            (inst, interval, day) for inst in instruments for interval in intervals for day in days
        ]
        run_id = self._start_run(
            provider.name,
            "backfill",
            dataset_id,
            {
                "instruments": [i.instrument_id for i in instruments],
                "intervals": list(intervals),
                "start": str(start),
                "end": str(end),
            },
            len(units),
        )
        done = inserted = duplicates = skipped = 0
        try:
            for inst, interval, day in units:
                if cancel_flag is not None and cancel_flag.is_set():
                    self._finish_run(run_id, "cancelled", done, inserted, duplicates)
                    return self._run_result(
                        run_id,
                        "cancelled",
                        done,
                        skipped,
                        inserted,
                        duplicates,
                        dataset_id,
                        provider,
                    )
                key = self._checkpoint_key(
                    provider.name, dataset_id, inst.instrument_id, interval, day
                )
                if resume and self._checkpoint_done(key):
                    skipped += 1
                    done += 1
                    continue
                if not provider.market_session(day).is_trading_day:
                    self._checkpoint(
                        key, run_id, provider.name, inst.instrument_id, interval, day, "done", 0
                    )
                    done += 1
                    continue
                result = self.data.ingest_day(provider, inst, interval, day, dataset_id)
                self._checkpoint(
                    key,
                    run_id,
                    provider.name,
                    inst.instrument_id,
                    interval,
                    day,
                    "done",
                    result["rows_inserted"],
                )
                inserted += result["rows_inserted"]
                duplicates += result["rows_duplicate"]
                done += 1
                if progress_cb and units:
                    progress_cb(int(done / len(units) * 100))
        except Exception as exc:
            self._finish_run(run_id, "failed", done, inserted, duplicates, str(exc))
            raise
        self._finish_run(run_id, "done", done, inserted, duplicates)
        if self.dispatcher is not None:
            self.dispatcher.emit(
                "collection.completed",
                {
                    "run_id": run_id,
                    "provider": provider.name,
                    "dataset_id": dataset_id,
                    "mode": "backfill",
                    "rows_inserted": inserted,
                },
                dedup_key=f"collection.completed|{run_id}",
            )
        return self._run_result(
            run_id, "done", done, skipped, inserted, duplicates, dataset_id, provider
        )

    def incremental(
        self,
        provider: ProviderAdapter,
        instruments: list[Instrument],
        intervals: tuple[str, ...],
        dataset_id: str,
        *,
        until: date | None = None,
        lookback_days: int = 7,
        cancel_flag=None,
        progress_cb=None,
    ) -> dict:
        """Collect from the day after the latest stored bar (per scope)
        up to ``until``; falls back to a lookback window when empty."""
        until = until or datetime.now(UTC).date()
        starts = []
        for inst in instruments:
            for interval in intervals:
                rows = self.store.query_bars(
                    """SELECT MAX(bar_start) FROM price_bars
                       WHERE instrument_id = ? AND interval = ? AND provider = ?""",
                    [inst.instrument_id, interval, provider.name],
                )
                last = rows[0][0] if rows else None
                if last is not None:
                    starts.append(last.date() + timedelta(days=1))
        start = min(starts) if starts else until - timedelta(days=lookback_days)
        if start > until:
            return {
                "mode": "incremental",
                "provider": provider.name,
                "dataset_id": dataset_id,
                "state": "up_to_date",
                "rows_inserted": 0,
                "rows_duplicate": 0,
            }
        result = self.backfill(
            provider,
            instruments,
            intervals,
            start,
            until,
            dataset_id,
            cancel_flag=cancel_flag,
            progress_cb=progress_cb,
        )
        return {**result, "mode": "incremental", "from": str(start), "until": str(until)}

    @staticmethod
    def _run_result(
        run_id, state, done, skipped, inserted, duplicates, dataset_id, provider
    ) -> dict:
        return {
            "run_id": run_id,
            "state": state,
            "units_done": done,
            "units_skipped_checkpoint": skipped,
            "rows_inserted": inserted,
            "rows_duplicate": duplicates,
            "dataset_id": dataset_id,
            "provider": provider.name,
            "data_kind": provider.data_kind,
        }

    # -- instrument master + history diff ------------------------------------
    def collect_master(self, provider: ProviderAdapter, dataset_id: str) -> dict:
        """Upsert instrument master; diff vs stored to record listing /
        delisting / market-transfer history events."""
        instruments = provider.list_instruments()
        before = {
            r["instrument_id"]: r
            for r in self.store.list_instruments()
            if r.get("provider") == provider.name
        }
        events = []
        today = datetime.now(UTC).date()
        for inst in instruments:
            prior = before.get(inst.instrument_id)
            if prior is None and before:
                events.append((inst, "listed", "", inst.market))
            elif prior is not None and prior["market"] != inst.market:
                events.append((inst, "market_transfer", prior["market"], inst.market))
            self.store.upsert_instrument(inst, provider=provider.name)
        current_ids = {i.instrument_id for i in instruments}
        for instrument_id, prior in before.items():
            if instrument_id not in current_ids:
                events.append(
                    (
                        Instrument(
                            instrument_id,
                            prior["isin"],
                            prior["ticker"],
                            prior["name"],
                            market=prior["market"],
                        ),
                        "delisted",
                        prior["market"],
                        "",
                    )
                )
        rows = [
            {
                "instrument_id": inst.instrument_id,
                "isin": inst.isin,
                "event_type": event_type,
                "effective_date": inst.listed_date or inst.delisted_date or today,
                "market_from": m_from,
                "market_to": m_to,
                "provider": provider.name,
                "detail": f"master diff {dataset_id}",
            }
            for inst, event_type, m_from, m_to in events
        ]
        inserted = self.store.insert_records("instrument_history", rows)
        return {
            "provider": provider.name,
            "data_kind": provider.data_kind,
            "dataset_id": dataset_id,
            "instruments": len(instruments),
            "history_events": inserted,
        }

    # -- auxiliary data (index / flow / financials / disclosures / actions) ---
    def collect_aux(
        self,
        provider: ProviderAdapter,
        instruments: list[Instrument],
        dataset_id: str,
        start: date,
        end: date,
    ) -> dict:
        """Collect every auxiliary capability the provider supports;
        unsupported ones are reported as skipped, never faked."""
        summary: dict[str, dict] = {}

        def run(name: str, fn) -> None:
            try:
                summary[name] = {"inserted": fn()}
            except UnsupportedCapability:
                summary[name] = {"skipped": "unsupported"}

        def index_bars() -> int:
            total = 0
            for code in ("0001", "1001"):
                for day in _weekdays(start, end):
                    bars = provider.fetch_index_bars(code, "1d", day)
                    rows = [
                        {
                            "index_code": b.instrument_id,
                            "open": b.open,
                            "high": b.high,
                            "low": b.low,
                            "close": b.close,
                            "volume": b.volume,
                            "amount": b.amount,
                            "interval": b.interval,
                            "bar_start": b.bar_start,
                            "event_ts": b.event_ts,
                            "received_ts": b.received_ts,
                            "available_ts": b.available_ts,
                            "provider": b.provider,
                            "revision": b.revision,
                            "dataset_id": dataset_id,
                            "content_hash": b.content_hash(),
                        }
                        for b in bars
                    ]
                    total += self.store.insert_records("index_bars", rows)
            return total

        def flows() -> int:
            total = 0
            for inst in instruments:
                records = provider.fetch_investor_flow(inst, start, end)
                total += self.store.insert_records(
                    "investor_flows", [{**r.__dict__, "dataset_id": dataset_id} for r in records]
                )
            return total

        def financials() -> int:
            total = 0
            for inst in instruments:
                for year in range(start.year, end.year + 1):
                    for report in ("11011", "11012", "11013", "11014"):
                        records = provider.fetch_financials(inst, year, report)
                        total += self.store.insert_records(
                            "financial_statements",
                            [{**r.__dict__, "dataset_id": dataset_id} for r in records],
                        )
            return total

        def disclosures() -> int:
            total = 0
            for inst in instruments:
                records = provider.fetch_disclosures(inst, start, end)
                total += self.store.insert_records(
                    "disclosures", [{**r.__dict__, "dataset_id": dataset_id} for r in records]
                )
            return total

        def actions() -> int:
            total = 0
            for inst in instruments:
                records = provider.fetch_corporate_actions(inst, start, end)
                total += self.store.insert_records(
                    "corporate_actions", [{**r.__dict__, "dataset_id": dataset_id} for r in records]
                )
            return total

        if provider.supports(Capability.INDEX_BARS):
            run("index_bars", index_bars)
        else:
            summary["index_bars"] = {"skipped": "unsupported"}
        run("investor_flows", flows)
        run("financial_statements", financials)
        run("disclosures", disclosures)
        run("corporate_actions", actions)
        return {
            "provider": provider.name,
            "data_kind": provider.data_kind,
            "dataset_id": dataset_id,
            "aux": summary,
        }

    # -- retention + quality ---------------------------------------------------
    def apply_retention(self, settings, *, dry_run: bool = False) -> dict:
        """Delete bars older than the retention policy. Snapshots (Parquet)
        are immutable and never touched."""
        today = datetime.now(UTC).date()
        result: dict[str, dict] = {}
        policies = [
            ("1m", settings.retention_intraday_days),
            ("5m", settings.retention_intraday_days),
            ("1d", settings.retention_daily_days),
            ("1w", settings.retention_daily_days),
        ]
        for interval, keep_days in policies:
            if not keep_days:
                result[interval] = {"policy_days": 0, "deleted": 0, "note": "keep forever"}
                continue
            cutoff = today - timedelta(days=keep_days)
            if dry_run:
                rows = self.store.query_bars(
                    "SELECT COUNT(*) FROM price_bars WHERE interval = ? AND bar_start < ?::DATE",
                    [interval, cutoff.isoformat()],
                )
                result[interval] = {"policy_days": keep_days, "would_delete": rows[0][0]}
            else:
                deleted = self.store.delete_bars_before(
                    interval, f"{cutoff.isoformat()}T00:00:00+00:00"
                )
                result[interval] = {"policy_days": keep_days, "deleted": deleted}
        return {"dry_run": dry_run, "retention": result}

    def quality_report(self) -> dict:
        rows = self.store.meta_query(
            """SELECT check_code, severity, COUNT(*) AS n FROM quality_issues
               GROUP BY check_code, severity ORDER BY n DESC"""
        )
        batches = self.store.meta_query(
            """SELECT provider, COUNT(*) AS batches, SUM(rows_received) AS received,
                      SUM(rows_inserted) AS inserted, SUM(rows_duplicate) AS duplicate
               FROM ingest_batches GROUP BY provider"""
        )
        return {
            "issues_by_code": [dict(r) for r in rows],
            "ingest_by_provider": [dict(r) for r in batches],
        }
