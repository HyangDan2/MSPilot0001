"""Mock provider — the only real provider in B0.1.

Deterministic synthetic KRX-like data: seeded per (instrument, date), so
the same seed always produces the same bars. KRX regular session
09:00–15:30 KST (390 one-minute bars), no lunch break. Prices follow a
seeded random walk with per-instrument drift/volatility; volume follows a
U-shaped intraday pattern. Data kind is always ``mock`` and is labelled
as such everywhere it is shown.

Nothing here is real market data. Mock results are never presented as
real investment performance.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import ClassVar

import numpy as np

from ..models import MOCK_UNIVERSE, Bar, Instrument
from .base import ProviderAdapter

KST = timezone(timedelta(hours=9))
SESSION_OPEN = time(9, 0)
SESSION_CLOSE = time(15, 30)
BARS_PER_DAY = 390  # 09:00–15:30, one-minute bars


def _seed_for(instrument_id: str, day: date, interval: str) -> int:
    digest = hashlib.sha256(f"mock|{instrument_id}|{day.isoformat()}|{interval}".encode()).digest()
    return int.from_bytes(digest[:4], "little")


class MockProvider(ProviderAdapter):
    name = "mock"
    version = "1.0.0"

    # Base price / daily vol / drift per instrument (synthetic, not real).
    _PROFILE: ClassVar[dict] = {
        "005930": (78400, 0.012, 0.0004),
        "000660": (198000, 0.018, 0.0006),
        "035420": (175000, 0.015, 0.0002),
        "005380": (245000, 0.011, 0.0003),
        "051910": (385000, 0.013, -0.0002),
        "006400": (390000, 0.016, 0.0001),
        "035720": (42000, 0.020, -0.0003),
        "207940": (980000, 0.014, 0.0005),
        "068270": (178000, 0.017, 0.0002),
        "000270": (98000, 0.012, 0.0004),
    }

    def list_instruments(self) -> list[Instrument]:
        return list(MOCK_UNIVERSE)

    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        if interval == "1m":
            return self._minute_bars(instrument, day)
        if interval == "5m":
            return self._aggregate(self._minute_bars(instrument, day), 5)
        if interval == "1d":
            return self._daily_bar(instrument, day)
        raise ValueError(f"mock provider does not serve interval {interval!r}")

    # -- generation ------------------------------------------------------
    def _minute_bars(self, instrument: Instrument, day: date) -> list[Bar]:
        base, vol, drift = self._PROFILE.get(instrument.instrument_id, (50000, 0.015, 0.0))
        rng = np.random.default_rng(_seed_for(instrument.instrument_id, day, "1m"))
        # Random walk in log space; per-minute vol scaled from daily vol.
        rets = rng.normal(drift / BARS_PER_DAY, vol / np.sqrt(BARS_PER_DAY), BARS_PER_DAY)
        # U-shaped volume: high at open/close, low midday.
        minute_idx = np.arange(BARS_PER_DAY)
        u_shape = (
            1.0 + 0.9 * np.cos(np.pi * (minute_idx - BARS_PER_DAY / 2) / (BARS_PER_DAY / 2)) ** 2
        )
        volumes = (rng.integers(800, 5200, BARS_PER_DAY) * u_shape).astype(int)
        volumes = np.maximum(volumes, 1)

        bars: list[Bar] = []
        price = float(base)
        open_kst = datetime.combine(day, SESSION_OPEN, tzinfo=KST)
        for i in range(BARS_PER_DAY):
            start_kst = open_kst + timedelta(minutes=i)
            start_utc = start_kst.astimezone(UTC)
            end_utc = start_utc + timedelta(minutes=1)
            o = price
            # Intra-minute path: open -> high/low -> close.
            step = float(rng.normal(0, vol / np.sqrt(BARS_PER_DAY) / 2))
            c = o * float(np.exp(rets[i]))
            h = max(o, c) * (1 + abs(step))
            low = min(o, c) * (1 - abs(step))
            close = c
            amount = Decimal(str(round(close * int(volumes[i]), 2)))
            bars.append(
                Bar(
                    instrument_id=instrument.instrument_id,
                    isin=instrument.isin,
                    ticker=instrument.ticker,
                    exchange=instrument.exchange,
                    market=instrument.market,
                    open=Decimal(str(round(o, 2))),
                    high=Decimal(str(round(h, 2))),
                    low=Decimal(str(round(low, 2))),
                    close=Decimal(str(round(close, 2))),
                    volume=int(volumes[i]),
                    amount=amount,
                    interval="1m",
                    bar_start=start_utc,
                    event_ts=start_utc,
                    received_ts=end_utc,
                    # Available 1s after the bar closes (simulated publication).
                    available_ts=end_utc + timedelta(seconds=1),
                    provider="mock",
                    revision=1,
                    price_basis="raw",
                )
            )
            price = close
        return bars

    def _aggregate(self, minute_bars: list[Bar], factor: int) -> list[Bar]:
        """Aggregate only completed 1-minute bars into wider bars."""
        out: list[Bar] = []
        for i in range(0, len(minute_bars) - factor + 1, factor):
            chunk = minute_bars[i : i + factor]
            first, last = chunk[0], chunk[-1]
            out.append(
                Bar(
                    instrument_id=first.instrument_id,
                    isin=first.isin,
                    ticker=first.ticker,
                    exchange=first.exchange,
                    market=first.market,
                    open=first.open,
                    high=max(b.high for b in chunk),
                    low=min(b.low for b in chunk),
                    close=last.close,
                    volume=sum(b.volume for b in chunk),
                    amount=sum((b.amount or Decimal(0)) for b in chunk),
                    interval="5m",
                    bar_start=first.bar_start,
                    event_ts=first.event_ts,
                    received_ts=last.received_ts,
                    available_ts=last.available_ts,
                    provider="mock",
                    revision=1,
                    price_basis="raw",
                )
            )
        return out

    def _daily_bar(self, instrument: Instrument, day: date) -> list[Bar]:
        minutes = self._minute_bars(instrument, day)
        if not minutes:
            return []
        first, last = minutes[0], minutes[-1]
        return [
            Bar(
                instrument_id=first.instrument_id,
                isin=first.isin,
                ticker=first.ticker,
                exchange=first.exchange,
                market=first.market,
                open=first.open,
                high=max(b.high for b in minutes),
                low=min(b.low for b in minutes),
                close=last.close,
                volume=sum(b.volume for b in minutes),
                amount=sum((b.amount or Decimal(0)) for b in minutes),
                interval="1d",
                bar_start=first.bar_start,
                event_ts=first.event_ts,
                received_ts=last.received_ts,
                available_ts=last.available_ts,
                provider="mock",
                revision=1,
                price_basis="raw",
            )
        ]
