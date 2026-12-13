"""Stage 02 data platform: collection manager, revision, retention, quality."""

from __future__ import annotations

import threading
from datetime import date, timedelta
from decimal import Decimal

from app.providers import MockProvider
from app.providers.mock import MOCK_INSTRUMENTS

DAYS = [date(2026, 9, 1), date(2026, 9, 2), date(2026, 9, 3)]  # Tue-Thu


def test_backfill_checkpoint_resume(tmp_services):
    provider = MockProvider(tmp_services.settings)
    instruments = MOCK_INSTRUMENTS[:2]
    result = tmp_services.collection.backfill(
        provider, instruments, ("1d",), DAYS[0], DAYS[-1], "mock-bf"
    )
    assert result["state"] == "done"
    assert result["rows_inserted"] == 6
    assert result["data_kind"] == "mock"
    # Resume: every unit checkpointed -> skipped, nothing refetched/inserted.
    again = tmp_services.collection.backfill(
        provider, instruments, ("1d",), DAYS[0], DAYS[-1], "mock-bf"
    )
    assert again["units_skipped_checkpoint"] == 6
    assert again["rows_inserted"] == 0
    runs = tmp_services.collection.list_runs()
    assert len(runs) == 2 and all(r["state"] == "done" for r in runs)


def test_backfill_cancel_and_resume(tmp_services):
    provider = MockProvider(tmp_services.settings)
    cancel = threading.Event()
    cancel.set()
    result = tmp_services.collection.backfill(
        provider,
        MOCK_INSTRUMENTS[:2],
        ("1d",),
        DAYS[0],
        DAYS[-1],
        "mock-cancel",
        cancel_flag=cancel,
    )
    assert result["state"] == "cancelled"
    assert result["rows_inserted"] == 0
    resumed = tmp_services.collection.backfill(
        provider, MOCK_INSTRUMENTS[:2], ("1d",), DAYS[0], DAYS[-1], "mock-cancel"
    )
    assert resumed["state"] == "done" and resumed["rows_inserted"] == 6


def test_incremental_from_last_stored(tmp_services):
    provider = MockProvider(tmp_services.settings)
    instruments = MOCK_INSTRUMENTS[:1]
    tmp_services.collection.backfill(provider, instruments, ("1d",), DAYS[0], DAYS[1], "mock-inc")
    result = tmp_services.collection.incremental(
        provider, instruments, ("1d",), "mock-inc", until=DAYS[2]
    )
    assert result["from"] == "2026-09-03"
    assert result["rows_inserted"] == 1
    up_to_date = tmp_services.collection.incremental(
        provider, instruments, ("1d",), "mock-inc", until=DAYS[2]
    )
    assert up_to_date["state"] == "up_to_date"


def test_revision_republication_never_overwrites(tmp_services):
    provider = MockProvider(tmp_services.settings)
    inst = MOCK_INSTRUMENTS[0]
    bars = provider.fetch_bars(inst, "1d", DAYS[0])
    tmp_services.data_engine.ingest_bars("mock", bars, "mock-rev", instrument=inst)
    corrected = [
        type(bars[0])(
            **{
                **bars[0].__dict__,
                "close": bars[0].close + Decimal(100),
                "available_ts": bars[0].available_ts + timedelta(days=1),
            }
        )
    ]
    result = tmp_services.data_engine.ingest_bars("mock", corrected, "mock-rev", instrument=inst)
    assert result["rows_inserted"] == 1  # new revision row, history kept
    rows = tmp_services.store.query_bars(
        "SELECT revision, close FROM price_bars WHERE dataset_id='mock-rev' ORDER BY revision"
    )
    assert [r[0] for r in rows] == [1, 2]
    # PIT: before revision availability the original close wins.
    from datetime import UTC, datetime

    df = tmp_services.data_engine.bars_as_of(
        inst.instrument_id,
        "1d",
        datetime(2026, 9, 2, tzinfo=UTC),
        provider="mock",
        dataset_id="mock-rev",
    )
    assert float(df.iloc[0]["close"]) == float(bars[0].close)


