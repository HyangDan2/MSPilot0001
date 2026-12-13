"""Job Manager (TASK-03) — one managed background worker.

Job lifecycle: queued -> running -> done | failed | cancelled.
- **Duplicate runs:** identity key ``(job_type, target, window)``; a
  second request for an already-running identical job returns the
  existing job instead of starting a duplicate.
- **Server restart:** jobs left ``running`` at shutdown are marked
  ``interrupted`` on startup and can be re-run.
- **Failure:** reason + partial outputs are recorded; failed jobs never
  silently present partial results as final.
- **Cancellation:** cooperative — the worker checks the cancel flag
  between units of work and stops cleanly, recording ``cancelled``.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from ..jsonutil import dumps as safe_dumps
from ..jsonutil import loads as safe_loads


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


class JobManager:
    def __init__(self, store, dispatcher, max_workers: int = 1) -> None:
        self.store = store
        self.dispatcher = dispatcher
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="msp-worker")
        self._cancel_flags: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    # -- lifecycle --------------------------------------------------------
    def submit(
        self, job_type: str, target: str, window: str, fn: Callable[..., dict], *args: Any
    ) -> dict:
        identity = f"{job_type}|{target}|{window}"
        existing = self.store.meta_query(
            "SELECT * FROM jobs WHERE identity_key = ? ORDER BY created_at DESC LIMIT 1",
            (identity,),
        )
        if existing:
            row = dict(existing[0])
            if row["state"] in ("queued", "running", "done"):
                # Identical job already exists (running or finished): return it
                # instead of starting a duplicate.
                return self._row_to_job(row, duplicate=True)
            # Failed / cancelled / interrupted: retry the same logical job in place.
            job_id = row["job_id"]
            now = _utcnow()
            self.store.meta_execute(
                """UPDATE jobs SET state = 'queued', progress = 0, result_json = NULL,
                                   error = NULL, cancel_requested = 0, updated_at = ?
                   WHERE job_id = ?""",
                (now, job_id),
            )
            cancel_flag = threading.Event()
            with self._lock:
                self._cancel_flags[job_id] = cancel_flag
            self.executor.submit(self._run, job_id, job_type, fn, args, cancel_flag)
            return self.get(job_id)
        job_id = str(uuid.uuid4())
        now = _utcnow()
        try:
            self.store.meta_execute(
                """INSERT INTO jobs (job_id, job_type, target, window, identity_key,
                                     state, progress, result_json, error, cancel_requested,
                                     created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'queued', 0, NULL, NULL, 0, ?, ?)""",
                (job_id, job_type, target, window, identity, now, now),
            )
        except Exception:
            # Concurrent submit raced us: return the winner's job.
            rows = self.store.meta_query("SELECT * FROM jobs WHERE identity_key = ?", (identity,))
            if rows:
                return self._row_to_job(dict(rows[0]), duplicate=True)
            raise
        cancel_flag = threading.Event()
        with self._lock:
            self._cancel_flags[job_id] = cancel_flag
        self.executor.submit(self._run, job_id, job_type, fn, args, cancel_flag)
        return self.get(job_id)

    def _run(self, job_id: str, job_type: str, fn, args, cancel_flag) -> None:
        if cancel_flag.is_set():
            # Cancelled while queued: never start the work at all.
            self._set_state(job_id, "cancelled", progress=100)
            self.dispatcher.emit("job.completed", {"job_id": job_id, "state": "cancelled"})
            return
        self._set_state(job_id, "running", progress=0)
        self.dispatcher.emit("job.started", {"job_id": job_id, "job_type": job_type})
        try:
            result = fn(job_id, cancel_flag, *args)
            if cancel_flag.is_set():
                self._set_state(job_id, "cancelled", progress=100)
                self.dispatcher.emit("job.completed", {"job_id": job_id, "state": "cancelled"})
            else:
                self._set_state(job_id, "done", progress=100, result=result)
                self.dispatcher.emit("job.completed", {"job_id": job_id, "state": "done"})
        except Exception as exc:  # noqa: BLE001 — job failure must be recorded, not raised
            self._set_state(job_id, "failed", error=str(exc))
            self.dispatcher.emit("job.failed", {"job_id": job_id, "error": str(exc)})

    def _set_state(
        self,
        job_id: str,
        state: str,
        progress: int | None = None,
        result: dict | None = None,
        error: str | None = None,
    ) -> None:
        sets = ["state = ?", "updated_at = ?"]
        params: list[Any] = [state, _utcnow()]
        if progress is not None:
            sets.append("progress = ?")
            params.append(progress)
        if result is not None:
            sets.append("result_json = ?")
            params.append(safe_dumps(result))
        if error is not None:
            sets.append("error = ?")
            params.append(error)
        params.append(job_id)
        self.store.meta_execute(
            f"UPDATE jobs SET {', '.join(sets)} WHERE job_id = ?", tuple(params)
        )
        if state in ("done", "failed", "cancelled") or progress is not None:
            self.dispatcher.emit(
                "job.progress",
                {"job_id": job_id, "state": state, "progress": progress},
            )

    def progress(self, job_id: str, pct: int) -> None:
        self._set_state(job_id, "running", progress=max(0, min(100, pct)))

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            flag = self._cancel_flags.get(job_id)
        if flag is None:
            return False
        flag.set()
        self.store.meta_execute(
            "UPDATE jobs SET cancel_requested = 1, updated_at = ? WHERE job_id = ?",
            (_utcnow(), job_id),
        )
        return True

    def is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            flag = self._cancel_flags.get(job_id)
        return bool(flag and flag.is_set())

    # -- queries ------------------------------------------------------------
    def get(self, job_id: str) -> dict | None:
        rows = self.store.meta_query("SELECT * FROM jobs WHERE job_id = ?", (job_id,))
        return self._row_to_job(dict(rows[0])) if rows else None

    def list_jobs(self, limit: int = 50) -> list[dict]:
        rows = self.store.meta_query(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [self._row_to_job(dict(r)) for r in rows]

    def recover_interrupted(self) -> int:
        """Mark jobs left ``running``/``queued`` at shutdown as interrupted."""
        rows = self.store.meta_query("SELECT job_id FROM jobs WHERE state IN ('running', 'queued')")
        for row in rows:
            self._set_state(row["job_id"], "interrupted", error="server restart")
        return len(rows)

    @staticmethod
    def _row_to_job(row: dict, duplicate: bool = False) -> dict:
        return {
            "job_id": row["job_id"],
            "job_type": row["job_type"],
            "target": row["target"],
            "window": row["window"],
            "state": row["state"],
            "progress": row["progress"],
            "result": safe_loads(row.get("result_json")) if row.get("result_json") else None,
            "error": row.get("error"),
            "cancel_requested": bool(row.get("cancel_requested")),
            "duplicate": duplicate,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
