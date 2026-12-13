"""Stage 05 paper trading: virtual account, fills, risk limits,
emergency stop, session recovery, opt-in signal wiring, no real orders."""

from __future__ import annotations

import pathlib
import re

import pytest

from app.config import Settings
from app.engines.execution import CostModel
from app.engines.paper import PaperTradingEngine
from app.store import Store


def _seed_bar(services, instrument_id="005930", close=10_000.0):
    services.store.execute_duck(
        """INSERT OR REPLACE INTO price_bars
           (instrument_id, isin, ticker, exchange, market, open, high, low, close,
            volume, amount, interval, bar_start, event_ts, received_ts,
            available_ts, provider, revision, dataset_id, price_basis,
            quality_flags, content_hash)
           VALUES (?, NULL, ?, 'KRX', 'KOSPI', ?, ?, ?, ?, 100000, NULL, '1d',
                   '2026-09-01 00:00:00+00', '2026-09-01 06:30:00+00',
                   '2026-09-01 06:30:00+00', '2026-09-01 06:30:00+00',
                   'mock', 1, 'ds-paper', 'raw', [], 'h1')""",
        [instrument_id, instrument_id, close, close * 1.01, close * 0.99, close],
    )


def test_account_order_fill_arithmetic(tmp_services):
    _seed_bar(tmp_services)
    paper = tmp_services.paper
    acct = paper.create_account("test", initial_cash=10_000_000, max_position_pct=1.0)
    assert acct["data_kind"] == "mock"
    order = paper.place_order(acct["account_id"], "005930", "BUY", 100)
    assert order["status"] == "pending"
    fills = paper.process_bar(
        acct["account_id"],
        "005930",
        ts="2026-09-02T00:00:00+00:00",
        open_price=10_000,
        high=10_200,
        low=9_900,
        close=10_100,
        volume=50_000,
    )
    assert len(fills) == 1
    # Fill 10005 (5bp slip), commission 100*10005*0.00015 = 150.075.
    assert fills[0]["price"] == pytest.approx(10_005)
    state = paper.get_account(acct["account_id"])
    assert state["cash"] == pytest.approx(10_000_000 - 100 * 10_005 - 150.075, abs=0.01)
    assert state["positions"][0]["quantity"] == 100
    # Sell all at 11,000 open: price 10994.5, tax+commission inside.
    paper.place_order(acct["account_id"], "005930", "SELL", 100)
    fills = paper.process_bar(
        acct["account_id"],
        "005930",
        ts="2026-09-03T00:00:00+00:00",
        open_price=11_000,
        high=11_200,
        low=10_900,
        close=11_100,
        volume=50_000,
    )
    assert fills[0]["price"] == pytest.approx(10_994.5)
    assert fills[0]["tax"] == pytest.approx(100 * 10_994.5 * 0.0018, abs=0.01)
    state = paper.get_account(acct["account_id"])
    assert state["positions"] == []
    expected_cash = (
        10_000_000
        - (100 * 10_005 + 150.075)
        + (100 * 10_994.5 - 100 * 10_994.5 * 0.00015 - 100 * 10_994.5 * 0.0018)
    )
    assert state["cash"] == pytest.approx(expected_cash, abs=0.01)
    sell_fill = paper.list_fills(acct["account_id"])[0]
    assert sell_fill["realized_pnl"] == pytest.approx(state["cash"] - 10_000_000, abs=0.01)


def test_partial_fill_and_halt(tmp_services):
    _seed_bar(tmp_services)
    paper = tmp_services.paper
    acct = paper.create_account(
        "partial",
        initial_cash=100_000_000,
        max_position_pct=1.0,
        cost=CostModel(participation_rate=0.01),
    )
    paper.place_order(acct["account_id"], "005930", "BUY", 1_000)
    fills = paper.process_bar(
        acct["account_id"],
        "005930",
        ts="2026-09-02T00:00:00+00:00",
        open_price=10_000,
        high=10_100,
        low=9_900,
        close=10_000,
        volume=30_000,
    )
    assert fills[0]["quantity"] == 300  # 1% of volume
    order = paper.list_orders(acct["account_id"])[0]
    assert order["status"] == "partial" and order["filled_quantity"] == 300
    # Halted bar: no fill, order stays partial.
    fills = paper.process_bar(
        acct["account_id"],
        "005930",
        ts="2026-09-03T00:00:00+00:00",
        open_price=10_000,
        high=10_000,
        low=10_000,
        close=10_000,
        volume=0,
    )
    assert fills == []
    assert paper.list_orders(acct["account_id"])[0]["filled_quantity"] == 300


