"""RC.2 read-only visualization endpoints (app/api/viz.py).

These views must reproduce numbers the engines already report (V13):
the indicator series ends at GET /indicators, the backtest drawdown
peaks at the stored max_drawdown, returns statistics equal
GET /research/descriptive, and missing values stay null (never 0).
"""

from __future__ import annotations

import math
import time

import pytest
from fastapi.testclient import TestClient

IDS = ["005930", "000660", "035420"]


def _wait_job(client, job_id, timeout=300.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["state"] in ("done", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    import os

    data_dir = tmp_path_factory.mktemp("viz") / "data"
    old = os.environ.get("MSP_DATA_DIR")
    os.environ["MSP_DATA_DIR"] = str(data_dir)
    from app import main

    main._SERVICES = None
    from app.main import app

    with TestClient(app) as c:
        job = c.post(
            "/api/v1/jobs/backfill",
            json={
                "provider": "mock",
                "start": "2026-09-01",
                "end": "2026-11-27",
                "dataset_id": "mock-viz",
                "intervals": ["1d"],
                "instrument_ids": IDS,
            },
        ).json()
        assert _wait_job(c, job["job_id"])["state"] == "done"
        bt = c.post(
            "/api/v1/jobs/backtest",
            json={
                "strategy_id": "momentum",
                "instrument_id": "005930",
                "start": "2026-09-01",
                "end": "2026-11-27",
                "dataset_id": "mock-viz",
            },
        ).json()
        done = _wait_job(c, bt["job_id"])
        assert done["state"] == "done", done
        c.run_id = done["result"]["run_id"]
        yield c
    if old is None:
        os.environ.pop("MSP_DATA_DIR", None)
    else:
        os.environ["MSP_DATA_DIR"] = old
    main._SERVICES = None


def _close(a, b):
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def test_indicator_series_last_row_equals_latest(client):
    series = client.get("/api/v1/instruments/005930/indicators/series").json()
    latest = client.get("/api/v1/instruments/005930/indicators").json()
    assert series["bars_used"] == latest["bars_used"] > 0
    assert len(series["timestamps"]) == series["bars_used"]
    for key, value in latest["indicators"].items():
        assert _close(series["series"][key][-1], value), key
    # Warm-up is null, never 0.
    assert series["series"]["sma_60"][0] is None
    assert series["data_kind"] == "mock"


def test_indicator_series_rejects_unknown_field(client):
    r = client.get("/api/v1/instruments/005930/indicators/series?fields=nope")
    assert r.status_code == 400


def test_regime_series_last_equals_regime(client):
    series = client.get("/api/v1/market/regime/series?instrument_id=005930").json()
    assert len(series["regime"]) == len(series["timestamps"]) == len(series["close"])
    assert series["regime"][0] == "unknown"  # warm-up
    assert series["realized_vol"][0] is None


def test_returns_match_descriptive(client):
    ret = client.get("/api/v1/research/returns?instrument_id=005930&limit=500").json()
    desc = client.get("/api/v1/research/descriptive?instrument_id=005930&limit=500").json()
    assert ret["summary"]["n"] == len(ret["returns"])
    assert sum(ret["histogram"]["counts"]) == len(ret["returns"])
    d = desc["returns"]
    assert _close(ret["summary"]["mean"], d["mean"])
    lo, hi = ret["mean_ci"]["ci_low"], ret["mean_ci"]["ci_high"]
    assert lo <= ret["summary"]["mean"] <= hi


def test_risk_return_and_regression(client):
    rr = client.get("/api/v1/research/risk-return").json()
    assert {r["instrument_id"] for r in rr["rows"]} == set(IDS)
    for row in rr["rows"]:
        assert row["n"] >= 10 and row["ann_volatility"] > 0
    reg = client.post(
        "/api/v1/research/regression",
        json={"instrument_id": "000660", "benchmark_id": "005930"},
    ).json()
    assert reg["n"] == len(reg["x"]) == len(reg["y"]) >= 10
    assert 0 <= reg["r_squared"] <= 1
    same = client.post(
        "/api/v1/research/regression",
        json={"instrument_id": "005930", "benchmark_id": "005930"},
    )
    assert same.status_code == 400


def test_breadth_counts_sum_to_universe(client):
    b = client.get("/api/v1/market/breadth").json()
    assert (
        b["advance"] + b["decline"] + b["unchanged"] + b["no_change_data"] == (b["universe_size"])
    )
    assert b["universe"] == "stored_sample"
    assert sum(s["instruments"] for s in b["sectors"]) == b["universe_size"]


def test_backtest_analytics_reproduces_stored_metrics(client):
    run = client.get(f"/api/v1/backtests/{client.run_id}").json()
    a = client.get(f"/api/v1/backtests/{client.run_id}/analytics").json()
    assert a["equity"]["values"] == [p["equity"] for p in run["equity_curve"]]
    dd = [d for d in a["drawdown"] if d is not None]
    # The engine's max_drawdown is measured on the per-bar marks; the stored
    # curve's last point is the forced-exit equity (after exit costs), which
    # the engine does not include. So engine max lies between the two.
    engine_dd = run["result"]["max_drawdown"]
    assert max(dd[:-1]) - 1e-6 <= engine_dd <= max(dd) + 1e-6
    assert len(a["trade_returns"]) == len(run["trades"])
    assert sum(r["pnl"] for r in a["pnl_by_instrument"]) == pytest.approx(
        sum(t["pnl"] for t in run["trades"])
    )
    assert a["costs"]["fees"] == pytest.approx(sum(t["fee"] for t in run["trades"]))
    bench = client.get(f"/api/v1/backtests/{client.run_id}/benchmark").json()
    assert bench["available"] is True
    assert bench["kind"] == "instrument_buy_and_hold"
    assert bench["values"][0] == pytest.approx(run["result"]["initial_capital"])


def test_backtest_prices_cover_trades(client):
    run = client.get(f"/api/v1/backtests/{client.run_id}").json()
    p = client.get(f"/api/v1/backtests/{client.run_id}/prices").json()
    assert p["available"] is True
    assert len(p["close"]) == len(p["timestamps"]) > 0
    assert len(p["trades"]) == len(
        [t for t in run["trades"] if t["instrument_id"] == p["instrument_id"]]
    )
    days = {t[:10] for t in p["timestamps"]}
    for t in p["trades"]:
        assert t["entry_ts"][:10] in days
    assert client.get("/api/v1/backtests/nope/prices").status_code == 404


def test_backtest_analytics_404(client):
    assert client.get("/api/v1/backtests/nope/analytics").status_code == 404


def test_paper_analytics(client):
    acct = client.post("/api/v1/paper/accounts", json={"name": "viz"}).json()
    aid = acct["account_id"]
    client.post(
        f"/api/v1/paper/accounts/{aid}/orders",
        json={"instrument_id": "005930", "side": "BUY", "quantity": 10},
    )
    client.post(f"/api/v1/paper/accounts/{aid}/process")
    a = client.get(f"/api/v1/paper/accounts/{aid}/analytics").json()
    assert a["virtual"] is True
    assert len(a["equity"]) == len(a["timestamps"]) >= 1
    vals = client.get(f"/api/v1/paper/accounts/{aid}/valuations").json()
    assert a["equity"] == [v["equity"] for v in vals]
    assert any(e["type"] == "order" for e in a["events"])


def test_daily_counts_never_claims_completeness(client):
    d = client.get("/api/v1/data/daily-counts?days=10").json()
    assert d["completeness"] is None
    assert len(d["dates"]) <= 10
    assert all(c[2] == 1 for c in d["counts"])  # one 1d bar per instrument/day


def test_index_series_point_in_time(client):
    s = client.get("/api/v1/indices/0001/series").json()
    assert s["name"] == "KOSPI"
    assert len(s["timestamps"]) == len(s["close"])
    # No aux collected in this fixture: empty, never fabricated.
    assert s["close"] == [] or all(v is None or v > 0 for v in s["close"])
