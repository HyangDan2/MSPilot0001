"""Data Engine: dedup, fail-closed validation, point-in-time, snapshots."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.engines.data_engine import ValidationError
from app.models import Bar


def test_ingest_and_dedup(tmp_services, mock_provider):
    inst = mock_provider.list_instruments()[0]
    day = date(2026, 9, 1)
    first = tmp_services.data_engine.ingest_day(mock_provider, inst, "1m", day, "ds-test")
    assert first["rows_received"] == 390
    assert first["rows_inserted"] == 390
    second = tmp_services.data_engine.ingest_day(mock_provider, inst, "1m", day, "ds-test")
    assert second["rows_inserted"] == 0  # identical content => no insert
    assert second["rows_duplicate"] == 390


def test_validation_failure_withholds_batch(tmp_services, mock_provider):
    inst = mock_provider.list_instruments()[0]
    bars = mock_provider.fetch_bars(inst, "1m", date(2026, 9, 1))
    bad = Bar(**{**bars[0].__dict__, "high": bars[0].low})  # high below low
    mock_provider.fetch_bars = lambda *a, **k: [bad]
    with pytest.raises(ValidationError):
        tmp_services.data_engine.ingest_day(mock_provider, inst, "1m", date(2026, 9, 1), "ds-bad")
    rows = tmp_services.store.query_bars("SELECT COUNT(*) FROM price_bars")
    assert rows[0][0] == 0  # nothing from the bad batch was stored


def test_point_in_time_excludes_unavailable(tmp_services):
    tmp_services.collect_day(date(2026, 9, 1), "mock")
    # Decision time before any bar is available: no rows.
    early = datetime(2026, 9, 1, 0, 0, tzinfo=UTC)
    df = tmp_services.data_engine.bars_as_of("005930", "1m", early)
    assert len(df) == 0
    # Decision time after the session: all 390 rows available.
    late = datetime(2026, 9, 1, 16, 0, tzinfo=UTC)
    df = tmp_services.data_engine.bars_as_of("005930", "1m", late)
    assert len(df) == 390


def test_snapshot_sha256_roundtrip(tmp_services):
    tmp_services.collect_day(date(2026, 9, 1), "mock")
    snap = tmp_services.data_engine.snapshot_dataset(
        "snap-test",
        "mock",
        "SELECT * FROM price_bars WHERE interval = '1d'",
        code_version="mspilot-0.1.0",
        seed=42,
    )
    assert snap["rows"] == 10
    assert tmp_services.data_engine.verify_dataset("snap-test") is True
    # Tamper: verification must fail.
    path = tmp_services.store.parquet_path("snap-test")
    path.write_bytes(path.read_bytes() + b"tamper")
    assert tmp_services.data_engine.verify_dataset("snap-test") is False
