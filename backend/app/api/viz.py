"""Read-only visualization queries (WO-MSP-0003, R1.0 RC.2).

Every endpoint here is a *view* over data and engines that already
exist: no new numeric definition, no change to cost, strategy,
evaluation, or backtest contracts. Each response names its source
fields so VISUALIZATION_CONTRACT.md can trace every chart back to the
Engine that produced the numbers.

Rules shared by all endpoints:

* NaN / undefined values are returned as ``null`` — never ``0``.
* Provider isolation: every query is scoped to one provider (the
  active one unless given), and responses echo ``provider`` and
  ``data_kind`` so the UI never mixes Mock and Live results.
* Point-in-time: bar queries use ``bars_as_of(now)`` exactly like the
  existing indicator / regime / research endpoints.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter(prefix="/api/v1")

_INTERVALS = ("1m", "5m", "1d", "1w")


def _services():
    from ..main import get_services

    return get_services()


def _kind(provider: str) -> str:
    return "mock" if provider == "mock" else "live"


def _num(value) -> float | None:
    """float or None (NaN/inf/None -> None); never coerces missing to 0."""
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _provider(svc, provider: str | None) -> str:
    from .routes import _check_provider

    return _check_provider(provider or svc.settings_service.active_provider())


def _interval(interval: str) -> str:
    if interval not in _INTERVALS:
        raise HTTPException(400, "interval must be 1m, 5m, 1d or 1w")
    return interval


def _periods_per_year(interval: str) -> float:
    # Same convention as GET /instruments/{id}/indicators.
    return 252 if interval == "1d" else (52 if interval == "1w" else 252 * 78)


def _bars(svc, instrument_id: str, interval: str, limit: int, provider: str):
    return svc.data_engine.bars_as_of(
        instrument_id, interval, datetime.now(UTC), limit=limit, provider=provider
    ).sort_values("bar_start")


def _log_returns(frame) -> tuple[list[str], list[float]]:
    """Log returns exactly as GET /research/descriptive defines them."""
    ts = [str(t) for t in frame["bar_start"]]
    closes = [float(c) for c in frame["close"]]
    out_ts: list[str] = []
    out: list[float] = []
    for i in range(1, len(closes)):
        if closes[i - 1] > 0 and closes[i] > 0:
            out_ts.append(ts[i])
            out.append(math.log(closes[i] / closes[i - 1]))
    return out_ts, out


def _histogram(values: list[float], bins: int) -> dict:
    import numpy as np

    if not values:
        return {"edges": [], "counts": [], "bins": 0}
    counts, edges = np.histogram(np.asarray(values, dtype=float), bins=bins)
    return {
        "edges": [float(e) for e in edges],
        "counts": [int(c) for c in counts],
        "bins": int(bins),
    }


def _drawdown(equity: list[float]) -> list[float | None]:
    """(peak - equity) / peak on the marked curve, the definition used by
    execution.compute_metrics and BacktestEngine (max of this series is
    ``max_drawdown``). Expressed as a non-negative fraction."""
    peak = -math.inf
    out: list[float | None] = []
    for eq in equity:
        peak = max(peak, eq)
        out.append((peak - eq) / peak if peak > 0 else None)
    return out


# -- Market ---------------------------------------------------------------------
@router.get("/instruments/{instrument_id}/indicators/series")
def indicator_series(
    instrument_id: str,
    interval: str = "1d",
    provider: str | None = None,
    limit: int = Query(300, ge=1, le=2000),
    fields: str | None = None,
):
    """Per-bar Feature Engine indicators (``indicator_frame``) together
    with the exact OHLCV bars they were computed from (point-in-time,
    one provider), so price and indicator panels share one x-axis.

    The last row equals GET /instruments/{id}/indicators (same bars,
    same benchmark, same periods-per-year); warm-up values are null.
    """
    from ..engines.indicators import INDICATOR_SPECS, indicator_frame

    svc = _services()
    interval = _interval(interval)
    provider_name = _provider(svc, provider)
    now = datetime.now(UTC)
    bars = svc.data_engine.bars_as_of(
        instrument_id, interval, now, limit=limit, provider=provider_name
    )
    aux = svc._strategy_aux(instrument_id, interval, now, provider_name)
    frame = indicator_frame(
        bars,
        benchmark_bars=aux["benchmark_bars"],
        periods_per_year=252 if interval == "1d" else 252 * 78,
    )
    wanted = [f.strip() for f in fields.split(",")] if fields else list(frame.columns)
    unknown = [f for f in wanted if f not in frame.columns]
    if unknown:
        raise HTTPException(400, f"unknown indicator fields: {', '.join(unknown)}")
    timestamps = [str(t) for t in bars["bar_start"]] if len(bars) else []
    return {
        "instrument_id": instrument_id,
        "interval": interval,
        "provider": provider_name,
        "data_kind": _kind(provider_name),
        "bars_used": len(bars),
        "timestamps": timestamps,
        "ohlcv": {
            c: ([_num(v) for v in bars[c].tolist()] if len(bars) else [])
            for c in ("open", "high", "low", "close", "volume")
        },
        "dataset_ids": sorted({str(d) for d in bars["dataset_id"]})
        if len(bars) and "dataset_id" in bars
        else [],
        "series": {f: [_num(v) for v in frame[f].tolist()] for f in wanted},
        "specs": {
            k: {"definition": v["definition"], "warmup": v["warmup"]}
            for k, v in INDICATOR_SPECS.items()
        },
        "source": "engines.indicators.indicator_frame",
    }


@router.get("/market/regime/series")
def regime_series(
    instrument_id: str = "005930",
    interval: str = "1d",
    provider: str | None = None,
    limit: int = Query(400, ge=1, le=2000),
):
    """Point-in-time regime per bar (``classify_regime_series``)."""
    from ..engines.regime import classify_regime_series

    svc = _services()
    interval = _interval(interval)
    provider_name = _provider(svc, provider)
    bars = svc.data_engine.bars_as_of(
        instrument_id, interval, datetime.now(UTC), limit=limit, provider=provider_name
    )
    out = classify_regime_series(bars)
    timestamps = [str(t) for t in bars["bar_start"]] if len(bars) else []
    return {
        "instrument_id": instrument_id,
        "interval": interval,
        "provider": provider_name,
        "data_kind": _kind(provider_name),
        "timestamps": timestamps,
        "regime": [str(r) for r in out["regime"].tolist()],
        "realized_vol": [_num(v) for v in out["realized_vol"].tolist()],
        "vol_percentile": [_num(v) for v in out["vol_percentile"].tolist()],
        "close": [_num(v) for v in bars["close"].tolist()] if len(bars) else [],
        "source": "engines.regime.classify_regime_series",
    }


@router.get("/market/breadth")
def market_breadth(interval: str = "1d", provider: str | None = None):
    """Advance/decline counts and sector aggregates over the instruments
    that GET /market/summary returns (the stored sample universe — not
    the full KRX market). Aggregation: equal-weighted mean and median
    of ``change_pct`` (last close vs previous close, percent points)."""
    from statistics import median

    from .routes import market_summary

    svc = _services()
    interval = _interval(interval)
    summary = market_summary(interval=interval, provider=_provider(svc, provider))
    rows = summary["rows"]
    up = sum(1 for r in rows if r["change_pct"] is not None and r["change_pct"] > 0)
    down = sum(1 for r in rows if r["change_pct"] is not None and r["change_pct"] < 0)
    flat = sum(1 for r in rows if r["change_pct"] is not None and r["change_pct"] == 0)
    missing = sum(1 for r in rows if r["change_pct"] is None)
    groups: dict[tuple[str, str], list[float]] = defaultdict(list)
    members: dict[tuple[str, str], int] = defaultdict(int)
    for r in rows:
        key = (r["market"] or "-", r["sector"] or "-")
        members[key] += 1
        if r["change_pct"] is not None:
            groups[key].append(r["change_pct"])
    sectors = []
    for key in sorted(members):
        vals = groups.get(key, [])
        sectors.append(
            {
                "market": key[0],
                "sector": key[1],
                "instruments": members[key],
                "with_change": len(vals),
                "mean_change_pct": sum(vals) / len(vals) if vals else None,
                "median_change_pct": median(vals) if vals else None,
            }
        )
    return {
        "provider": summary["provider"],
        "data_kind": summary["data_kind"],
        "interval": interval,
        "universe": "stored_sample",
        "universe_size": len(rows),
        "advance": up,
        "decline": down,
        "unchanged": flat,
        "no_change_data": missing,
        "sectors": sectors,
        "aggregation": "equal-weighted mean/median of change_pct (percent points)",
        "source": "GET /market/summary",
    }


_INDEX_NAMES = {"0001": "KOSPI", "1001": "KOSDAQ"}


@router.get("/indices/{index_code}/series")
def index_series(
    index_code: str,
    interval: str = "1d",
    provider: str | None = None,
    limit: int = Query(250, ge=1, le=2000),
):
    """Point-in-time index closes (``available_ts <= now``), latest
    revision per bar, for one provider. Same rows as
    GET /indices/{code}/bars, without bars not yet available."""
    svc = _services()
    interval = _interval(interval)
    provider_name = _provider(svc, provider)
    rows = svc.store.query_bars(
        """
        WITH ranked AS (
            SELECT bar_start, open, high, low, close, volume, dataset_id,
                   ROW_NUMBER() OVER (PARTITION BY bar_start ORDER BY revision DESC) AS rn
            FROM index_bars
            WHERE index_code = ? AND interval = ? AND provider = ? AND available_ts <= ?
        )
        SELECT bar_start, open, high, low, close, volume, dataset_id FROM ranked
        WHERE rn = 1 ORDER BY bar_start DESC LIMIT ?
        """,
        [index_code, interval, provider_name, datetime.now(UTC), limit],
    )
    rows = list(reversed(rows))
    return {
        "index_code": index_code,
        "name": _INDEX_NAMES.get(index_code, index_code),
        "interval": interval,
        "provider": provider_name,
        "data_kind": _kind(provider_name),
        "timestamps": [str(r[0]) for r in rows],
        "close": [_num(r[4]) for r in rows],
        "volume": [_num(r[5]) for r in rows],
        "dataset_ids": sorted({r[6] for r in rows}),
        "source": "index_bars (available_ts <= now)",
    }


# -- Research -------------------------------------------------------------------
@router.get("/research/returns")
def research_returns(
    instrument_id: str = "005930",
    interval: str = "1d",
    provider: str | None = None,
    limit: int = Query(500, ge=2, le=2000),
    bins: int = Query(30, ge=5, le=200),
):
    """Log-return series + histogram + box-plot quartiles + 95% CI of the
    mean (Student t). Same returns as GET /research/descriptive."""
    import dataclasses

    from ..engines.statistics import confidence_interval_mean, descriptive

    svc = _services()
    interval = _interval(interval)
    provider_name = _provider(svc, provider)
    frame = _bars(svc, instrument_id, interval, limit, provider_name)
    ts, returns = _log_returns(frame)
    if len(returns) < 10:
        raise HTTPException(400, "insufficient bars for return statistics")
    desc = descriptive(returns)
    ci = confidence_interval_mean(returns, alpha=0.05, method="t")
    return {
        "instrument_id": instrument_id,
        "interval": interval,
        "provider": provider_name,
        "data_kind": _kind(provider_name),
        "bars": len(frame),
        "period": {"start": ts[0], "end": ts[-1]},
        "missing_policy": "returns skip pairs with a non-positive close (no fill)",
        "timestamps": ts,
        "returns": returns,
        "unit": "log return (fraction)",
        "histogram": _histogram(returns, bins),
        "summary": dataclasses.asdict(desc),
        "mean_ci": dataclasses.asdict(ci),
        "source": "engines.statistics.descriptive / confidence_interval_mean",
    }


@router.get("/research/risk-return")
def research_risk_return(
    interval: str = "1d",
    provider: str | None = None,
    limit: int = Query(250, ge=11, le=2000),
):
    """Per instrument: annualised mean log return and annualised
    volatility of log returns over the same window (descriptive mean x
    periods/year, sample stdev x sqrt(periods/year)). Instruments with
    fewer than 10 returns are listed with null values."""
    from ..engines.statistics import descriptive

    svc = _services()
    interval = _interval(interval)
    provider_name = _provider(svc, provider)
    ppy = _periods_per_year(interval)
    meta = {r["instrument_id"]: r for r in svc.store.list_instruments()}
    rows = svc.store.query_bars(
        "SELECT DISTINCT instrument_id FROM price_bars WHERE provider = ? AND interval = ?",
        [provider_name, interval],
    )
    out = []
    for (instrument_id,) in sorted(rows):
        frame = _bars(svc, instrument_id, interval, limit, provider_name)
        _, returns = _log_returns(frame)
        info = meta.get(instrument_id, {})
        item = {
            "instrument_id": instrument_id,
            "name": info.get("name", instrument_id),
            "market": info.get("market", ""),
            "sector": info.get("sector", ""),
            "n": len(returns),
            "ann_return": None,
            "ann_volatility": None,
        }
        if len(returns) >= 10:
            d = descriptive(returns)
            item["ann_return"] = d.mean * ppy
            item["ann_volatility"] = d.stdev * math.sqrt(ppy) if d.stdev is not None else None
        out.append(item)
    return {
        "provider": provider_name,
        "data_kind": _kind(provider_name),
        "interval": interval,
        "window_bars": limit,
        "periods_per_year": ppy,
        "rows": out,
        "unit": "annualised log return / annualised volatility (fractions)",
        "source": "engines.statistics.descriptive",
    }


class RegressionRequest(BaseModel):
    instrument_id: str
    benchmark_id: str
    interval: str = "1d"
    provider: str | None = None
    limit: int = 250


@router.post("/research/regression")
def research_regression(req: RegressionRequest):
    """OLS of instrument log returns on benchmark log returns over the
    common timestamps (Statistical Engine ``linear_regression``)."""
    from ..engines.statistics import linear_regression

    svc = _services()
    interval = _interval(req.interval)
    provider_name = _provider(svc, req.provider)
    if req.instrument_id == req.benchmark_id:
        raise HTTPException(400, "instrument_id and benchmark_id must differ")
    limit = max(11, min(req.limit, 2000))
    y_ts, y_ret = _log_returns(_bars(svc, req.instrument_id, interval, limit, provider_name))
    x_ts, x_ret = _log_returns(_bars(svc, req.benchmark_id, interval, limit, provider_name))
    x_map = dict(zip(x_ts, x_ret, strict=True))
    pairs = [(x_map[t], r, t) for t, r in zip(y_ts, y_ret, strict=True) if t in x_map]
    if len(pairs) < 10:
        raise HTTPException(400, "insufficient overlapping bars for regression")
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    try:
        fit = linear_regression(xs, ys, feature_names=[req.benchmark_id])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "instrument_id": req.instrument_id,
        "benchmark_id": req.benchmark_id,
        "interval": interval,
        "provider": provider_name,
        "data_kind": _kind(provider_name),
        "n": fit.n,
        "x": xs,
        "y": ys,
        "timestamps": [p[2] for p in pairs],
        "intercept": fit.coefficients[0],
        "slope": fit.coefficients[1],
        "slope_std_error": fit.std_errors[1],
        "slope_p_value": fit.p_values[1],
        "slope_hac_p_value": fit.hac_p_values[1],
        "r_squared": fit.r_squared,
        "residual_stdev": fit.residual_stdev,
        "unit": "log return (fraction) on both axes",
        "note": "association only; regression slope is not causation or profitability",
        "source": "engines.statistics.linear_regression",
    }


# -- Backtest -------------------------------------------------------------------
def _monthly_returns(curve: list[dict], initial: float | None) -> list[dict]:
    """Month-end equity vs previous month-end (first month vs the first
    curve point). Months follow the bar timestamps' calendar month."""
    if not curve:
        return []
    month_end: dict[str, float] = {}
    points: dict[str, int] = defaultdict(int)
    for p in curve:
        month_end[str(p["ts"])[:7]] = float(p["equity"])
        points[str(p["ts"])[:7]] += 1
    out = []
    prev = float(curve[0]["equity"]) if initial is None else float(initial)
    for month in sorted(month_end):
        eq = month_end[month]
        out.append(
            {
                "month": month,
                "return": (eq / prev - 1) if prev > 0 else None,
                "points": points[month],
            }
        )
        prev = eq
    return out


