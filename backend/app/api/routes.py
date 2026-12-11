"""REST API (API_SPEC.md). All responses carry ``data_kind`` / ``dataset_id``
so the UI always shows Mock vs Live and the data vintage. No endpoint
returns a score as a profit probability.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter(prefix="/api/v1")


def _services():
    from ..main import get_services

    return get_services()


def _bar_dict(row) -> dict:
    return {
        "instrument_id": row[0],
        "open": float(row[5]),
        "high": float(row[6]),
        "low": float(row[7]),
        "close": float(row[8]),
        "volume": int(row[9]),
        "amount": float(row[10]) if row[10] is not None else None,
        "interval": row[11],
        "bar_start": str(row[12]),
        "available_ts": str(row[15]) if row[15] is not None else None,
        "provider": row[16],
        "dataset_id": row[18],
        "data_kind": "mock" if row[16] == "mock" else "live",
    }


# -- health ------------------------------------------------------------------
@router.get("/health")
def health():
    svc = _services()
    try:
        svc.store.query_bars("SELECT 1")
        duck_ok = True
    except Exception:  # noqa: BLE001 — health probe must never raise
        duck_ok = False
    try:
        svc.store.meta_query("SELECT 1")
        meta_ok = True
    except Exception:  # noqa: BLE001 — health probe must never raise
        meta_ok = False
    return {
        "status": "ok" if duck_ok and meta_ok else "degraded",
        "version": "0.1.0",
        "started_at": svc.started_at.isoformat(),
        "dependencies": {"duckdb": duck_ok, "sqlite": meta_ok},
        "providers": svc.provider_status(),
    }


# -- instruments & bars --------------------------------------------------------
@router.get("/instruments")
def instruments():
    svc = _services()
    rows = svc.store.query_bars(
        "SELECT instrument_id, isin, ticker, name, exchange, market, sector FROM instruments ORDER BY instrument_id"
    )
    return [
        {
            "instrument_id": r[0],
            "isin": r[1],
            "ticker": r[2],
            "name": r[3],
            "exchange": r[4],
            "market": r[5],
            "sector": r[6],
        }
        for r in rows
    ]


@router.get("/instruments/{instrument_id}/bars")
def bars(instrument_id: str, interval: str = "1d", limit: int = Query(500, le=2000)):
    svc = _services()
    if interval not in ("1m", "5m", "1d"):
        raise HTTPException(400, "interval must be 1m, 5m or 1d")
    rows = svc.store.query_bars(
        """SELECT * FROM price_bars WHERE instrument_id = ? AND interval = ?
           ORDER BY bar_start DESC LIMIT ?""",
        [instrument_id, interval, limit],
    )
    return {
        "instrument_id": instrument_id,
        "interval": interval,
        "bars": [_bar_dict(r) for r in reversed(rows)],
    }


# -- jobs ----------------------------------------------------------------------
class CollectionRequest(BaseModel):
    day: str | None = None  # YYYY-MM-DD; default: today (KST)
    provider: str | None = None


class BacktestRequest(BaseModel):
    strategy_id: str
    instrument_id: str
    start: str  # YYYY-MM-DD
    end: str
    fee_rate: float = 0.00015
    slippage_bp: float = 5.0
    seed: int = 42


class EvaluateRequest(BaseModel):
    strategy_id: str
    instrument_id: str
    interval: str = "1d"
    decision_at: str | None = None  # ISO datetime; default: latest available bar
    dataset_id: str = "adhoc"


@router.post("/jobs/collection")
def submit_collection(req: CollectionRequest):
    svc = _services()
    day = req.day or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        raise HTTPException(400, "day must be YYYY-MM-DD")
    job = svc.jobs.submit(
        "collection",
        req.provider or svc.settings.default_provider,
        day,
        svc.job_collect,
        day,
        req.provider,
    )
    return job


@router.post("/jobs/backtest")
def submit_backtest(req: BacktestRequest):
    svc = _services()
    if req.strategy_id not in ("momentum", "mean_reversion"):
        raise HTTPException(400, "unknown strategy_id")
    dataset_id = f"mock-{req.start}..{req.end}"
    job = svc.jobs.submit(
        "backtest",
        f"{req.strategy_id}:{req.instrument_id}",
        f"{req.start}..{req.end}",
        svc.job_backtest,
        req.strategy_id,
        req.instrument_id,
        req.start,
        req.end,
        req.fee_rate,
        req.slippage_bp,
        req.seed,
        dataset_id,
    )
    return job


@router.post("/jobs/evaluate")
def submit_evaluate(req: EvaluateRequest):
    svc = _services()
    if req.strategy_id not in ("momentum", "mean_reversion"):
        raise HTTPException(400, "unknown strategy_id")
    if req.interval not in ("1m", "5m", "1d"):
        raise HTTPException(400, "interval must be 1m, 5m or 1d")
    decision_at = req.decision_at
    if decision_at is None:
        rows = svc.store.query_bars(
            "SELECT MAX(available_ts) FROM price_bars WHERE instrument_id = ? AND interval = ?",
            [req.instrument_id, req.interval],
        )
        latest = rows[0][0]
        if latest is None:
            raise HTTPException(404, "no bars ingested for this instrument/interval yet")
        decision_at = str(latest)
    job = svc.jobs.submit(
        "evaluate",
        req.strategy_id,
        f"{req.instrument_id}:{req.interval}:{decision_at}",
        svc.job_evaluate,
        req.strategy_id,
        req.interval,
        decision_at,
        req.dataset_id,
    )
    return job


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    svc = _services()
    job = svc.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    return job


@router.get("/jobs")
def list_jobs(limit: int = Query(50, le=200)):
    return _services().jobs.list_jobs(limit)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    svc = _services()
    if svc.jobs.get(job_id) is None:
        raise HTTPException(404, "job not found")
    return {"job_id": job_id, "cancel_requested": svc.jobs.cancel(job_id)}


# -- strategies ------------------------------------------------------------------
@router.get("/strategies")
def strategies():
    return _services().strategies()


@router.get("/ranking")
def ranking(strategy_id: str = "momentum", decision_at: str | None = None):
    svc = _services()
    sql = """SELECT instrument_id, signal, score, rationale, decision_at, dataset_id
             FROM signals WHERE strategy_id = ?"""
    params: list = [strategy_id]
    if decision_at:
        sql += " AND decision_at = ?"
        params.append(decision_at)
    else:
        sql += """ AND decision_at = (SELECT MAX(decision_at) FROM signals WHERE strategy_id = ?)"""
        params.append(strategy_id)
    sql += " ORDER BY score DESC"
    rows = svc.store.query_bars(sql, params)
    return [
        {
            "rank": i + 1,
            "instrument_id": r[0],
            "signal": r[1],
            "score": round(r[2], 2),
            "rationale": r[3],
            "decision_at": str(r[4]),
            "dataset_id": r[5],
        }
        for i, r in enumerate(rows)
    ]


# -- datasets ----------------------------------------------------------------------
@router.get("/coverage")
def coverage():
    svc = _services()
    rows = svc.store.query_bars(
        """SELECT instrument_id, interval, COUNT(*), MIN(bar_start), MAX(bar_start)
           FROM price_bars GROUP BY instrument_id, interval ORDER BY instrument_id, interval"""
    )
    return [
        {
            "instrument_id": r[0],
            "interval": r[1],
            "bars": r[2],
            "first_bar": str(r[3]),
            "last_bar": str(r[4]),
        }
        for r in rows
    ]


@router.get("/datasets")
def datasets():
    svc = _services()
    rows = svc.store.meta_query(
        "SELECT dataset_id, kind, file_path, sha256, row_count, code_version, seed, created_at "
        "FROM datasets ORDER BY created_at DESC"
    )
    return [dict(r) for r in rows]


@router.get("/datasets/{dataset_id}")
def dataset(dataset_id: str):
    svc = _services()
    rows = svc.store.meta_query("SELECT * FROM datasets WHERE dataset_id = ?", (dataset_id,))
    if not rows:
        raise HTTPException(404, "dataset not found")
    return dict(rows[0])


# -- quality & events ---------------------------------------------------------------
@router.get("/quality-issues")
def quality_issues(limit: int = Query(50, le=200)):
    svc = _services()
    rows = svc.store.meta_query(
        "SELECT * FROM quality_issues ORDER BY created_at DESC LIMIT ?", (limit,)
    )
    return [dict(r) for r in rows]


@router.get("/events")
def events(limit: int = Query(50, le=200)):
    svc = _services()
    rows = svc.store.meta_query(
        "SELECT event_id, event_type, payload_json, created_at FROM events "
        "ORDER BY event_id DESC LIMIT ?",
        (limit,),
    )
    return [dict(r) for r in rows]
