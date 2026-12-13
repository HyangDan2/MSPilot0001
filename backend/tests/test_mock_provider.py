"""Mock provider: determinism, session shape, aggregation rules."""

from __future__ import annotations

from datetime import date

from app.providers.mock import MOCK_INSTRUMENTS as MOCK_UNIVERSE


def test_minute_bars_shape_and_determinism(mock_provider):
    inst = MOCK_UNIVERSE[0]
    day = date(2026, 9, 1)
    bars1 = mock_provider.fetch_bars(inst, "1m", day)
    bars2 = mock_provider.fetch_bars(inst, "1m", day)
    assert len(bars1) == 390  # 09:00–15:30 KST, one-minute bars
    assert [b.content_hash() for b in bars1] == [b.content_hash() for b in bars2]
    for b in bars1:
        assert b.high >= max(b.open, b.close)
        assert b.low <= min(b.open, b.close)
        assert b.volume > 0
        assert b.available_ts is not None and b.available_ts > b.bar_start
        assert b.provider == "mock"


def test_five_minute_bars_aggregate_completed_ones_only(mock_provider):
    inst = MOCK_UNIVERSE[0]
    day = date(2026, 9, 1)
    minutes = mock_provider.fetch_bars(inst, "1m", day)
    fives = mock_provider.fetch_bars(inst, "5m", day)
    assert len(fives) == 78  # 390 / 5
    first = fives[0]
    assert first.open == minutes[0].open
    assert first.close == minutes[4].close
    assert first.high == max(b.high for b in minutes[:5])
    assert first.volume == sum(b.volume for b in minutes[:5])


def test_daily_bar_aggregates_day(mock_provider):
    inst = MOCK_UNIVERSE[0]
    day = date(2026, 9, 1)
    minutes = mock_provider.fetch_bars(inst, "1m", day)
    daily = mock_provider.fetch_bars(inst, "1d", day)
    assert len(daily) == 1
    assert daily[0].open == minutes[0].open
    assert daily[0].close == minutes[-1].close
    assert daily[0].volume == sum(b.volume for b in minutes)


def test_universe_has_ten_instruments(mock_provider):
    assert len(mock_provider.list_instruments()) == 10