def _holding_days(entry: str, exit_: str) -> float | None:
    try:
        a = datetime.fromisoformat(str(entry)[:19])
        b = datetime.fromisoformat(str(exit_)[:19])
    except ValueError:
        return None
    return (b - a).total_seconds() / 86400.0


@router.get("/backtests/{run_id}/analytics")
def backtest_analytics(run_id: str, bins: int = Query(20, ge=5, le=100)):
    """Chart-ready views of one persisted run (equity, drawdown, monthly
    returns, trade distribution, holding period, per-instrument PnL,
    cost breakdown, exposure). Recomputes nothing the engine reports:
    summary metrics are echoed from the stored result."""
    svc = _services()
    run = svc.get_backtest_run(run_id)
    if run is None:
        raise HTTPException(404, "backtest run not found")
    result = run.get("result") or {}
    curve = run.get("equity_curve") or []
    trades = run.get("trades") or []
    equity = [float(p["equity"]) for p in curve]
    initial = _num(result.get("initial_capital")) or _num(
        (result.get("config") or {}).get("initial_capital")
    )
    returns = [_num(t.get("return_pct")) for t in trades]
    returns = [r for r in returns if r is not None]
    pnl_by_instrument: dict[str, float] = defaultdict(float)
    trades_by_instrument: dict[str, int] = defaultdict(int)
    for t in trades:
        pnl_by_instrument[t["instrument_id"]] += float(t["pnl"])
        trades_by_instrument[t["instrument_id"]] += 1
    exit_reasons: dict[str, int] = defaultdict(int)
    for t in trades:
        exit_reasons[t.get("exit_reason") or "signal/unspecified"] += 1
    holding = [_holding_days(t["entry_ts"], t["exit_ts"]) for t in trades]
    holding = [h for h in holding if h is not None]
    fees = sum(float(t.get("fee") or 0) for t in trades)
    slippage = sum(float(t.get("slippage") or 0) for t in trades)
    taxes = [t.get("tax") for t in trades]
    tax_total = (
        sum(float(x) for x in taxes if x is not None) if any(x is not None for x in taxes) else None
    )
    metrics = result.get("metrics") or {
        k: result.get(k)
        for k in (
            "cumulative_return",
            "win_rate",
            "profit_factor",
            "max_drawdown",
            "trade_count",
            "trading_costs",
            "expected_return_per_trade",
        )
    }
    exposure = [p.get("exposure") for p in curve]
    return {
        "run_id": run_id,
        "kind": run.get("kind"),
        "strategy_id": run.get("strategy_id"),
        "dataset_id": run.get("dataset_id"),
        "provider": run.get("provider") or result.get("provider") or "mock",
        "data_kind": run.get("data_kind") or result.get("data_kind") or "mock",
        "initial_capital": initial,
        "final_equity": _num(result.get("final_equity")),
        "metrics": metrics,
        "equity": {"timestamps": [str(p["ts"]) for p in curve], "values": equity},
        "drawdown": _drawdown(equity),
        "exposure": [_num(e) for e in exposure] if any(e is not None for e in exposure) else None,
        "monthly_returns": _monthly_returns(curve, initial),
        "trade_returns": returns,
        "trade_return_histogram": _histogram(returns, bins),
        "wins": sum(1 for t in trades if float(t["pnl"]) > 0),
        "losses": sum(1 for t in trades if float(t["pnl"]) <= 0),
        "holding_days": holding,
        "pnl_by_instrument": [
            {"instrument_id": k, "pnl": v, "trades": trades_by_instrument[k]}
            for k, v in sorted(pnl_by_instrument.items(), key=lambda kv: kv[1], reverse=True)
        ],
        "costs": {"fees": fees, "slippage": slippage, "tax": tax_total},
        "exit_reasons": dict(exit_reasons),
        "trades": [
            {
                "instrument_id": t["instrument_id"],
                "entry_ts": t["entry_ts"],
                "entry_price": t["entry_price"],
                "exit_ts": t["exit_ts"],
                "exit_price": t["exit_price"],
                "pnl": t["pnl"],
                "return_pct": t.get("return_pct"),
            }
            for t in trades
        ],
        "fill_stats": {
            "fill_rate": (result.get("metrics") or {}).get("fill_rate"),
            "unfilled_orders": result.get("unfilled_orders"),
        },
        "units": {
            "equity": "KRW",
            "drawdown": "fraction below running peak of the stored curve; the "
            "summary max_drawdown is the engine value (per-bar marks, before the "
            "forced-exit point)",
            "monthly_returns": "fraction (month-end stored equity vs previous; months "
            "without a stored equity point are absent, not zero)",
            "trade_returns": "fraction (pnl / entry cost)",
            "holding_days": "calendar days",
        },
        "source": "experiment_runs / backtest_trades / backtest_equity",
    }