def test_risk_limits_reject(tmp_services):
    _seed_bar(tmp_services)
    paper = tmp_services.paper
    acct = paper.create_account("risk", initial_cash=1_000_000, max_position_pct=0.4)
    with pytest.raises(ValueError, match="insufficient cash"):
        paper.place_order(acct["account_id"], "005930", "BUY", 200)
    with pytest.raises(ValueError, match="per-position cap"):
        paper.place_order(acct["account_id"], "005930", "BUY", 50)  # 500k > 40% of 1M
    with pytest.raises(ValueError, match="no short selling"):
        paper.place_order(acct["account_id"], "005930", "SELL", 10)


def test_emergency_stop_and_resume(tmp_services):
    _seed_bar(tmp_services)
    paper = tmp_services.paper
    acct = paper.create_account("stop", initial_cash=10_000_000, max_position_pct=1.0)
    paper.place_order(acct["account_id"], "005930", "BUY", 10)
    stopped = paper.emergency_stop(acct["account_id"])
    assert stopped["status"] == "stopped"
    assert stopped["cancelled_orders"] == 1
    assert paper.list_orders(acct["account_id"])[0]["status"] == "cancelled"
    with pytest.raises(ValueError, match="stopped"):
        paper.place_order(acct["account_id"], "005930", "BUY", 10)
    paper.resume(acct["account_id"])
    order = paper.place_order(acct["account_id"], "005930", "BUY", 10)
    assert order["status"] == "pending"


def test_session_recovery(tmp_services, tmp_path):
    _seed_bar(tmp_services)
    paper = tmp_services.paper
    acct = paper.create_account("recover", initial_cash=10_000_000, max_position_pct=1.0)
    paper.place_order(acct["account_id"], "005930", "BUY", 100)
    paper.process_bar(
        acct["account_id"],
        "005930",
        ts="2026-09-02T00:00:00+00:00",
        open_price=10_000,
        high=10_100,
        low=9_900,
        close=10_000,
        volume=50_000,
    )
    paper.place_order(acct["account_id"], "005930", "SELL", 40)
    before = paper.get_account(acct["account_id"])

    # Simulate process restart: brand-new Store + engine on same data dir.
    settings = Settings(data_dir=tmp_services.settings.data_dir)
    store2 = Store(settings)
    try:
        paper2 = PaperTradingEngine(store2)
        after = paper2.get_account(acct["account_id"])
        assert after["cash"] == before["cash"]
        assert after["positions"][0]["quantity"] == 100
        orders = paper2.list_orders(acct["account_id"])
        assert any(o["side"] == "SELL" and o["status"] == "pending" for o in orders)
    finally:
        store2.close()


def test_auto_trade_opt_in_and_abstention(tmp_services):
    _seed_bar(tmp_services)
    _seed_bar(tmp_services, "000660", 20_000.0)
    paper = tmp_services.paper
    acct = paper.create_account("auto", initial_cash=10_000_000, max_position_pct=0.6)
    candidates = [
        {
            "instrument_id": "005930",
            "abstain": False,
            "rank": 1,
            "net_expected_return": 0.01,
            "model_id": "m1",
            "strategy_id": "momentum",
        },
        {
            "instrument_id": "000660",
            "abstain": True,
            "abstain_reason": "ci_includes_base",
            "rank": None,
            "model_id": "m1",
            "strategy_id": "momentum",
        },
    ]
    # Not enabled: nothing trades.
    out = paper.apply_alpha_candidates(acct["account_id"], candidates)
    assert out["created"] == []
    assert paper.list_orders(acct["account_id"]) == []
    # Enabled: active candidate orders, abstained never does.
    paper.set_auto_trade(acct["account_id"], True)
    out = paper.apply_alpha_candidates(acct["account_id"], candidates)
    assert len(out["created"]) == 1
    assert out["created"][0]["instrument_id"] == "005930"
    assert out["created"][0]["source"] == "alpha"
    assert any(s["instrument_id"] == "000660" for s in out["skipped"])


