"""Stage 03 integration: library strategies on the Stage 01 event path,
signal identity, capability gating in production wiring, research API."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd

from app.engines.strategies import evaluate_strategy, strategy_ids_for_policy
from app.engines.strategy_library import INTRADAY_IDS, SWING_IDS


def _weekdays(start: date, n: int) -> list[date]:
    days, d = [], start
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def test_pipeline_evaluates_library_with_identity(tmp_services):
    days = _weekdays(date(2026, 9, 1), 70)
    for day in days:
        tmp_services.collect_day(day, "mock", intervals=("1d",))
    rows = tmp_services.store.query_bars(
        """SELECT strategy_id, signal, provider, data_kind, revision,
                  experiment_id, policy, withheld_reason
           FROM signals WHERE dataset_id = ?""",
        [f"mock-{days[-1].isoformat()}"],
    )
    by_strategy = {}
    for r in rows:
        by_strategy.setdefault(r[0], []).append(r)
    # Legacy baselines + all 12 swing library strategies evaluated.
    for sid in strategy_ids_for_policy("swing"):
        assert sid in by_strategy, f"no signal persisted for {sid}"
    # Identity on every signal (Mock/Live isolation).
    for r in rows:
        assert r[2] == "mock" and r[3] == "mock"
        assert r[4] >= 1  # input revision recorded
        assert r[5]  # experiment id
        assert r[6] == "swing"
    # Sector rotation has no sector data anywhere -> withheld, named reason.
    sector = by_strategy["swing_sector_rotation"]
    assert all(r[1] == "WITHHELD" and "sector_bars" in (r[7] or "") for r in sector)
    # At least some library strategies produced real (non-withheld) signals.
    real = [r for sid in SWING_IDS for r in by_strategy[sid] if r[1] != "WITHHELD"]
    assert real


def test_intraday_pipeline_gates_order_book(tmp_services):
    days = _weekdays(date(2026, 9, 1), 3)
    for day in days:
        tmp_services.collect_day(day, "mock", intervals=("5m",))
    rows = tmp_services.store.query_bars(
        """SELECT signal, withheld_reason FROM signals
           WHERE strategy_id = 'intraday_order_flow_imbalance'"""
    )
    assert rows
    assert all(r[0] == "WITHHELD" and "order_book" in (r[1] or "") for r in rows)
    evaluated = {
        r[0]
        for r in tmp_services.store.query_bars(
            "SELECT DISTINCT strategy_id FROM signals WHERE policy = 'intraday'"
        )
    }
    for sid in INTRADAY_IDS:
        assert sid in evaluated


def test_evaluate_library_identity_and_experiment_separation():
    bars = pd.DataFrame(
        {
            "open": [100.0 + i for i in range(80)],
            "high": [101.0 + i for i in range(80)],
            "low": [99.0 + i for i in range(80)],
            "close": [100.5 + i for i in range(80)],
            "volume": [1000] * 80,
            "bar_start": pd.date_range("2026-09-01", periods=80, freq="D", tz="UTC"),
            "revision": [2] * 80,
        }
    )
    decision = datetime(2026, 12, 1, tzinfo=UTC)
    caps = frozenset({"historical_bars"})
    a = evaluate_strategy(
        "swing_ma_breakout",
        bars,
        decision,
        "ds1",
        "005930",
        provider="mock",
        capabilities=caps,
    )
    b = evaluate_strategy(
        "swing_ma_breakout",
        bars,
        decision,
        "ds2",
        "005930",
        provider="mock",
        capabilities=caps,
    )
    assert a.data_kind == "mock" and a.provider == "mock" and a.revision == 2
    assert a.experiment_id and a.experiment_id != b.experiment_id
    assert a.strategy_version == "1.0.0" and a.policy == "swing"


def test_strategies_catalog_api_shape(tmp_services):
    catalog = tmp_services.strategies()
    ids = [c["strategy_id"] for c in catalog]
    assert len(ids) == 26  # 2 legacy + 24 library
    assert len(set(ids)) == 26
    library = [c for c in catalog if c["strategy_id"] in SWING_IDS + INTRADAY_IDS]
    assert len(library) == 24
    for entry in library:
        assert entry["required_capabilities"] is not None
        assert entry["entry_rules"] and entry["withheld_conditions"]
        assert "UNVERIFIED" in entry["profitability_status"]


def test_backtest_library_strategy_runs(tmp_services):
    days = _weekdays(date(2026, 9, 1), 70)
    for day in days:
        tmp_services.collect_day(day, "mock", intervals=("1d",))
    dataset_id = f"mock-{days[0].isoformat()}..{days[-1].isoformat()}"
    tmp_services.data_engine.snapshot_dataset(
        dataset_id,
        "mock",
        "SELECT * FROM price_bars WHERE interval='1d' AND provider='mock'",
        code_version="test",
        seed=42,
    )
    result = tmp_services.job_backtest(
        "job-test",
        _NoCancel(),
        "swing_ma_breakout",
        "005930",
        days[0].isoformat(),
        days[-1].isoformat(),
        0.00015,
        5.0,
        42,
        dataset_id,
    )
    assert result["dataset_id"] == dataset_id
    assert result["strategy_id"] == "swing_ma_breakout"
    assert result["data_kind"] == "mock"


class _NoCancel:
    def is_set(self):
        return False