@router.get("/backtests/{run_id}/benchmark")
def backtest_benchmark(run_id: str):
    """Buy-and-hold of the run's own instrument from its fixed dataset
    (single-instrument runs only), rebased to the run's initial capital.
    No synthetic index: multi-instrument runs return ``available=false``
    unless real KOSPI index bars cover the run window."""
    svc = _services()
    run = svc.get_backtest_run(run_id)
    if run is None:
        raise HTTPException(404, "backtest run not found")
    result = run.get("result") or {}
    curve = run.get("equity_curve") or []
    if not curve:
        return {"run_id": run_id, "available": False, "reason": "run has no equity curve"}
    initial = _num(result.get("initial_capital")) or float(curve[0]["equity"])
    start, end = str(curve[0]["ts"])[:10], str(curve[-1]["ts"])[:10]
    instrument_id = result.get("instrument_id")
    if instrument_id:
        interval = result.get("interval") or "1d"
        try:
            bars = svc.data_engine.dataset_bars(
                run["dataset_id"], instrument_id, interval, start, end
            ).sort_values("bar_start")
        except Exception as exc:  # noqa: BLE001 - dataset may be gone
            return {"run_id": run_id, "available": False, "reason": str(exc)}
        if len(bars) == 0:
            return {"run_id": run_id, "available": False, "reason": "no dataset bars"}
        closes = [float(c) for c in bars["close"]]
        base = closes[0]
        return {
            "run_id": run_id,
            "available": True,
            "label": f"Buy & hold {instrument_id} (close, no costs)",
            "kind": "instrument_buy_and_hold",
            "dataset_id": run["dataset_id"],
            "timestamps": [str(t) for t in bars["bar_start"]],
            "values": [initial * c / base for c in closes] if base > 0 else [],
            "unit": "KRW (rebased to initial capital)",
        }
    rows = svc.store.query_bars(
        """SELECT bar_start, close FROM index_bars
           WHERE index_code = '0001' AND interval = '1d' AND provider = ?
             AND bar_start >= CAST(? AS DATE) AND bar_start < CAST(? AS DATE) + INTERVAL 1 DAY
           ORDER BY bar_start""",
        [run.get("provider") or result.get("provider") or "mock", start, end],
    )
    if len(rows) < 2:
        return {
            "run_id": run_id,
            "available": False,
            "reason": "no KOSPI index bars stored for this run window (no synthetic benchmark)",
        }
    base = float(rows[0][1])
    return {
        "run_id": run_id,
        "available": True,
        "label": "KOSPI index (close, rebased)",
        "kind": "index",
        "timestamps": [str(r[0]) for r in rows],
        "values": [initial * float(r[1]) / base for r in rows] if base > 0 else [],
        "unit": "KRW (rebased to initial capital)",
    }


