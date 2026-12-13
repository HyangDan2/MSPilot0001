"""Stage 02 API: provider capabilities, backfill/aux jobs, aux queries."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient


def _wait_job(client, job_id, timeout=120.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["state"] in ("done", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish")


def test_providers_capability_matrix(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app.main import app

    with TestClient(app) as client:
        providers = client.get("/api/v1/providers").json()
        by_name = {p["provider"]: p for p in providers}
        assert set(by_name) == {"mock", "kis", "kiwoom", "krx", "dart"}
        assert by_name["mock"]["data_kind"] == "mock"
        assert by_name["mock"]["configured"] is True
        for name in ("kis", "kiwoom", "krx", "dart"):
            assert by_name[name]["configured"] is False
            assert by_name[name]["health"]["state"] == "not_configured"
            assert by_name[name]["live_verified"] is False
            caps = {c["capability"]: c["supported"] for c in by_name[name]["capabilities"]}
            assert len(caps) == 10  # full matrix, unsupported explicit
        dart_caps = {c["capability"]: c["supported"] for c in by_name["dart"]["capabilities"]}
        assert dart_caps["fundamentals"] is True
        assert dart_caps["historical_bars"] is False


def test_backfill_aux_and_queries(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app.main import app

    with TestClient(app) as client:
        job = client.post(
            "/api/v1/jobs/backfill",
            json={
                "provider": "mock",
                "start": "2026-09-01",
                "end": "2026-09-03",
                "dataset_id": "mock-api-bf",
                "intervals": ["1d"],
                "instrument_ids": ["005930", "000660"],
            },
        ).json()
        done = _wait_job(client, job["job_id"])
        assert done["state"] == "done", done
        assert done["result"]["rows_inserted"] == 6
        assert done["result"]["data_kind"] == "mock"

        aux = client.post(
            "/api/v1/jobs/collect-aux",
            json={
                "provider": "mock",
                "start": "2026-01-01",
                "end": "2026-12-31",
                "dataset_id": "mock-api-aux",
                "instrument_ids": ["005930"],
            },
        ).json()
        done = _wait_job(client, aux["job_id"])
        assert done["state"] == "done", done

        index = client.get("/api/v1/indices/0001/bars").json()
        assert index["bars"] and index["bars"][0]["data_kind"] == "mock"
        flow = client.get("/api/v1/instruments/005930/investor-flow").json()
        assert flow and flow[0]["data_kind"] == "mock"
        fin = client.get("/api/v1/instruments/005930/financials").json()
        assert fin and fin[0]["available_ts"] > fin[0]["period_end"]
        disc = client.get("/api/v1/disclosures?instrument_id=005930").json()
        assert disc
        actions = client.get("/api/v1/corporate-actions?instrument_id=005930").json()
        assert actions
        runs = client.get("/api/v1/collection-runs").json()
        assert runs and runs[0]["provider"] == "mock"
        quality = client.get("/api/v1/quality-report").json()
        assert "issues_by_code" in quality

        snap = client.post(
            "/api/v1/jobs/snapshot",
            json={"dataset_id": "mock-api-snap", "provider": "mock"},
        ).json()
        done = _wait_job(client, snap["job_id"])
        assert done["state"] == "done", done
        verify = client.get("/api/v1/datasets/mock-api-snap/verify").json()
        assert verify["sha256_ok"] is True