def test_no_real_order_api_anywhere():
    """Code audit: no provider or engine exposes a real order path."""
    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    forbidden = re.compile(
        r"def\s+(place_order|submit_order|send_order|execute_order|buy_stock|sell_stock)\b"
    )
    offenders = []
    for path in root.rglob("*.py"):
        if "paper.py" in str(path):
            continue  # paper place_order writes local tables only
        text = path.read_text()
        if forbidden.search(text):
            offenders.append(str(path))
        # Broker order endpoints must not appear in adapters.
        if "providers" in str(path) and re.search(
            r"order-cash|order_stock|/orders\b|trading/order", text
        ):
            offenders.append(str(path))
    assert offenders == []
    # Paper engine itself must not perform network I/O.
    paper_text = (root / "engines" / "paper.py").read_text()
    assert "httpx" not in paper_text and "requests" not in paper_text


def test_paper_api_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        job = client.post("/api/v1/jobs/collection", json={"day": "2026-09-01"}).json()
        import time

        deadline = time.time() + 60
        while time.time() < deadline:
            state = client.get(f"/api/v1/jobs/{job['job_id']}").json()
            if state["state"] in ("done", "failed", "cancelled"):
                break
            time.sleep(0.1)
        assert state["state"] == "done", state

        resp = client.post(
            "/api/v1/paper/accounts",
            json={"name": "api-test", "initial_cash": 10_000_000, "max_position_pct": 1.0},
        )
        assert resp.status_code == 200, resp.text
        acct = resp.json()
        assert acct["data_kind"] == "mock"
        order = client.post(
            f"/api/v1/paper/accounts/{acct['account_id']}/orders",
            json={"instrument_id": "005930", "side": "BUY", "quantity": 10},
        )
        assert order.status_code == 200, order.text
        processed = client.post(f"/api/v1/paper/accounts/{acct['account_id']}/process")
        assert processed.status_code == 200, processed.text
        assert len(processed.json()["fills"]) == 1
        state = client.get(f"/api/v1/paper/accounts/{acct['account_id']}").json()
        assert state["positions"][0]["quantity"] == 10
        stopped = client.post(f"/api/v1/paper/accounts/{acct['account_id']}/emergency-stop")
        assert stopped.json()["status"] == "stopped"
        rejected = client.post(
            f"/api/v1/paper/accounts/{acct['account_id']}/orders",
            json={"instrument_id": "005930", "side": "BUY", "quantity": 1},
        )
        assert rejected.status_code == 400


def test_portfolio_backtest_api_job(seeded_services, tmp_path, monkeypatch):
    """Portfolio job through services on seeded mock data (fixed dataset)."""
    days = seeded_services._seeded_days
    # Snapshot the seeded provider scope as a fixed dataset.
    snap = seeded_services.job_snapshot("job-x", _NoCancel(), "ds-stage05", "mock")
    assert snap["dataset_id"] == "ds-stage05"
    result = seeded_services.job_portfolio_backtest(
        "job-y",
        _NoCancel(),
        "momentum",
        ["005930", "000660"],
        days[0].isoformat(),
        days[-1].isoformat(),
        "ds-stage05",
        "swing",
        {"max_positions": 2, "max_position_pct": 0.5},
    )
    assert result["kind"] == "portfolio"
    assert result["data_kind"] == "mock"
    assert result["dataset_id"] == "ds-stage05"
    assert result["final_equity"] == pytest.approx(
        result["initial_capital"] + sum(t["pnl"] for t in result["trades"]), abs=0.05
    )
    compare = seeded_services.job_backtest_compare(
        "job-z",
        _NoCancel(),
        ["momentum", "mean_reversion"],
        ["005930"],
        days[0].isoformat(),
        days[-1].isoformat(),
        "ds-stage05",
        "swing",
        {"max_positions": 1, "max_position_pct": 1.0},
    )
    assert len(compare["comparison"]) == 2


class _NoCancel:
    def is_set(self):
        return False