# -- Paper ----------------------------------------------------------------------
@router.get("/backtests/{run_id}/prices")
def backtest_prices(
    run_id: str,
    instrument_id: str | None = None,
    pad_days: int = Query(30, ge=0, le=365),
):
    """OHLCV of one traded instrument from the run's own fixed dataset, so
    entry/exit markers can be drawn on the exact bars the engine used. The
    window is the run's equity window padded by ``pad_days`` on the left."""
    svc = _services()
    run = svc.get_backtest_run(run_id)
    if run is None:
        raise HTTPException(404, "backtest run not found")
    result = run.get("result") or {}
    trades = run.get("trades") or []
    curve = run.get("equity_curve") or []
    traded = sorted({str(t["instrument_id"]) for t in trades if t.get("instrument_id")})
    target = instrument_id or result.get("instrument_id") or (traded[0] if traded else None)
    if not target:
        return {"run_id": run_id, "available": False, "reason": "run has no instrument"}
    if not curve:
        return {"run_id": run_id, "available": False, "reason": "run has no equity curve"}
    interval = result.get("interval") or (result.get("config") or {}).get("interval") or "1d"
    start = (date.fromisoformat(str(curve[0]["ts"])[:10]) - timedelta(days=pad_days)).isoformat()
    end = str(curve[-1]["ts"])[:10]
    try:
        bars = svc.data_engine.dataset_bars(
            run["dataset_id"], target, interval, start, end
        ).sort_values("bar_start")
    except Exception as exc:  # noqa: BLE001 - dataset may be gone
        return {"run_id": run_id, "available": False, "reason": str(exc)}
    if len(bars) == 0:
        return {"run_id": run_id, "available": False, "reason": "no dataset bars"}
    return {
        "run_id": run_id,
        "available": True,
        "instrument_id": target,
        "instruments": traded,
        "interval": interval,
        "dataset_id": run["dataset_id"],
        "data_kind": run.get("data_kind") or result.get("data_kind"),
        "timestamps": [str(t) for t in bars["bar_start"]],
        "open": [_num(v) for v in bars["open"]],
        "high": [_num(v) for v in bars["high"]],
        "low": [_num(v) for v in bars["low"]],
        "close": [_num(v) for v in bars["close"]],
        "volume": [_num(v) for v in bars["volume"]],
        "trades": [
            {
                "entry_ts": str(t["entry_ts"]),
                "entry_price": _num(t.get("entry_price")),
                "exit_ts": str(t["exit_ts"]),
                "exit_price": _num(t.get("exit_price")),
                "return_pct": _num(t.get("return_pct")),
                "pnl": _num(t.get("pnl")),
            }
            for t in trades
            if str(t.get("instrument_id")) == target
        ],
    }


