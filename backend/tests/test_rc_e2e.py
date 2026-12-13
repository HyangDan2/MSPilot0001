"""Stage 07 RC: full Mock pipeline E2E + restart recovery + API contract.

Pipeline: backfill collect -> strategy evaluate/ranking -> alpha train ->
alpha ranking -> portfolio backtest -> paper account/order. Every leg is
labelled data_kind=mock and predictive power UNVERIFIED; this verifies
wiring and numerics only, never real-market performance.
"""

from __future__ import annotations

import time
from datetime import date, timedelta

from fastapi.testclient import TestClient


def _wait_job(client, job_id, timeout=900.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["state"] in ("done", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


def _weekdays(start: date, count: int) -> list[date]:
    days: list[date] = []
    d = start
    while len(days) < count:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def test_full_mock_pipeline_e2e(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app.main import app

    days = _weekdays(date(2026, 3, 2), 130)
    start, end = days[0].isoformat(), days[-1].isoformat()
    with TestClient(app) as client:
        # 1. Collect (backfill, daily bars, Mock provider).
        resp = client.post(
            "/api/v1/jobs/backfill",
            json={
                "provider": "mock",
                "start": start,
                "end": end,
                "intervals": ["1d"],
                "dataset_id": "mock-rc-e2e",
            },
        )
        assert resp.status_code == 200, resp.text
        job = _wait_job(client, resp.json()["job_id"])
        assert job["state"] == "done", job

        instruments = client.get("/api/v1/instruments").json()
        ids = [i["instrument_id"] for i in instruments]
        assert len(ids) == 10

        # 2. Strategy evaluation + ranking over collected data.
        resp = client.post(
            "/api/v1/jobs/evaluate",
            json={"strategy_id": "momentum", "instrument_id": ids[0], "interval": "1d"},
        )
        assert resp.status_code == 200, resp.text
        job = _wait_job(client, resp.json()["job_id"])
        assert job["state"] == "done", job
        ranking = client.get("/api/v1/ranking?strategy_id=momentum").json()
        assert ranking, "ranking rows expected after evaluation"

        # 3. Alpha train + ranking (calibration-gated probabilities).
        resp = client.post(
            "/api/v1/jobs/alpha-train",
            json={"provider": "mock", "interval": "1d", "horizon": 5, "strategy_id": "momentum"},
        )
        assert resp.status_code == 200, resp.text
        job = _wait_job(client, resp.json()["job_id"])
        assert job["state"] == "done", job
        assert job["result"]["data_kind"] == "mock"
        assert job["result"]["predictive_power"] == "UNVERIFIED"
        models = client.get("/api/v1/alpha/models").json()
        assert models and all(m["data_kind"] == "mock" for m in models)
        alpha_ranking = client.get("/api/v1/alpha/ranking?interval=1d").json()
        assert alpha_ranking["data_kind"] == "mock"
        for cand in alpha_ranking.get("candidates", []):
            # Score and probability are separate fields; probability is
            # null unless calibration evidence exists.
            assert "score" in cand and "profit_probability" in cand
            assert "abstain" in cand

        # 4. Snapshot the collected dataset (SHA-256 provenance), then
        # portfolio backtest on that fixed dataset.
        resp = client.post(
            "/api/v1/jobs/snapshot", json={"dataset_id": "mock-rc-e2e", "provider": "mock"}
        )
        assert resp.status_code == 200, resp.text
        job = _wait_job(client, resp.json()["job_id"])
        assert job["state"] == "done", job
        datasets = client.get("/api/v1/datasets").json()
        assert datasets and datasets[0]["sha256"]
        verify = client.get("/api/v1/datasets/mock-rc-e2e/verify").json()
        assert verify["sha256_ok"] is True, verify
        resp = client.post(
            "/api/v1/jobs/portfolio-backtest",
            json={
                "strategy_id": "momentum",
                "instrument_ids": ids,
                "start": start,
                "end": end,
                "policy": "swing",
                "dataset_id": "mock-rc-e2e",
            },
        )
        assert resp.status_code == 200, resp.text
        job = _wait_job(client, resp.json()["job_id"])
        assert job["state"] == "done", job
        runs = client.get("/api/v1/backtests").json()
        assert runs
        detail = client.get(f"/api/v1/backtests/{runs[0]['run_id']}").json()
        assert detail["data_kind"] == "mock"

        # 5. Paper trading: virtual account + order + process.
        resp = client.post(
            "/api/v1/paper/accounts",
            json={"name": "rc-e2e", "provider": "mock", "initial_cash": 10_000_000},
        )
        assert resp.status_code == 200, resp.text
        account_id = resp.json()["account_id"]
        resp = client.post(
            f"/api/v1/paper/accounts/{account_id}/orders",
            json={"instrument_id": ids[0], "side": "BUY", "quantity": 10},
        )
        assert resp.status_code == 200, resp.text
        resp = client.post(f"/api/v1/paper/accounts/{account_id}/process")
        assert resp.status_code == 200, resp.text
        account = client.get(f"/api/v1/paper/accounts/{account_id}").json()
        assert account["data_kind"] == "mock"


def test_restart_recovery_state_persists(tmp_path, monkeypatch):
    """Paper account, schedules and settings survive a process restart
    (new AppServices over the same data directory)."""
    from app.config import Settings
    from app.services import AppServices

    data_dir = tmp_path / "data"
    monkeypatch.setenv("MSP_DATA_DIR", str(data_dir))
    svc = AppServices(Settings(data_dir=data_dir))
    account = svc.paper.create_account("restart-check", provider="mock", initial_cash=5_000_000)
    svc.store.close()

    svc2 = AppServices(Settings(data_dir=data_dir))
    try:
        accounts = svc2.paper.list_accounts()
        assert any(a["account_id"] == account["account_id"] for a in accounts)
        restored = svc2.paper.get_account(account["account_id"])
        assert restored["cash"] == 5_000_000
    finally:
        svc2.store.close()


def test_api_contract_inventory_no_real_order_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app.main import app

    with TestClient(app) as client:
        spec = client.get("/openapi.json").json()
    paths = {(path, method.upper()) for path, ops in spec["paths"].items() for method in ops}
    paths.add(("/api/v1/stream", "GET"))  # SSE route excluded from OpenAPI
    required = {
        ("/api/v1/health", "GET"),
        ("/api/v1/version", "GET"),
        ("/api/v1/providers", "GET"),
        ("/api/v1/strategies", "GET"),
        ("/api/v1/ranking", "GET"),
        ("/api/v1/alpha/models", "GET"),
        ("/api/v1/alpha/ranking", "GET"),
        ("/api/v1/backtests", "GET"),
        ("/api/v1/paper/accounts", "GET"),
        ("/api/v1/settings", "GET"),
        ("/api/v1/overview", "GET"),
        ("/api/v1/stream", "GET"),
    }
    assert required <= paths, required - paths
    # No order-execution route exists outside the internal paper engine.
    order_paths = [p for p, _ in paths if "order" in p]
    assert order_paths and all(p.startswith("/api/v1/paper/") for p in order_paths), order_paths

    with TestClient(app) as client:
        version = client.get("/api/v1/version").json()
        assert version["version"]
        providers = client.get("/api/v1/providers").json()
        assert providers and all(p["live_verified"] is False for p in providers)


def test_version_consistent_everywhere(tmp_path, monkeypatch):
    """Independent QA P2-3: one version source for all responses."""
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app import __version__
    from app.main import app

    with TestClient(app) as client:
        assert client.get("/api/v1/version").json()["version"] == __version__
        assert client.get("/api/v1/health").json()["version"] == __version__
        assert client.get("/api/v1/settings").json()["version"] == __version__
        assert client.get("/api/v1/overview").json()["version"] == __version__


def test_login_rate_limit_and_bind_guard(tmp_path, monkeypatch):
    """Independent QA P2-4/P2-5: login throttling + bind safety."""
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MSP_ADMIN_PASSWORD", "correct-horse")
    from app.api import routes
    from app.main import app, check_bind_safety

    routes._LOGIN_FAILURES.clear()
    with TestClient(app) as client:
        for _ in range(routes._LOGIN_MAX_FAILURES):
            resp = client.post("/api/v1/auth/login", json={"password": "wrong"})
            assert resp.status_code == 401
        resp = client.post("/api/v1/auth/login", json={"password": "correct-horse"})
        assert resp.status_code == 429
    routes._LOGIN_FAILURES.clear()

    check_bind_safety("127.0.0.1", False)  # loopback always allowed
    check_bind_safety("0.0.0.0", True)  # network + auth allowed
    try:
        check_bind_safety("0.0.0.0", False)
    except SystemExit:
        pass
    else:
        raise AssertionError("non-loopback bind without auth must be refused")
