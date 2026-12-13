"""REST API (API_SPEC.md). All responses carry ``data_kind`` / ``dataset_id``
so the UI always shows Mock vs Live and the data vintage. No endpoint
returns a score as a profit probability.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel

from .. import __version__

router = APIRouter(prefix="/api/v1")


def _check_strategy(strategy_id: str) -> None:
    from ..engines.strategies import STRATEGIES
    from ..engines.strategy_library import LIBRARY

    if strategy_id not in STRATEGIES and strategy_id not in LIBRARY:
        raise HTTPException(400, "unknown strategy_id")


def _services():
    from ..main import get_services

    return get_services()


_BAR_COLS = (
    "instrument_id, open, high, low, close, volume, amount, interval, "
    "bar_start, available_ts, provider, revision, dataset_id"
)


def _bar_dict(row) -> dict:
    return {
        "instrument_id": row[0],
        "open": float(row[1]),
        "high": float(row[2]),
        "low": float(row[3]),
        "close": float(row[4]),
        "volume": int(row[5]),
        "amount": float(row[6]) if row[6] is not None else None,
        "interval": row[7],
        "bar_start": str(row[8]),
        "available_ts": str(row[9]) if row[9] is not None else None,
        "provider": row[10],
        "revision": row[11],
        "dataset_id": row[12],
        "data_kind": "mock" if row[10] == "mock" else "live",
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
    active = svc.settings_service.active_provider()
    return {
        "status": "ok" if duck_ok and meta_ok else "degraded",
        "version": __version__,
        "active_provider": active,
        "data_kind": "mock" if active == "mock" else "live",
        "auth_required": svc.settings_service.auth_required(),
        "started_at": svc.started_at.isoformat(),
        "dependencies": {"duckdb": duck_ok, "sqlite": meta_ok},
        "providers": svc.provider_status(),
    }


# -- instruments & bars --------------------------------------------------------
@router.get("/instruments")
def instruments(provider: str | None = None):
    """Instrument master: configured provider's universe merged with stored
    rows (F04 — core never hardcodes a universe)."""
    svc = _services()
    merged = {r["instrument_id"]: r for r in svc.store.list_instruments()}
    for inst in svc.universe(provider):
        merged[inst.instrument_id] = {
            "instrument_id": inst.instrument_id,
            "isin": inst.isin,
            "ticker": inst.ticker,
            "name": inst.name,
            "exchange": inst.exchange,
            "market": inst.market,
            "sector": inst.sector,
        }
    return [merged[k] for k in sorted(merged)]


@router.get("/instruments/{instrument_id}/bars")
def bars(
    instrument_id: str,
    interval: str = "1d",
    limit: int = Query(500, le=2000),
    provider: str | None = None,
    dataset_id: str | None = None,
):
    """Latest-revision bars, isolated by provider/dataset when given (F06)."""
    svc = _services()
    if interval not in ("1m", "5m", "1d", "1w"):
        raise HTTPException(400, "interval must be 1m, 5m, 1d or 1w")
    df = svc.data_engine.latest_bars(
        instrument_id, interval, limit, provider=provider, dataset_id=dataset_id
    )
    rows = (
        df[[c.strip() for c in _BAR_COLS.split(",")]].itertuples(index=False, name=None)
        if len(df)
        else []
    )
    return {
        "instrument_id": instrument_id,
        "interval": interval,
        "provider": provider,
        "dataset_id": dataset_id,
        "bars": [_bar_dict(r) for r in rows],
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
    dataset_id: str | None = None  # fixed dataset; default mock-{start}..{end}
    initial_capital: float = 10_000_000.0
    params: dict | None = None
    policy: str = "swing"  # intraday | swing (F08)


class EvaluateRequest(BaseModel):
    strategy_id: str
    instrument_id: str
    interval: str = "1d"
    decision_at: str | None = None  # ISO datetime; default: latest available bar
    dataset_id: str = "adhoc"
    provider: str | None = None
    policy: str | None = None


@router.post("/jobs/collection")
def submit_collection(req: CollectionRequest):
    svc = _services()
    day = req.day or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        raise HTTPException(400, "day must be YYYY-MM-DD")
    _check_enabled(svc, _check_provider(req.provider or svc.settings_service.active_provider()))
    job = svc.jobs.submit(
        "collection",
        req.provider or svc.settings_service.active_provider(),
        day,
        svc.job_collect,
        day,
        req.provider,
    )
    return job


@router.post("/jobs/backtest")
def submit_backtest(req: BacktestRequest):
    svc = _services()
    _check_strategy(req.strategy_id)
    if req.policy not in ("intraday", "swing"):
        raise HTTPException(400, "policy must be intraday or swing")
    dataset_id = req.dataset_id or f"mock-{req.start}..{req.end}"
    identity_window = (
        f"{req.start}..{req.end}|{dataset_id}|{req.policy}|"
        f"{req.initial_capital}|{req.fee_rate}|{req.slippage_bp}|{req.seed}|{req.params}"
    )
    job = svc.jobs.submit(
        "backtest",
        f"{req.strategy_id}:{req.instrument_id}",
        identity_window,
        svc.job_backtest,
        req.strategy_id,
        req.instrument_id,
        req.start,
        req.end,
        req.fee_rate,
        req.slippage_bp,
        req.seed,
        dataset_id,
        req.initial_capital,
        req.params,
        req.policy,
    )
    return job


@router.post("/jobs/evaluate")
def submit_evaluate(req: EvaluateRequest):
    svc = _services()
    _check_strategy(req.strategy_id)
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
        req.provider or svc.settings_service.active_provider(),
        req.policy,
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


# -- Stage 03 research (indicators / regime) -------------------------------------
@router.get("/instruments/{instrument_id}/indicators")
def instrument_indicators(
    instrument_id: str,
    interval: str = "1d",
    provider: str | None = None,
    limit: int = Query(300, le=2000),
):
    """Latest Feature Engine indicator values (None = warm-up unavailable)."""
    from datetime import UTC, datetime

    from ..engines.indicators import INDICATOR_SPECS, compute_indicators

    svc = _services()
    provider_name = provider or svc.settings_service.active_provider()
    bars = svc.data_engine.bars_as_of(
        instrument_id, interval, datetime.now(UTC), limit=limit, provider=provider_name
    )
    aux = svc._strategy_aux(instrument_id, interval, datetime.now(UTC), provider_name)
    values = compute_indicators(
        bars,
        benchmark_bars=aux["benchmark_bars"],
        periods_per_year=252 if interval == "1d" else 252 * 78,
    )
    return {
        "instrument_id": instrument_id,
        "interval": interval,
        "provider": provider_name,
        "data_kind": "mock" if provider_name == "mock" else "live",
        "bars_used": len(bars),
        "indicators": values,
        "specs": {
            k: {"definition": v["definition"], "warmup": v["warmup"]}
            for k, v in INDICATOR_SPECS.items()
        },
    }


@router.get("/market/regime")
def market_regime(
    instrument_id: str = "005930",
    interval: str = "1d",
    provider: str | None = None,
    limit: int = Query(400, le=2000),
):
    """Market Regime classification (point-in-time, deterministic rules)."""
    from datetime import UTC, datetime

    from ..engines.regime import classify_regime

    svc = _services()
    provider_name = provider or svc.settings_service.active_provider()
    bars = svc.data_engine.bars_as_of(
        instrument_id, interval, datetime.now(UTC), limit=limit, provider=provider_name
    )
    result = classify_regime(bars)
    return {
        "instrument_id": instrument_id,
        "interval": interval,
        "provider": provider_name,
        "data_kind": "mock" if provider_name == "mock" else "live",
        **result.to_dict(),
    }


@router.get("/ranking")
def ranking(
    strategy_id: str = "momentum",
    decision_at: str | None = None,
    dataset_id: str | None = None,
    policy: str | None = None,
):
    svc = _services()
    sql = """SELECT instrument_id, signal, score, rationale, decision_at, dataset_id, policy
             FROM signals WHERE strategy_id = ?"""
    params: list = [strategy_id]
    if dataset_id:
        sql += " AND dataset_id = ?"
        params.append(dataset_id)
    if policy:
        sql += " AND policy = ?"
        params.append(policy)
    if decision_at:
        sql += " AND decision_at = ?"
        params.append(decision_at)
    else:
        sub_sql = "SELECT MAX(decision_at) FROM signals WHERE strategy_id = ?"
        sub_params: list = [strategy_id]
        if dataset_id:
            sub_sql += " AND dataset_id = ?"
            sub_params.append(dataset_id)
        if policy:
            sub_sql += " AND policy = ?"
            sub_params.append(policy)
        sql += f" AND decision_at = ({sub_sql})"
        params.extend(sub_params)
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
            "policy": r[6],
        }
        for i, r in enumerate(rows)
    ]


# -- datasets ----------------------------------------------------------------------
@router.get("/coverage")
def coverage(provider: str | None = None, dataset_id: str | None = None):
    svc = _services()
    clauses, params = [], []
    if provider:
        clauses.append("provider = ?")
        params.append(provider)
    if dataset_id:
        clauses.append("dataset_id = ?")
        params.append(dataset_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = svc.store.query_bars(
        f"""SELECT instrument_id, interval, provider, dataset_id, COUNT(*),
                   MIN(bar_start), MAX(bar_start)
            FROM price_bars{where}
            GROUP BY instrument_id, interval, provider, dataset_id
            ORDER BY instrument_id, interval, provider, dataset_id""",
        params,
    )
    return [
        {
            "instrument_id": r[0],
            "interval": r[1],
            "provider": r[2],
            "dataset_id": r[3],
            "bars": r[4],
            "first_bar": str(r[5]),
            "last_bar": str(r[6]),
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


# -- Stage 02 data platform -----------------------------------------------------
_PROVIDERS = ("mock", "kis", "kiwoom", "krx", "dart")


def _check_provider(name: str | None) -> str:
    name = name or "mock"
    if name not in _PROVIDERS:
        raise HTTPException(400, f"unknown provider: {name}")
    return name


def _check_enabled(svc, name: str) -> str:
    """Stage 06: a provider disabled in Settings cannot collect."""
    if not svc.settings_service.is_enabled(name):
        raise HTTPException(400, f"provider {name} is disabled in Settings")
    return name


@router.get("/providers")
def providers():
    """Capability matrix + health per provider (Mock/Live labelled)."""
    return _services().provider_status()


class BackfillRequest(BaseModel):
    provider: str = "mock"
    start: str
    end: str
    dataset_id: str | None = None
    intervals: list[str] = ["1d"]
    instrument_ids: list[str] | None = None


@router.post("/jobs/backfill")
def submit_backfill(req: BackfillRequest):
    svc = _services()
    provider = _check_enabled(svc, _check_provider(req.provider))
    for value in (req.start, req.end):
        try:
            date.fromisoformat(value)
        except ValueError:
            raise HTTPException(400, "start/end must be YYYY-MM-DD") from None
    dataset_id = req.dataset_id or f"{provider}-backfill-{req.start}..{req.end}"
    return svc.jobs.submit(
        "backfill",
        provider,
        f"{req.start}..{req.end}|{dataset_id}",
        svc.job_backfill,
        provider,
        req.start,
        req.end,
        dataset_id,
        tuple(req.intervals),
        req.instrument_ids,
    )


class IncrementalRequest(BaseModel):
    provider: str = "mock"
    dataset_id: str | None = None
    intervals: list[str] = ["1d"]
    instrument_ids: list[str] | None = None


@router.post("/jobs/incremental")
def submit_incremental(req: IncrementalRequest):
    svc = _services()
    provider = _check_enabled(svc, _check_provider(req.provider))
    dataset_id = req.dataset_id or f"{provider}-incremental"
    return svc.jobs.submit(
        "incremental_collection",
        provider,
        dataset_id,
        svc.job_incremental,
        provider,
        dataset_id,
        tuple(req.intervals),
        req.instrument_ids,
    )


class MasterRequest(BaseModel):
    provider: str = "mock"
    dataset_id: str | None = None


@router.post("/jobs/collect-master")
def submit_master(req: MasterRequest):
    svc = _services()
    provider = _check_enabled(svc, _check_provider(req.provider))
    dataset_id = req.dataset_id or f"{provider}-master"
    return svc.jobs.submit(
        "collect_master",
        provider,
        dataset_id,
        svc.job_collect_master,
        provider,
        dataset_id,
    )


class AuxRequest(BaseModel):
    provider: str = "mock"
    start: str
    end: str
    dataset_id: str | None = None
    instrument_ids: list[str] | None = None


@router.post("/jobs/collect-aux")
def submit_aux(req: AuxRequest):
    svc = _services()
    provider = _check_enabled(svc, _check_provider(req.provider))
    dataset_id = req.dataset_id or f"{provider}-aux-{req.start}..{req.end}"
    return svc.jobs.submit(
        "collect_aux",
        provider,
        f"{req.start}..{req.end}|{dataset_id}",
        svc.job_collect_aux,
        provider,
        req.start,
        req.end,
        dataset_id,
        req.instrument_ids,
    )


class RetentionRequest(BaseModel):
    dry_run: bool = True


@router.post("/jobs/retention")
def submit_retention(req: RetentionRequest):
    svc = _services()
    return svc.jobs.submit(
        "retention",
        "data",
        f"dry_run={req.dry_run}",
        svc.job_retention,
        req.dry_run,
    )


class SnapshotRequest(BaseModel):
    dataset_id: str
    provider: str = "mock"


@router.post("/jobs/snapshot")
def submit_snapshot(req: SnapshotRequest):
    svc = _services()
    provider = _check_provider(req.provider)  # local snapshot; no provider call
    return svc.jobs.submit(
        "snapshot",
        provider,
        req.dataset_id,
        svc.job_snapshot,
        req.dataset_id,
        provider,
    )


@router.get("/datasets/{dataset_id}/verify")
def verify_dataset(dataset_id: str):
    svc = _services()
    return {"dataset_id": dataset_id, "sha256_ok": svc.data_engine.verify_dataset(dataset_id)}


@router.get("/collection-runs")
def collection_runs(limit: int = Query(50, le=200)):
    return _services().collection.list_runs(limit)


@router.get("/quality-report")
def quality_report():
    return _services().collection.quality_report()


@router.get("/instruments/{instrument_id}/history")
def instrument_history(instrument_id: str):
    svc = _services()
    rows = svc.store.query_bars(
        """SELECT instrument_id, isin, event_type, effective_date, market_from,
                  market_to, provider, detail FROM instrument_history
           WHERE instrument_id = ? ORDER BY effective_date""",
        [instrument_id],
    )
    keys = (
        "instrument_id",
        "isin",
        "event_type",
        "effective_date",
        "market_from",
        "market_to",
        "provider",
        "detail",
    )
    return [
        {
            **dict(zip(keys, r, strict=True)),
            "effective_date": str(r[3]),
            "data_kind": "mock" if r[6] == "mock" else "live",
        }
        for r in rows
    ]


@router.get("/indices/{index_code}/bars")
def index_bars(
    index_code: str,
    limit: int = Query(500, le=2000),
    provider: str | None = None,
    dataset_id: str | None = None,
):
    svc = _services()
    clauses, params = ["index_code = ?"], [index_code]
    if provider:
        clauses.append("provider = ?")
        params.append(provider)
    if dataset_id:
        clauses.append("dataset_id = ?")
        params.append(dataset_id)
    rows = svc.store.query_bars(
        f"""SELECT index_code, open, high, low, close, volume, amount, interval,
                   bar_start, available_ts, provider, revision, dataset_id
            FROM index_bars WHERE {" AND ".join(clauses)}
            ORDER BY bar_start DESC LIMIT ?""",
        [*params, limit],
    )
    return {"index_code": index_code, "bars": [_bar_dict(r) for r in reversed(rows)]}


@router.get("/instruments/{instrument_id}/investor-flow")
def investor_flow(instrument_id: str, limit: int = Query(200, le=1000)):
    svc = _services()
    rows = svc.store.query_bars(
        """SELECT instrument_id, day, investor_class, net_buy_amount,
                  net_buy_volume, provider, available_ts, revision, dataset_id
           FROM investor_flows WHERE instrument_id = ?
           ORDER BY day DESC, investor_class LIMIT ?""",
        [instrument_id, limit],
    )
    return [
        {
            "instrument_id": r[0],
            "day": str(r[1]),
            "investor_class": r[2],
            "net_buy_amount": float(r[3]) if r[3] is not None else None,
            "net_buy_volume": r[4],
            "provider": r[5],
            "available_ts": str(r[6]) if r[6] else None,
            "revision": r[7],
            "dataset_id": r[8],
            "data_kind": "mock" if r[5] == "mock" else "live",
        }
        for r in rows
    ]


@router.get("/instruments/{instrument_id}/financials")
def financials(instrument_id: str, limit: int = Query(500, le=2000)):
    svc = _services()
    rows = svc.store.query_bars(
        """SELECT instrument_id, corp_code, fiscal_year, report_code, statement,
                  account_id, account_name, amount, currency, period_end,
                  available_ts, provider, fs_div, revision, dataset_id
           FROM financial_statements WHERE instrument_id = ?
           ORDER BY fiscal_year DESC, report_code, statement, account_id LIMIT ?""",
        [instrument_id, limit],
    )
    keys = (
        "instrument_id",
        "corp_code",
        "fiscal_year",
        "report_code",
        "statement",
        "account_id",
        "account_name",
        "amount",
        "currency",
        "period_end",
        "available_ts",
        "provider",
        "fs_div",
        "revision",
        "dataset_id",
    )
    out = []
    for r in rows:
        d = dict(zip(keys, r, strict=True))
        d["amount"] = float(d["amount"]) if d["amount"] is not None else None
        d["period_end"] = str(d["period_end"])
        d["available_ts"] = str(d["available_ts"]) if d["available_ts"] else None
        d["data_kind"] = "mock" if d["provider"] == "mock" else "live"
        out.append(d)
    return out


@router.get("/disclosures")
def disclosures(instrument_id: str | None = None, limit: int = Query(100, le=500)):
    svc = _services()
    where, params = ("", [])
    if instrument_id:
        where, params = " WHERE instrument_id = ?", [instrument_id]
    rows = svc.store.query_bars(
        f"""SELECT instrument_id, corp_code, receipt_no, report_name, receipt_date,
                   filer, provider, available_ts, dataset_id
            FROM disclosures{where} ORDER BY receipt_date DESC LIMIT ?""",
        [*params, limit],
    )
    return [
        {
            "instrument_id": r[0],
            "corp_code": r[1],
            "receipt_no": r[2],
            "report_name": r[3],
            "receipt_date": str(r[4]),
            "filer": r[5],
            "provider": r[6],
            "available_ts": str(r[7]) if r[7] else None,
            "dataset_id": r[8],
            "data_kind": "mock" if r[6] == "mock" else "live",
        }
        for r in rows
    ]


@router.get("/corporate-actions")
def corporate_actions(instrument_id: str | None = None, limit: int = Query(100, le=500)):
    svc = _services()
    where, params = ("", [])
    if instrument_id:
        where, params = " WHERE instrument_id = ?", [instrument_id]
    rows = svc.store.query_bars(
        f"""SELECT instrument_id, action_type, effective_date, provider, ratio,
                   cash_amount, detail, available_ts, dataset_id
            FROM corporate_actions{where} ORDER BY effective_date DESC LIMIT ?""",
        [*params, limit],
    )
    return [
        {
            "instrument_id": r[0],
            "action_type": r[1],
            "effective_date": str(r[2]),
            "provider": r[3],
            "ratio": r[4],
            "cash_amount": float(r[5]) if r[5] is not None else None,
            "detail": r[6],
            "available_ts": str(r[7]) if r[7] else None,
            "dataset_id": r[8],
            "data_kind": "mock" if r[3] == "mock" else "live",
        }
        for r in rows
    ]


# -- Stage 04 alpha engine -------------------------------------------------------


class AlphaTrainRequest(BaseModel):
    provider: str = "mock"
    interval: str = "1d"
    horizon: int = 5
    target_pct: float = 0.03
    stop_pct: float = 0.02
    strategy_id: str | None = None
    dataset_id: str | None = None


@router.post("/jobs/alpha-train")
def submit_alpha_train(req: AlphaTrainRequest):
    """Train + validate alpha baselines; registers model versions.

    Mock-trained models are labelled mock end-to-end; predictive power
    stays UNVERIFIED until Live Integration.
    """
    svc = _services()
    provider = _check_enabled(svc, _check_provider(req.provider))
    window = f"{req.interval}|h{req.horizon}|{req.strategy_id or '-'}"
    return svc.jobs.submit(
        "alpha_train",
        provider,
        window,
        svc.job_alpha_train,
        provider,
        req.interval,
        req.horizon,
        req.target_pct,
        req.stop_pct,
        req.strategy_id,
        req.dataset_id,
    )


@router.get("/alpha/models")
def alpha_models():
    """Registered alpha model versions with holdout metrics + identity."""
    return _services().alpha.list_models()


@router.get("/alpha/models/{model_id}")
def alpha_model(model_id: str):
    """One model version: metrics, calibration curve, provenance."""
    model = _services().alpha.get_model(model_id)
    if model is None:
        raise HTTPException(status_code=404, detail=f"unknown alpha model: {model_id}")
    return model


@router.get("/alpha/ranking")
def alpha_ranking(
    model_id: str | None = None,
    provider: str | None = None,
    interval: str = "1d",
    strategy_id: str | None = None,
):
    """Alpha ranking over latest strategy signals.

    Score, calibrated profit/target-hit probabilities, expected
    avg profit/loss, cost, net expected return, risk, and abstention
    are separate fields; probabilities are null without calibration.
    """
    svc = _services()
    provider_name = provider or svc.settings_service.active_provider()
    chosen = model_id or svc.alpha.recommended_model_id(provider_name, interval)
    if not chosen:
        return {
            "model_id": None,
            "provider": provider_name,
            "data_kind": "mock" if provider_name == "mock" else "live",
            "interval": interval,
            "candidates": [],
            "note": "no recommended alpha model; train via POST /jobs/alpha-train",
        }
    try:
        return svc.alpha.predict_ranking(chosen, strategy_id=strategy_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# -- Stage 05 portfolio backtest & paper trading (B0.5) -------------------------
class PortfolioBacktestRequest(BaseModel):
    strategy_id: str
    instrument_ids: list[str]
    start: str  # YYYY-MM-DD
    end: str
    dataset_id: str | None = None  # fixed dataset; default mock-{start}..{end}
    policy: str = "swing"  # intraday | swing
    initial_capital: float = 10_000_000.0
    allocation: str = "equal"  # equal | score_weighted
    max_positions: int = 5
    max_exposure_pct: float = 1.0
    max_position_pct: float = 0.4
    target_pct: float | None = None
    stop_pct: float | None = None
    order_ttl_bars: int = 1
    seed: int = 42
    params: dict | None = None
    cost: dict | None = None  # commission_rate/sell_tax_rate/slippage_bp/...


class BacktestCompareRequest(PortfolioBacktestRequest):
    strategy_ids: list[str]
    strategy_id: str = ""  # unused; kept for shape compatibility


def _portfolio_config_dict(req: PortfolioBacktestRequest) -> dict:
    return {
        "initial_capital": req.initial_capital,
        "allocation": req.allocation,
        "max_positions": req.max_positions,
        "max_exposure_pct": req.max_exposure_pct,
        "max_position_pct": req.max_position_pct,
        "target_pct": req.target_pct,
        "stop_pct": req.stop_pct,
        "order_ttl_bars": req.order_ttl_bars,
        "seed": req.seed,
        "params": req.params or {},
        "cost": req.cost,
    }


@router.post("/jobs/portfolio-backtest")
def submit_portfolio_backtest(req: PortfolioBacktestRequest):
    """Multi-instrument portfolio backtest on a fixed dataset.

    Costs (commission/sell tax/slippage), partial fills, latency,
    halt, gap, corporate actions, exposure/position caps, and
    conservative same-bar barrier handling are in the engine; mock
    results are labelled and never real performance.
    """
    svc = _services()
    _check_strategy(req.strategy_id)
    if req.policy not in ("intraday", "swing"):
        raise HTTPException(400, "policy must be intraday or swing")
    if not req.instrument_ids:
        raise HTTPException(400, "instrument_ids must not be empty")
    dataset_id = req.dataset_id or f"mock-{req.start}..{req.end}"
    cfg = _portfolio_config_dict(req)
    identity = f"{req.start}..{req.end}|{dataset_id}|{req.policy}|{cfg}"
    return svc.jobs.submit(
        "portfolio_backtest",
        f"{req.strategy_id}:{','.join(sorted(req.instrument_ids))}",
        identity,
        svc.job_portfolio_backtest,
        req.strategy_id,
        req.instrument_ids,
        req.start,
        req.end,
        dataset_id,
        req.policy,
        cfg,
    )


@router.post("/jobs/backtest-compare")
def submit_backtest_compare(req: BacktestCompareRequest):
    """Strategy comparison on the identical fixed dataset + config."""
    svc = _services()
    if not req.strategy_ids:
        raise HTTPException(400, "strategy_ids must not be empty")
    for sid in req.strategy_ids:
        _check_strategy(sid)
    if req.policy not in ("intraday", "swing"):
        raise HTTPException(400, "policy must be intraday or swing")
    dataset_id = req.dataset_id or f"mock-{req.start}..{req.end}"
    cfg = _portfolio_config_dict(req)
    identity = f"{req.start}..{req.end}|{dataset_id}|{req.policy}|{cfg}"
    return svc.jobs.submit(
        "backtest_compare",
        ",".join(req.strategy_ids),
        identity,
        svc.job_backtest_compare,
        req.strategy_ids,
        req.instrument_ids,
        req.start,
        req.end,
        dataset_id,
        req.policy,
        cfg,
    )


@router.get("/backtests")
def list_backtests(limit: int = Query(50, le=200)):
    """Persisted backtest runs (single + portfolio) with identity."""
    return _services().list_backtest_runs(limit)


@router.get("/backtests/{run_id}")
def get_backtest(run_id: str):
    run = _services().get_backtest_run(run_id)
    if run is None:
        raise HTTPException(404, "backtest run not found")
    return run


class PaperAccountRequest(BaseModel):
    name: str
    provider: str = "mock"
    initial_cash: float = 10_000_000.0
    max_position_pct: float = 0.4
    max_exposure_pct: float = 1.0
    cost: dict | None = None


class PaperOrderRequest(BaseModel):
    instrument_id: str
    side: str  # BUY | SELL
    quantity: int


class PaperAutoTradeRequest(BaseModel):
    enabled: bool


def _paper_error(exc: ValueError) -> HTTPException:
    return HTTPException(400, str(exc))


@router.post("/paper/accounts")
def create_paper_account(req: PaperAccountRequest):
    """Create a virtual paper account. Paper only — no real order
    API exists in this system."""
    from ..engines.execution import CostModel

    svc = _services()
    provider = _check_enabled(svc, _check_provider(req.provider))
    try:
        return svc.paper.create_account(
            req.name,
            provider=provider,
            initial_cash=req.initial_cash,
            max_position_pct=req.max_position_pct,
            max_exposure_pct=req.max_exposure_pct,
            cost=CostModel.from_dict(req.cost),
        )
    except ValueError as exc:
        raise _paper_error(exc) from exc


@router.get("/paper/accounts")
def list_paper_accounts():
    return _services().paper.list_accounts()


@router.get("/paper/accounts/{account_id}")
def get_paper_account(account_id: str):
    account = _services().paper.get_account(account_id)
    if account is None:
        raise HTTPException(404, "paper account not found")
    return account


@router.delete("/paper/accounts/{account_id}")
def delete_paper_account(account_id: str):
    if not _services().paper.delete_account(account_id):
        raise HTTPException(404, "paper account not found")
    return {"account_id": account_id, "deleted": True}


@router.post("/paper/accounts/{account_id}/orders")
def place_paper_order(account_id: str, req: PaperOrderRequest):
    try:
        return _services().paper.place_order(account_id, req.instrument_id, req.side, req.quantity)
    except ValueError as exc:
        raise _paper_error(exc) from exc


@router.get("/paper/accounts/{account_id}/orders")
def list_paper_orders(account_id: str, limit: int = Query(100, le=500)):
    return _services().paper.list_orders(account_id, limit)


@router.post("/paper/accounts/{account_id}/orders/{order_id}/cancel")
def cancel_paper_order(account_id: str, order_id: str):
    try:
        return _services().paper.cancel_order(account_id, order_id)
    except ValueError as exc:
        raise _paper_error(exc) from exc


@router.get("/paper/accounts/{account_id}/fills")
def list_paper_fills(account_id: str, limit: int = Query(200, le=1000)):
    return _services().paper.list_fills(account_id, limit)


@router.get("/paper/accounts/{account_id}/valuations")
def list_paper_valuations(account_id: str, limit: int = Query(200, le=1000)):
    return _services().paper.valuations(account_id, limit)


@router.post("/paper/accounts/{account_id}/process")
def process_paper_account(account_id: str, interval: str = "1d"):
    """Fill pending orders against latest stored bars + valuation."""
    try:
        return _services().paper.process_latest_bars(account_id, interval)
    except ValueError as exc:
        raise _paper_error(exc) from exc


@router.post("/paper/accounts/{account_id}/emergency-stop")
def paper_emergency_stop(account_id: str):
    try:
        return _services().paper.emergency_stop(account_id)
    except ValueError as exc:
        raise _paper_error(exc) from exc


@router.post("/paper/accounts/{account_id}/resume")
def paper_resume(account_id: str):
    try:
        return _services().paper.resume(account_id)
    except ValueError as exc:
        raise _paper_error(exc) from exc


@router.post("/paper/accounts/{account_id}/auto-trade")
def paper_auto_trade(account_id: str, req: PaperAutoTradeRequest):
    """Explicit opt-in: only then may alpha candidates create paper
    orders (abstention always respected)."""
    try:
        return _services().paper.set_auto_trade(account_id, req.enabled)
    except ValueError as exc:
        raise _paper_error(exc) from exc


# -- Stage 06 workbench: settings, auth, overview, research, schedules --------


def _authenticated(request: Request) -> bool:
    svc = _services()
    if not svc.settings_service.auth_required():
        return True
    token = request.cookies.get("msp_session")
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:]
    return svc.settings_service.sessions.verify(token)


@router.get("/auth/status")
def auth_status(request: Request):
    svc = _services()
    return {
        "auth_required": svc.settings_service.auth_required(),
        "authenticated": _authenticated(request),
    }


class LoginRequest(BaseModel):
    password: str


# Login throttling: per-client failed-attempt window (independent QA P2-4).
_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_MAX_FAILURES = 10
_LOGIN_WINDOW_S = 300.0


@router.post("/auth/login")
def auth_login(req: LoginRequest, request: Request, response: Response):
    import time

    svc = _services()
    if not svc.settings_service.auth_required():
        return {"authenticated": True, "auth_required": False}
    client = request.client.host if request.client else "unknown"
    now = time.monotonic()
    failures = [ts for ts in _LOGIN_FAILURES.get(client, []) if now - ts < _LOGIN_WINDOW_S]
    if len(failures) >= _LOGIN_MAX_FAILURES:
        raise HTTPException(429, "too many login attempts; try again later")
    if not svc.settings_service.check_password(req.password):
        failures.append(now)
        _LOGIN_FAILURES[client] = failures
        raise HTTPException(401, "invalid admin password")
    _LOGIN_FAILURES.pop(client, None)
    token = svc.settings_service.sessions.issue()
    secure = bool(getattr(svc.settings, "cookie_secure", False)) or (
        request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        "msp_session",
        token,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
        max_age=12 * 3600,
    )
    return {"authenticated": True, "auth_required": True}


@router.post("/auth/logout")
def auth_logout(response: Response):
    response.delete_cookie("msp_session", path="/")
    return {"authenticated": False}


@router.get("/settings")
def get_settings(request: Request):
    """Provider/settings view. Masked credentials only; no network."""
    return _services().settings_service.settings_view(_authenticated(request))


class ProviderUpdateRequest(BaseModel):
    enabled: bool | None = None
    paper_mode: bool | None = None
    rate_limit_rps: float | None = None
    clear_rate_limit: bool = False


@router.put("/settings/providers/{name}")
def update_provider_settings(name: str, req: ProviderUpdateRequest):
    svc = _services()
    _check_provider(name)
    try:
        return svc.settings_service.update_provider(
            name,
            enabled=req.enabled,
            paper_mode=req.paper_mode,
            rate_limit_rps=req.rate_limit_rps,
            clear_rate_limit=req.clear_rate_limit,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class CredentialsRequest(BaseModel):
    fields: dict[str, str]


@router.put("/settings/providers/{name}/credentials")
def set_provider_credentials(name: str, req: CredentialsRequest):
    """Store credentials in the server-side encrypted vault.

    Values are never echoed back (masked hints only), never logged.
    Empty string deletes that field.
    """
    svc = _services()
    _check_provider(name)
    try:
        return svc.settings_service.set_credentials(name, req.fields)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/settings/providers/{name}/credentials")
def delete_provider_credentials(name: str):
    svc = _services()
    _check_provider(name)
    return svc.settings_service.delete_credentials(name)


@router.post("/settings/providers/{name}/test")
def test_provider_connection(name: str):
    """Explicit connection test — the only external auth call path."""
    svc = _services()
    _check_provider(name)
    return svc.settings_service.test_connection(name)


class ActiveProviderRequest(BaseModel):
    provider: str


@router.put("/settings/active-provider")
def set_active_provider(req: ActiveProviderRequest):
    svc = _services()
    try:
        return svc.settings_service.set_active_provider(req.provider)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class MockSettingsRequest(BaseModel):
    scenario: str | None = None
    seed: int | None = None


@router.put("/settings/mock")
def set_mock_settings(req: MockSettingsRequest):
    svc = _services()
    try:
        return svc.settings_service.set_mock(req.scenario, req.seed)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


class AdminPasswordRequest(BaseModel):
    current_password: str | None = None
    new_password: str


@router.put("/settings/admin-password")
def set_admin_password(req: AdminPasswordRequest, request: Request):
    svc = _services()
    ss = svc.settings_service
    if ss.auth_required():
        if not _authenticated(request) and not (
            req.current_password and ss.check_password(req.current_password)
        ):
            raise HTTPException(401, "current admin password required")
    else:
        client = request.client.host if request.client else ""
        if client not in ("127.0.0.1", "::1", "localhost", "testclient"):
            raise HTTPException(
                403, "first admin password must be set from localhost or MSP_ADMIN_PASSWORD"
            )
    try:
        ss.set_admin_password(req.new_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"auth_required": True}


@router.get("/overview")
def overview():
    """Workbench overview aggregate (all server-computed)."""
    svc = _services()
    active = svc.settings_service.active_provider()
    cov_rows = svc.store.query_bars(
        "SELECT interval, COUNT(DISTINCT instrument_id), COUNT(*), MAX(bar_start) "
        "FROM price_bars WHERE provider = ? GROUP BY interval",
        [active],
    )
    coverage = {"instruments": 0, "bars_1m": 0, "bars_5m": 0, "bars_1d": 0, "last_bar": None}
    for interval, instruments, bars, last_bar in cov_rows:
        coverage["instruments"] = max(coverage["instruments"], int(instruments))
        if interval in ("1m", "5m", "1d"):
            coverage[f"bars_{interval}"] = int(bars)
        if last_bar and (coverage["last_bar"] is None or str(last_bar) > coverage["last_bar"]):
            coverage["last_bar"] = str(last_bar)
    jobs = svc.jobs.list_jobs(10)
    regime = None
    try:
        regime = market_regime(provider=active)
    except Exception:  # noqa: BLE001 — overview must render without data
        regime = None
    paper_accounts = svc.paper.list_accounts()
    alpha_models = svc.alpha.list_models()
    return {
        "version": __version__,
        "active_provider": active,
        "data_kind": "mock" if active == "mock" else "live",
        "providers": [
            {
                "provider": v["provider"],
                "enabled": v["enabled"],
                "configured": v["configured"],
                "health_state": v["health"]["state"],
            }
            for v in (svc.settings_service.provider_view(n) for n in _PROVIDERS)
        ],
        "coverage": coverage,
        "datasets": len(svc.store.meta_query("SELECT dataset_id FROM datasets")),
        "quality_issues": len(svc.store.meta_query("SELECT issue_id FROM quality_issues")),
        "jobs": {
            "running": sum(1 for j in jobs if j["state"] == "running"),
            "queued": sum(1 for j in jobs if j["state"] == "queued"),
            "recent": jobs[:5],
        },
        "regime": regime,
        "ranking_top": ranking(strategy_id="momentum")[:5],
        "alpha": {
            "models": len(alpha_models),
            "latest_model_id": alpha_models[0]["model_id"] if alpha_models else None,
        },
        "paper": {
            "accounts": len(paper_accounts),
            "total_equity": sum(a.get("equity") or 0 for a in paper_accounts),
        },
        "strategies": len(svc.strategies()),
    }


@router.get("/market/summary")
def market_summary(interval: str = "1d", provider: str | None = None):
    """Latest bar + change per instrument for the active provider."""
    svc = _services()
    if interval not in ("1m", "5m", "1d", "1w"):
        raise HTTPException(400, "interval must be 1m, 5m, 1d or 1w")
    provider_name = provider or svc.settings_service.active_provider()
    _check_provider(provider_name)
    rows = svc.store.query_bars(
        """
        WITH ranked AS (
            SELECT instrument_id, close, volume, bar_start, dataset_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id ORDER BY bar_start DESC, revision DESC
                   ) AS rn
            FROM price_bars
            WHERE provider = ? AND interval = ?
        )
        SELECT instrument_id,
               MAX(CASE WHEN rn = 1 THEN close END),
               MAX(CASE WHEN rn = 2 THEN close END),
               MAX(CASE WHEN rn = 1 THEN volume END),
               MAX(CASE WHEN rn = 1 THEN bar_start END),
               COUNT(*)
        FROM ranked GROUP BY instrument_id ORDER BY instrument_id
        """,
        [provider_name, interval],
    )
    meta = {r["instrument_id"]: r for r in svc.store.list_instruments()}
    out = []
    for instrument_id, close, prev_close, volume, bar_start, bars in rows:
        info = meta.get(instrument_id, {})
        out.append(
            {
                "instrument_id": instrument_id,
                "name": info.get("name", instrument_id),
                "market": info.get("market", ""),
                "sector": info.get("sector", ""),
                "close": float(close) if close is not None else None,
                "change_pct": (
                    (float(close) / float(prev_close) - 1) * 100
                    if close is not None and prev_close
                    else None
                ),
                "volume": int(volume) if volume is not None else None,
                "bar_start": str(bar_start) if bar_start else None,
                "bars": int(bars),
            }
        )
    return {
        "provider": provider_name,
        "data_kind": "mock" if provider_name == "mock" else "live",
        "interval": interval,
        "rows": out,
    }


class CorrelationRequest(BaseModel):
    instrument_ids: list[str]
    interval: str = "1d"
    provider: str | None = None
    limit: int = 250


@router.post("/research/correlation")
def research_correlation(req: CorrelationRequest):
    """Pairwise log-return correlation matrix (Statistical Engine)."""
    import math as _math
    from datetime import UTC, datetime

    from ..engines.statistics import correlation

    svc = _services()
    if not (2 <= len(req.instrument_ids) <= 20):
        raise HTTPException(400, "instrument_ids must contain 2..20 instruments")
    provider_name = req.provider or svc.settings_service.active_provider()
    series: dict[str, dict[str, float]] = {}
    for instrument_id in req.instrument_ids:
        frame = svc.data_engine.bars_as_of(
            instrument_id,
            req.interval,
            datetime.now(UTC),
            limit=min(req.limit, 2000),
            provider=provider_name,
        ).sort_values("bar_start")
        returns: dict[str, float] = {}
        prev = None
        for ts, close in zip(frame["bar_start"], frame["close"], strict=True):
            close = float(close)
            if prev:
                returns[str(ts)] = _math.log(close / prev)
            prev = close
        series[instrument_id] = returns
    common = sorted(set.intersection(*(set(v) for v in series.values()))) if series else []
    if len(common) < 10:
        raise HTTPException(400, "insufficient overlapping bars for correlation")
    matrix = []
    for a in req.instrument_ids:
        row = []
        for b in req.instrument_ids:
            if a == b:
                row.append(1.0)
            else:
                result = correlation([series[a][t] for t in common], [series[b][t] for t in common])
                row.append(round(result.coefficient, 4))
        matrix.append(row)
    return {
        "provider": provider_name,
        "data_kind": "mock" if provider_name == "mock" else "live",
        "interval": req.interval,
        "instrument_ids": req.instrument_ids,
        "matrix": matrix,
        "observations": len(common),
        "note": "log-return Pearson correlation; correlation is not profitability",
    }


@router.get("/research/descriptive")
def research_descriptive(
    instrument_id: str = "005930",
    interval: str = "1d",
    provider: str | None = None,
    limit: int = Query(500, le=2000),
):
    """Descriptive statistics of log returns (Statistical Engine)."""
    import dataclasses
    import math as _math
    from datetime import UTC, datetime

    from ..engines.statistics import descriptive, distribution_analysis

    svc = _services()
    provider_name = provider or svc.settings_service.active_provider()
    frame = svc.data_engine.bars_as_of(
        instrument_id, interval, datetime.now(UTC), limit=limit, provider=provider_name
    ).sort_values("bar_start")
    closes = [float(c) for c in frame["close"]]
    returns = [
        _math.log(closes[i] / closes[i - 1])
        for i in range(1, len(closes))
        if closes[i - 1] > 0 and closes[i] > 0
    ]
    if len(returns) < 10:
        raise HTTPException(400, "insufficient bars for descriptive statistics")
    return {
        "instrument_id": instrument_id,
        "interval": interval,
        "provider": provider_name,
        "data_kind": "mock" if provider_name == "mock" else "live",
        "bars": len(frame),
        "returns": dataclasses.asdict(descriptive(returns)),
        "distribution": dataclasses.asdict(distribution_analysis(returns)),
        "note": "log returns; statistical significance is not profitability",
    }


@router.get("/schedules")
def list_schedules():
    svc = _services()
    rows = svc.store.meta_query(
        "SELECT schedule_id, job_type, cron_expr, target, enabled, last_run_at, "
        "next_run_at FROM schedules ORDER BY schedule_id"
    )
    out = []
    for r in rows:
        item = dict(r)
        item["enabled"] = bool(item["enabled"])
        job = svc.scheduler.get_job(item["schedule_id"]) if svc.scheduler else None
        if job is not None and job.next_run_time is not None:
            item["next_run_at"] = job.next_run_time.isoformat()
        out.append(item)
    return out


class ScheduleUpdateRequest(BaseModel):
    enabled: bool | None = None
    cron_expr: str | None = None
    target: str | None = None


@router.put("/schedules/{schedule_id}")
def update_schedule(schedule_id: str, req: ScheduleUpdateRequest):
    """Persist schedule changes and apply them to the live scheduler."""
    from apscheduler.triggers.cron import CronTrigger

    svc = _services()
    rows = svc.store.meta_query("SELECT * FROM schedules WHERE schedule_id = ?", (schedule_id,))
    if not rows:
        raise HTTPException(404, "schedule not found")
    row = dict(rows[0])
    if req.cron_expr is not None:
        try:
            CronTrigger.from_crontab(req.cron_expr, timezone="Asia/Seoul")
        except ValueError:
            raise HTTPException(400, "invalid cron_expr") from None
        row["cron_expr"] = req.cron_expr
    if req.enabled is not None:
        row["enabled"] = int(req.enabled)
    if req.target is not None:
        row["target"] = _check_provider(req.target)
    svc.store.meta_execute(
        "UPDATE schedules SET cron_expr = ?, enabled = ?, target = ? WHERE schedule_id = ?",
        (row["cron_expr"], row["enabled"], row["target"], schedule_id),
    )
    # Apply live: rebuild this job in the running scheduler.
    applied_live = False
    if svc.scheduler is not None:
        existing = svc.scheduler.get_job(schedule_id)
        if existing is not None:
            existing.remove()
        if row["enabled"]:
            from ..runtime.scheduler import _make_runner

            svc.scheduler.add_job(
                _make_runner(svc._scheduled_collect, svc.store),
                CronTrigger.from_crontab(row["cron_expr"], timezone="Asia/Seoul"),
                args=[schedule_id, row["target"] or "mock"],
                id=schedule_id,
                replace_existing=True,
            )
            applied_live = True
    return {**row, "enabled": bool(row["enabled"]), "applied_live": applied_live}