@router.get("/paper/accounts/{account_id}/analytics")
def paper_analytics(account_id: str, limit: int = Query(1000, ge=1, le=5000)):
    """Valuation history (equity / cash / invested), drawdown, exposure,
    realized + unrealized PnL per instrument, and an order/fill
    timeline. Virtual account only."""
    svc = _services()
    acct = svc.paper.get_account(account_id)
    if acct is None:
        raise HTTPException(404, "paper account not found")
    vals = svc.paper.valuations(account_id, limit)
    equity = [float(v["equity"]) for v in vals]
    realized: dict[str, float] = defaultdict(float)
    fills = svc.paper.list_fills(account_id, 1000)
    for f in fills:
        if f.get("realized_pnl") is not None:
            realized[f["instrument_id"]] += float(f["realized_pnl"])
    unrealized = {
        p["instrument_id"]: _num(p.get("unrealized_pnl")) for p in acct.get("positions") or []
    }
    names = sorted(set(realized) | set(unrealized))
    orders = svc.paper.list_orders(account_id, 500)
    events = [
        {
            "ts": o["created_at"],
            "type": "order",
            "side": o["side"],
            "status": o["status"],
            "instrument_id": o["instrument_id"],
            "quantity": o["quantity"],
        }
        for o in orders
    ] + [
        {
            "ts": f["ts"],
            "type": "fill",
            "side": f["side"],
            "status": "filled",
            "instrument_id": f["instrument_id"],
            "quantity": f["quantity"],
            "price": f["price"],
        }
        for f in fills
    ]
    events.sort(key=lambda e: str(e["ts"]))
    return {
        "account_id": account_id,
        "virtual": True,
        "provider": acct.get("provider"),
        "data_kind": acct.get("data_kind"),
        "initial_cash": _num(acct.get("initial_cash")),
        "timestamps": [str(v["ts"]) for v in vals],
        "equity": equity,
        "cash": [_num(v["cash"]) for v in vals],
        "positions_value": [_num(v["positions_value"]) for v in vals],
        "exposure": [
            (float(v["positions_value"]) / float(v["equity"])) if v["equity"] else None
            for v in vals
        ],
        "drawdown": _drawdown(equity),
        "pnl_by_instrument": [
            {
                "instrument_id": n,
                "realized": realized.get(n, 0.0) if n in realized else None,
                "unrealized": unrealized.get(n),
            }
            for n in names
        ],
        "realized_total": sum(realized.values()) if realized else None,
        "unrealized_total": (
            sum(v for v in unrealized.values() if v is not None) if unrealized else None
        ),
        "events": events,
        "units": {"equity": "KRW", "exposure": "fraction of equity", "drawdown": "fraction"},
        "source": "paper_valuations / paper_fills / paper_orders",
    }


