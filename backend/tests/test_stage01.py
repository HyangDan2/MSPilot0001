"""WO-MSP-0002 Stage 01 — B0.1 correction F01-F08 + additional checks."""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from app.config import Settings
from app.providers import build_provider
from app.services import AppServices


def _weekdays(start: date, count: int) -> list[date]:
    days, d = [], start
    while len(days) < count:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


class _NoCancel:
    def is_set(self):
        return False


# F02 -----------------------------------------------------------------------
def test_f02_buy_fee_reflects_quantity_and_cash_flow(tmp_services):
    # Synthetic rising series forcing a BUY then holding to forced exit.
    n = 90
    starts = pd.date_range("2026-09-01", periods=n, freq="B", tz="UTC")
    close = [100_000 * (1.01**i) for i in range(n)]
    bars = pd.DataFrame(
        {
            "bar_start": starts,
            "open": close,
            "high": [c * 1.001 for c in close],
            "low": [c * 0.999 for c in close],
            "close": close,
            "volume": [10_000 + i * 500 for i in range(n)],
        }
    )
    capital, fee_rate = 10_000_000.0, 0.00015
    r = tmp_services.backtest_engine.run(
        "momentum",
        "005930",
        bars,
        "ds-f02",
        fee_rate=fee_rate,
        slippage_bp=0.0,
        initial_capital=capital,
    )
    assert r["trade_count"] >= 1
    t = r["trades"][0]
    # Buy fee is on the full notional, not per-share.
    assert t["buy_fee"] == pytest.approx(t["quantity"] * t["entry_price"] * fee_rate, abs=0.02)
    assert t["fee"] == pytest.approx(t["buy_fee"] + t["sell_fee"], abs=0.02)
    # Affordable quantity incl. fees: total cost never exceeds capital.
    cost = t["quantity"] * t["entry_price"] + t["buy_fee"]
    assert cost <= capital
    assert (t["quantity"] + 1) * t["entry_price"] * (1 + fee_rate) > capital
    # Cash-flow identity: final equity = capital + sum(pnl); costs = sum(fees).
    assert r["final_equity"] == pytest.approx(
        capital + sum(x["pnl"] for x in r["trades"]), abs=0.05
    )
    assert r["trading_costs"] == pytest.approx(sum(x["fee"] for x in r["trades"]), abs=0.05)


def test_experiment_id_separates_capital_params_and_data(tmp_services):
    n = 90
    starts = pd.date_range("2026-09-01", periods=n, freq="B", tz="UTC")
    base = pd.DataFrame(
        {
            "bar_start": starts,
            "open": [100.0] * n,
            "high": [101.0] * n,
            "low": [99.0] * n,
            "close": [100.0 + i * 0.1 for i in range(n)],
            "volume": [1000] * n,
        }
    )
    eng = tmp_services.backtest_engine
    r0 = eng.run("momentum", "005930", base, "ds-exp")
    r_cap = eng.run("momentum", "005930", base, "ds-exp", initial_capital=5_000_000.0)
    r_par = eng.run("momentum", "005930", base, "ds-exp", params={"volume_threshold": 0.5})
    changed = base.copy()
    changed.loc[80, "close"] = 999.0
    r_data = eng.run("momentum", "005930", changed, "ds-exp")
    ids = {r0["run_id"], r_cap["run_id"], r_par["run_id"], r_data["run_id"]}
    assert len(ids) == 4


# F01/F06 -------------------------------------------------------------------
def test_f01_backtest_uses_only_specified_fixed_dataset(tmp_services):
    days = _weekdays(date(2026, 9, 1), 65)
    for day in days:
        tmp_services.collect_day(day, "mock", intervals=("1d",))
    dataset_id = f"mock-{days[0].isoformat()}..{days[-1].isoformat()}"
    # No snapshot and no rows carry this dataset_id: must error, not scan all.
    with pytest.raises(ValueError, match="fixed dataset"):
        tmp_services.job_backtest(
            "j1",
            _NoCancel(),
            "momentum",
            "005930",
            days[0].isoformat(),
            days[-1].isoformat(),
            0.00015,
            5.0,
            42,
            dataset_id,
        )
    # Snapshot the fixed dataset; contaminate the live table afterwards with
    # a revised bar — the backtest must still read the snapshot.
    tmp_services.data_engine.snapshot_dataset(
        dataset_id,
        "mock",
        "SELECT * FROM price_bars WHERE interval='1d' AND provider='mock'",
        code_version="test",
        seed=42,
    )
    bars_before = tmp_services.data_engine.dataset_bars(
        dataset_id, "005930", "1d", days[0].isoformat(), days[-1].isoformat()
    )
    tmp_services.store.execute_duck(
        "UPDATE price_bars SET close = close * 3 WHERE instrument_id='005930' AND interval='1d'"
    )
    bars_after = tmp_services.data_engine.dataset_bars(
        dataset_id, "005930", "1d", days[0].isoformat(), days[-1].isoformat()
    )
    pd.testing.assert_frame_equal(
        bars_before[["bar_start", "close"]].reset_index(drop=True),
        bars_after[["bar_start", "close"]].reset_index(drop=True),
    )
    result = tmp_services.job_backtest(
        "j2",
        _NoCancel(),
        "momentum",
        "005930",
        days[0].isoformat(),
        days[-1].isoformat(),
        0.00015,
        5.0,
        42,
        dataset_id,
    )
    assert result["dataset_id"] == dataset_id
    assert result["config"]["bars"] == len(bars_before)


