"""Job Manager: dedup, cancel, failure, restart recovery."""

from __future__ import annotations

import time


def _wait_done(jobs, job_id, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = jobs.get(job_id)
        if job and job["state"] in ("done", "failed", "cancelled", "interrupted"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


def test_duplicate_submit_returns_existing_job(tmp_services):
    def slow(job_id, cancel_flag):
        time.sleep(0.5)
        return {"ok": True}

    first = tmp_services.jobs.submit("test", "target-a", "w1", slow)
    second = tmp_services.jobs.submit("test", "target-a", "w1", slow)
    assert second["job_id"] == first["job_id"]
    assert second["duplicate"] is True
    job = _wait_done(tmp_services.jobs, first["job_id"])
    assert job["state"] == "done"


def test_job_failure_is_recorded(tmp_services):
    def boom(job_id, cancel_flag):
        raise RuntimeError("boom")

    job = tmp_services.jobs.submit("test", "target-b", "w1", boom)
    done = _wait_done(tmp_services.jobs, job["job_id"])
    assert done["state"] == "failed"
    assert "boom" in done["error"]


def test_cancel_is_cooperative(tmp_services):
    def long_job(job_id, cancel_flag):
        for _ in range(100):
            if cancel_flag.is_set():
                return {"cancelled": True}
            time.sleep(0.05)
        return {"ok": True}

    job = tmp_services.jobs.submit("test", "target-c", "w1", long_job)
    time.sleep(0.2)
    assert tmp_services.jobs.cancel(job["job_id"]) is True
    done = _wait_done(tmp_services.jobs, job["job_id"])
    assert done["state"] == "cancelled"


def test_restart_recovery_marks_interrupted(tmp_services):
    tmp_services.store.meta_execute(
        """INSERT INTO jobs (job_id, job_type, target, window, identity_key, state,
                            progress, result_json, error, cancel_requested, created_at, updated_at)
           VALUES ('j1', 'test', 't', 'w', 'k1', 'running', 10, NULL, NULL, 0, 'x', 'x')"""
    )
    recovered = tmp_services.jobs.recover_interrupted()
    assert recovered == 1
    assert tmp_services.jobs.get("j1")["state"] == "interrupted"