# -- Data quality ---------------------------------------------------------------
@router.get("/data/daily-counts")
def data_daily_counts(
    interval: str = "1d",
    provider: str | None = None,
    days: int = Query(60, ge=1, le=400),
):
    """Stored bar count per instrument per calendar day (latest revision
    only) for the most recent ``days`` days that have any bar. Raw
    counts — NOT completeness: no exchange calendar is applied here."""
    svc = _services()
    interval = _interval(interval)
    provider_name = _provider(svc, provider)
    rows = svc.store.query_bars(
        """
        WITH latest AS (
            SELECT instrument_id, CAST(bar_start AS DATE) AS d, bar_start,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id, bar_start ORDER BY revision DESC
                   ) AS rn
            FROM price_bars WHERE provider = ? AND interval = ?
        ),
        recent AS (
            SELECT DISTINCT d FROM latest ORDER BY d DESC LIMIT ?
        )
        SELECT l.instrument_id, l.d, COUNT(*)
        FROM latest l JOIN recent r ON l.d = r.d
        WHERE l.rn = 1
        GROUP BY l.instrument_id, l.d ORDER BY l.d, l.instrument_id
        """,
        [provider_name, interval, days],
    )
    dates = sorted({str(r[1]) for r in rows})
    instruments = sorted({r[0] for r in rows})
    counts = [[str(r[1]), r[0], int(r[2])] for r in rows]
    return {
        "provider": provider_name,
        "data_kind": _kind(provider_name),
        "interval": interval,
        "dates": dates,
        "instruments": instruments,
        "counts": counts,
        "completeness": None,
        "note": (
            "raw stored-bar counts; an absent cell means no stored bar for that "
            "instrument/day (could be a holiday, halt, no trade, or a gap) — "
            "completeness % requires an exchange calendar and is not computed"
        ),
    }