def test_f06_provider_dataset_revision_isolation_and_pit(tmp_services):
    provider = build_provider("mock", tmp_services.settings)
    inst = provider.list_instruments()[0]
    day = date(2026, 9, 1)
    tmp_services.data_engine.ingest_day(provider, inst, "1d", day, "ds-a")
    # Same bar under another dataset must insert (PK includes dataset_id).
    again = tmp_services.data_engine.ingest_day(provider, inst, "1d", day, "ds-b")
    assert again["rows_inserted"] == 1
    # Revised bar (revision 2, available later) in ds-a.
    bar = provider.fetch_bars(inst, "1d", day)[0]
    from decimal import Decimal

    revised = type(bar)(
        **{
            **bar.__dict__,
            "close": bar.close * Decimal("1.10"),
            "high": max(bar.high, bar.close * Decimal("1.10")),
            "revision": 2,
            "available_ts": bar.available_ts + timedelta(days=2),
        }
    )
    provider.fetch_bars = lambda *a, **k: [revised]
    tmp_services.data_engine.ingest_day(provider, inst, "1d", day, "ds-a")
    # PIT before revision availability: original revision wins.
    early = bar.available_ts + timedelta(hours=1)
    df_early = tmp_services.data_engine.bars_as_of(
        inst.instrument_id, "1d", early, provider="mock", dataset_id="ds-a"
    )
    assert len(df_early) == 1 and int(df_early.iloc[0]["revision"]) == 1
    # PIT after: revision 2 wins, still exactly one row per bar.
    late = revised.available_ts + timedelta(hours=1)
    df_late = tmp_services.data_engine.bars_as_of(
        inst.instrument_id, "1d", late, provider="mock", dataset_id="ds-a"
    )
    assert len(df_late) == 1 and int(df_late.iloc[0]["revision"]) == 2
    # Dataset isolation: ds-b unaffected by ds-a revision.
    df_b = tmp_services.data_engine.bars_as_of(
        inst.instrument_id, "1d", late, provider="mock", dataset_id="ds-b"
    )
    assert len(df_b) == 1 and int(df_b.iloc[0]["revision"]) == 1
    # Provider isolation: no kis rows leak into a mock query and vice versa.
    df_kis = tmp_services.data_engine.bars_as_of(inst.instrument_id, "1d", late, provider="kis")
    assert len(df_kis) == 0


# F03/F08 -------------------------------------------------------------------
def test_f03_bar_closed_drives_feature_strategy_ranking(tmp_services):
    days = _weekdays(date(2026, 9, 1), 65)
    for day in days:
        tmp_services.collect_day(day, "mock", intervals=("1d",))
    signals = tmp_services.store.query_bars("SELECT COUNT(*) FROM signals")[0][0]
    features = tmp_services.store.query_bars("SELECT COUNT(*) FROM features")[0][0]
    assert signals > 0 and features > 0
    events = {
        r["event_type"]
        for r in tmp_services.store.meta_query("SELECT DISTINCT event_type FROM events")
    }
    assert {
        "market.bar.closed",
        "feature.updated",
        "strategy.evaluated",
        "ranking.updated",
    } <= events
    # Duplicate re-collection: dedup keys suppress duplicate pipeline work.
    before = tmp_services.store.meta_query(
        "SELECT COUNT(*) c FROM events WHERE event_type='strategy.evaluated'"
    )[0]["c"]
    tmp_services.collect_day(days[-1], "mock", intervals=("1d",))
    after = tmp_services.store.meta_query(
        "SELECT COUNT(*) c FROM events WHERE event_type='strategy.evaluated'"
    )[0]["c"]
    assert after == before


def test_f08_intraday_swing_policies_are_independent(tmp_services):
    from app.engines.strategies import POLICIES

    intra, swing = POLICIES["intraday"], POLICIES["swing"]
    assert intra.interval != swing.interval
    assert (intra.ma_short, intra.ma_long) != (swing.ma_short, swing.ma_long)
    assert intra.force_exit_session_end and not swing.force_exit_session_end
    # Intraday backtest on 5m bars of a fixed dataset; no overnight holding.
    days = _weekdays(date(2026, 9, 1), 3)
    for day in days:
        tmp_services.collect_day(day, "mock", intervals=("5m",))
    tmp_services.data_engine.snapshot_dataset(
        "ds-intra",
        "mock",
        "SELECT * FROM price_bars WHERE interval='5m' AND provider='mock'",
        code_version="test",
        seed=42,
    )
    result = tmp_services.job_backtest(
        "j-intra",
        _NoCancel(),
        "momentum",
        "005930",
        days[0].isoformat(),
        days[-1].isoformat(),
        0.00015,
        5.0,
        42,
        "ds-intra",
        policy_name="intraday",
    )
    assert result["policy"] == "intraday" and result["interval"] == "5m"
    for trade in result["trades"]:
        assert trade["entry_ts"][:10] == trade["exit_ts"][:10]  # same session