def test_master_diff_history_events(tmp_services):
    provider = MockProvider(tmp_services.settings)
    first = tmp_services.collection.collect_master(provider, "mock-master")
    assert first["instruments"] == 10
    assert first["history_events"] == 0  # initial load is not 10 listings

    class ShrunkProvider(MockProvider):
        def list_instruments(self):
            return MOCK_INSTRUMENTS[:9]  # one delisted since last master

    second = tmp_services.collection.collect_master(
        ShrunkProvider(tmp_services.settings), "mock-master"
    )
    assert second["history_events"] == 1
    rows = tmp_services.store.query_bars("SELECT instrument_id, event_type FROM instrument_history")
    assert rows == [(MOCK_INSTRUMENTS[9].instrument_id, "delisted")]


def test_collect_aux_mock(tmp_services):
    provider = MockProvider(tmp_services.settings)
    result = tmp_services.collection.collect_aux(
        provider, MOCK_INSTRUMENTS[:2], "mock-aux", date(2026, 1, 1), date(2026, 12, 31)
    )
    aux = result["aux"]
    assert aux["index_bars"]["inserted"] > 0
    assert aux["investor_flows"]["inserted"] > 0
    assert aux["financial_statements"]["inserted"] > 0
    assert aux["disclosures"]["inserted"] > 0
    assert aux["corporate_actions"]["inserted"] >= 2  # annual dividends
    # Dedup: second run inserts nothing new.
    again = tmp_services.collection.collect_aux(
        provider, MOCK_INSTRUMENTS[:2], "mock-aux", date(2026, 1, 1), date(2026, 12, 31)
    )
    assert all(v.get("inserted", 0) == 0 for v in again["aux"].values())


def test_retention_policy(tmp_services):
    provider = MockProvider(tmp_services.settings)
    inst = MOCK_INSTRUMENTS[0]
    old = date(2020, 1, 2)
    tmp_services.data_engine.ingest_day(provider, inst, "1m", old, "mock-old")
    tmp_services.data_engine.ingest_day(provider, inst, "1d", old, "mock-old")
    dry = tmp_services.collection.apply_retention(tmp_services.settings, dry_run=True)
    assert dry["retention"]["1m"]["would_delete"] == 390
    assert dry["retention"]["1d"]["note"] == "keep forever"
    applied = tmp_services.collection.apply_retention(tmp_services.settings)
    assert applied["retention"]["1m"]["deleted"] == 390
    remaining = tmp_services.store.query_bars(
        "SELECT interval, COUNT(*) FROM price_bars GROUP BY interval"
    )
    assert dict(remaining) == {"1d": 1}


def test_quality_issues_recorded(tmp_services):
    provider = MockProvider(tmp_services.settings)
    inst = MOCK_INSTRUMENTS[0]
    bars = provider.fetch_bars(inst, "1m", DAYS[0])
    # Missing + duplicate bars are warnings, recorded not hidden.
    subset = bars[:100] + [bars[0]]
    tmp_services.data_engine.ingest_bars(
        "mock", subset, "mock-q", instrument=inst, expected_count=390
    )
    report = tmp_services.collection.quality_report()
    codes = {r["check_code"] for r in report["issues_by_code"]}
    assert "missing_bars" in codes and "duplicate_bars" in codes
    assert report["ingest_by_provider"][0]["provider"] == "mock"


def test_snapshot_provenance_and_verify(tmp_services):
    provider = MockProvider(tmp_services.settings)
    tmp_services.collection.backfill(
        provider, MOCK_INSTRUMENTS[:1], ("1d",), DAYS[0], DAYS[-1], "mock-snap-src"
    )
    result = tmp_services.job_snapshot(None, None, "mock-snapshot-1", "mock")
    assert result["rows"] == 3
    assert result["data_kind"] == "mock" and result["provider"] == "mock"
    assert tmp_services.data_engine.verify_dataset("mock-snapshot-1")
    df = tmp_services.data_engine.dataset_bars(
        "mock-snapshot-1",
        MOCK_INSTRUMENTS[0].instrument_id,
        "1d",
        "2026-09-01",
        "2026-09-03",
    )
    assert len(df) == 3
