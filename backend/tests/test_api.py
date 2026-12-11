"""API: health, collection job end-to-end, bars, SSE stream."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient


def _wait_job(client, job_id, timeout=60.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/api/v1/jobs/{job_id}")
        job = resp.json()
        if job["state"] in ("done", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


def test_health_and_instruments(tmp_path, monkeypatch):

    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app.main import app

    with TestClient(app) as client:
        health = client.get("/api/v1/health").json()
        assert health["status"] == "ok"
        assert health["dependencies"]["duckdb"] is True
        instruments = client.get("/api/v1/instruments").json()
        assert len(instruments) == 10
        ids = [i["instrument_id"] for i in instruments]
        assert "005930" in ids and "000660" in ids


def test_collection_job_then_bars(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app.main import app

    with TestClient(app) as client:
        resp = client.post("/api/v1/jobs/collection", json={"day": "2026-09-01"})
        assert resp.status_code == 200
        job = _wait_job(client, resp.json()["job_id"])
        assert job["state"] == "done", job
        assert job["result"]["batches"]
        assert sum(b["rows_inserted"] for b in job["result"]["batches"]) == 10 * (390 + 78 + 1)
        bars = client.get("/api/v1/instruments/005930/bars?interval=1d&limit=5").json()
        assert len(bars["bars"]) == 1
        assert bars["bars"][0]["data_kind"] == "mock"
        # Duplicate collection for the same day returns the same job (dedup by identity).
        dup = client.post("/api/v1/jobs/collection", json={"day": "2026-09-01"})
        assert dup.json()["duplicate"] is True


def test_sse_stream_receives_job_events(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from app.main import app

    with TestClient(app) as client:
        with client.stream("GET", "/api/v1/stream") as stream:
            assert stream.status_code == 200
            job = client.post("/api/v1/jobs/collection", json={"day": "2026-09-01"}).json()
            seen = []
            for line in stream.iter_lines():
                if line.startswith("event:"):
                    seen.append(line[len("event: ") :])
                if "job.completed" in seen:
                    break
                if len(seen) > 500:
                    break
            assert "job.started" in seen
            assert "job.completed" in seen
            assert "market.data.received" in seen
        _wait_job(client, job["job_id"])