# F04/F05 -------------------------------------------------------------------
def test_f04_no_hardcoded_universe_in_core(tmp_services):
    import app.services as services_mod
    import app.store as store_mod
    from app import models

    assert not hasattr(models, "MOCK_UNIVERSE")
    assert not hasattr(services_mod, "MOCK_UNIVERSE")
    assert not hasattr(store_mod, "MOCK_UNIVERSE")
    # Live providers never substitute the mock universe.
    for name in ("kis", "kiwoom", "krx", "dart"):
        assert build_provider(name, tmp_services.settings).list_instruments() == []
    # Instruments table is populated from provider ingestion, not seeding.
    assert tmp_services.store.list_instruments() == []
    tmp_services.collect_day(date(2026, 9, 1), "mock")
    assert len(tmp_services.store.list_instruments()) == 10


def test_f05_scheduler_persisted_and_restored(tmp_path):
    data_dir = tmp_path / "data"
    svc = AppServices(Settings(data_dir=data_dir))
    rows = svc.store.meta_query("SELECT * FROM schedules")
    assert len(rows) == 1 and rows[0]["schedule_id"] == "mock_daily_collection"
    # Operator adds a custom schedule and disables the default.
    svc.store.meta_execute(
        "INSERT INTO schedules (schedule_id, job_type, cron_expr, target, enabled) "
        "VALUES ('custom_collect', 'collection', '30 15 * * mon-fri', 'mock', 1)"
    )
    svc.store.meta_execute(
        "UPDATE schedules SET enabled = 0 WHERE schedule_id = 'mock_daily_collection'"
    )
    svc.store.close()
    # Restart: stored state is honoured.
    svc2 = AppServices(Settings(data_dir=data_dir))
    job_ids = {j.id for j in svc2.scheduler.get_jobs()}
    assert job_ids == {"custom_collect"}
    svc2.store.close()


# Additional: SSE overflow, cancel integrity ---------------------------------
def test_sse_queue_overflow_drops_oldest():
    from app.runtime.dispatcher import AsyncEventBridge, Dispatcher

    class _Store:
        def log_event(self, *a):
            pass

        def meta_execute(self, *a):
            class C:
                rowcount = 1

            return C()

    async def scenario():
        loop = asyncio.get_running_loop()
        bridge = AsyncEventBridge(Dispatcher(_Store()), loop)
        q = bridge.subscribe_queue()
        for i in range(250):
            bridge._offer(q, ("job.progress", {"i": i}))
        assert q.qsize() == 200
        assert bridge.dropped[id(q)] == 50
        first = q.get_nowait()
        assert first[1]["i"] == 50  # oldest dropped, newest retained
        bridge.unsubscribe_queue(q)
        assert q not in bridge.queues
        bridge.close()

    asyncio.run(scenario())


def test_cancelled_queued_job_never_runs(tmp_services):
    ran = threading.Event()
    gate = threading.Event()

    def blocker(job_id, cancel_flag):
        gate.wait(5)
        return {"ok": True}

    def should_not_run(job_id, cancel_flag):
        ran.set()
        return {"ok": True}

    first = tmp_services.jobs.submit("test", "blocker", "w", blocker)
    second = tmp_services.jobs.submit("test", "victim", "w", should_not_run)
    assert tmp_services.jobs.cancel(second["job_id"]) is True
    gate.set()
    deadline = time.time() + 10
    while time.time() < deadline:
        job = tmp_services.jobs.get(second["job_id"])
        if job["state"] in ("done", "failed", "cancelled"):
            break
        time.sleep(0.05)
    assert job["state"] == "cancelled"
    assert not ran.is_set()
    assert tmp_services.jobs.get(first["job_id"])["state"] == "done"


def test_backtest_cancel_persists_nothing(tmp_services):
    n = 90
    starts = pd.date_range("2026-09-01", periods=n, freq="B", tz="UTC")
    bars = pd.DataFrame(
        {
            "bar_start": starts,
            "open": [100.0] * n,
            "high": [101.0] * n,
            "low": [99.0] * n,
            "close": [100.0 + i * 0.1 for i in range(n)],
            "volume": [1000] * n,
        }
    )

    class _Cancelled:
        def is_set(self):
            return True

    r = tmp_services.backtest_engine.run(
        "momentum", "005930", bars, "ds-cancel", cancel_flag=_Cancelled()
    )
    assert r["cancelled"] is True
    rows = tmp_services.store.meta_query(
        "SELECT COUNT(*) c FROM experiment_runs WHERE run_id = ?", (r["run_id"],)
    )
    assert rows[0]["c"] == 0
    assert datetime.now(UTC)  # sanity: timezone-aware clock available
