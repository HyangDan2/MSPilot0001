"""Mock provider — deterministic synthetic data with named scenarios.

WO-MSP-0002 §3.3. The same (seed, scenario, instrument, day) always
produces identical output; a different seed produces different output.
KRX regular session 09:00–15:30 KST (390 one-minute bars), no lunch
break. Prices follow a seeded random walk with per-instrument
drift/volatility; volume follows a U-shaped intraday pattern.

Scenario semantics
------------------
``normal`` is the legacy B0.1 behaviour, bit-identical at the default
seed (42): the legacy seed derivation ``mock|<instrument>|<day>|1m``
is kept verbatim, so previously seeded datasets and hashes do not
change. A non-default seed is mixed into the derivation, so changing
the seed changes even ``normal`` output. Regime/transform scenarios
reuse the *same* underlying random draws as ``normal`` for a given
seed and change only drift / volatility / base price / volume /
flags — scenario comparisons are therefore ceteris paribus (e.g.
``bull`` day return ≈ ``normal`` day return + 2%).

- ``bull`` / ``bear``: daily drift +2% / −2%.
- ``sideways``: zero drift, volatility ×0.25, mean-reverting to base.
- ``high_volatility``: volatility ×4.
- ``gap``: open shifted ±5% from base (sign deterministic by
  seed/instrument/day), then a normal session.
- ``volume_surge``: volume ×10 for 10:00–10:30 KST starts.
- ``halt``: 11:00–12:00 KST flat zero-volume bars flagged ``halt``,
  price frozen at the pre-halt close; trading resumes from it.
- ``listing_delisting``: universe gains two instruments (listed
  2026-06-01 / delisted after 2026-06-30). Bars outside an
  instrument's listed/delisted window are ``[]`` in every scenario
  whenever the instrument carries those dates.
- ``missing_duplicate``: applied to the output of every interval —
  drop every 37th bar (1m: 10 dropped, 380 unique) and append copies
  of ``remaining[::97]`` (1m: 4 duplicates, 384 total, appended out
  of chronological order) so platform dedup/sort is exercised.
- ``revision``: every bar is revision 2, close corrected ×1.001
  (rounded to 2dp, high/amount adjusted), flagged ``revised``,
  ``available_ts`` = bar end + 1 day (late revision).
- ``timeout`` / ``auth_failure`` / ``rate_limit`` /
  ``pagination_failure``: every data fetch raises the matching
  contract error (rate limit carries ``retry_after=1.0``), regardless
  of day/interval validity — failure is checked first. Capabilities,
  status, health (``degraded``), instrument list/history and market
  session still work.

Calendar: weekdays are trading days except fixed mock holidays
(Jan 1, Dec 25, Dec 31; seed-independent, *not* the official KRX
calendar). ``fetch_bars`` on a weekend/mock holiday returns ``[]``
for every interval (including ``1w``) in non-failure scenarios.
``1w`` aggregates the trading days (Mon–Fri) of the ISO week
containing ``day`` into one bar starting Monday 09:00 KST.
``fetch_bars_range`` with ``1w`` returns one bar per week.

Ancillary surfaces (index bars, investor flow, financials,
disclosures, corporate actions) are synthetic, seeded, and
independent of the regime scenario; only failure scenarios affect
them. Nothing here is real market data, and mock results are never
presented as real investment performance. ``data_kind`` is ``mock``.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import ClassVar

import numpy as np

from ..models import Bar, Instrument
from .base import ProviderAdapter
from .contract import (
    Capability,
    CapabilityInfo,
    CorporateActionRecord,
    DisclosureRecord,
    FinancialRecord,
    HealthStatus,
    InstrumentHistoryRecord,
    InvestorFlowRecord,
    MarketSession,
    ProviderAuthError,
    ProviderPaginationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    RateLimitPolicy,
    UnsupportedCapability,
)

KST = timezone(timedelta(hours=9))

# The Mock provider's own synthetic fixture universe (WO-MSP-0002 F04):
# instrument master data belongs to providers / the store, never to core
# models or engines. Other providers must not reuse this list.
MOCK_INSTRUMENTS: list[Instrument] = [
    Instrument("005930", "KR7005930003", "005930", "삼성전자", market="KOSPI", sector="반도체"),
    Instrument("000660", "KR7000660001", "000660", "SK하이닉스", market="KOSPI", sector="반도체"),
    Instrument("035420", "KR7035420009", "035420", "NAVER", market="KOSPI", sector="인터넷"),
    Instrument("005380", "KR7005380001", "005380", "현대차", market="KOSPI", sector="자동차"),
    Instrument("051910", "KR7051910008", "051910", "LG화학", market="KOSPI", sector="화학"),
    Instrument("006400", "KR7006400006", "006400", "삼성SDI", market="KOSPI", sector="2차전지"),
    Instrument("035720", "KR7035720002", "035720", "카카오", market="KOSPI", sector="인터넷"),
    Instrument(
        "207940", "KR7207940008", "207940", "삼성바이오로직스", market="KOSPI", sector="바이오"
    ),
    Instrument("068270", "KR7068270008", "068270", "셀트리온", market="KOSPI", sector="바이오"),
    Instrument("000270", "KR7000270009", "000270", "기아", market="KOSPI", sector="자동차"),
]

# Extra universe for the listing_delisting scenario only. The listed
# instrument trades from 2026-06-01; the delisted one trades through
# 2026-06-30 inclusive and returns no bars after that date.
LISTING_DELISTING_INSTRUMENTS: list[Instrument] = [
    Instrument(
        "900001",
        "KR7900001001",
        "900001",
        "모의신규상장",
        market="KOSDAQ",
        sector="모의",
        listed_date=date(2026, 6, 1),
    ),
    Instrument(
        "900002",
        "KR7900002008",
        "900002",
        "모의상장폐지",
        market="KOSDAQ",
        sector="모의",
        listed_date=date(2020, 1, 2),
        delisted_date=date(2026, 6, 30),
    ),
]

SESSION_OPEN = time(9, 0)
SESSION_CLOSE = time(15, 30)
BARS_PER_DAY = 390  # 09:00–15:30, one-minute bars

DEFAULT_SEED = 42  # legacy seed: normal output is bit-identical to B0.1
SCENARIOS: tuple[str, ...] = (
    "normal",
    "bull",
    "bear",
    "sideways",
    "high_volatility",
    "gap",
    "volume_surge",
    "halt",
    "listing_delisting",
    "missing_duplicate",
    "revision",
    "timeout",
    "auth_failure",
    "rate_limit",
    "pagination_failure",
)
FAILURE_SCENARIOS: tuple[str, ...] = (
    "timeout",
    "auth_failure",
    "rate_limit",
    "pagination_failure",
)
# Fixed mock holidays as (month, day); synthetic, not the KRX calendar.
MOCK_HOLIDAYS: frozenset[tuple[int, int]] = frozenset({(1, 1), (12, 25), (12, 31)})

_INTERVALS = ("1m", "5m", "1d", "1w")
_INDEX_BASE = {"0001": 2600.0, "1001": 850.0}  # KOSPI / KOSDAQ synthetic levels
# report_code -> (period-end month, period-end day, filing lag days,
#                 revenue fraction of a full year)
_REPORTS = {
    "11011": (12, 31, 90, 1.0),  # annual
    "11012": (6, 30, 45, 0.49),  # half year
    "11013": (3, 31, 45, 0.24),  # Q1
    "11014": (9, 30, 45, 0.74),  # Q3
}
_DISCLOSURE_NAMES = (
    "사업보고서",
    "분기보고서",
    "반기보고서",
    "주요사항보고서",
    "기업설명회(IR)개최",
    "자기주식취득결정",
    "현금ㆍ현물배당결정",
    "최대주주변경",
)


def _seed_for(instrument_id: str, day: date, interval: str) -> int:
    """Legacy B0.1 seed derivation — do not change (bit-identical normal)."""
    digest = hashlib.sha256(f"mock|{instrument_id}|{day.isoformat()}|{interval}".encode()).digest()
    return int.from_bytes(digest[:4], "little")


def _hash_int(*parts: object) -> int:
    payload = "|".join(str(p) for p in parts)
    return int.from_bytes(hashlib.sha256(payload.encode()).digest()[:4], "little")


def _is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and (day.month, day.day) not in MOCK_HOLIDAYS


def _kst(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=KST).astimezone(UTC)


def _bar_end(bar: Bar) -> datetime:
    if bar.interval == "1m":
        return bar.bar_start + timedelta(minutes=1)
    if bar.interval == "5m":
        return bar.bar_start + timedelta(minutes=5)
    if bar.interval == "1d":
        return bar.bar_start + timedelta(minutes=BARS_PER_DAY)
    if bar.interval == "1w":  # Monday 09:00 KST -> Friday 15:30 KST
        return bar.bar_start + timedelta(days=4, minutes=BARS_PER_DAY)
    return bar.bar_start


class MockProvider(ProviderAdapter):
    name = "mock"
    version = "1.1.0"
    data_kind = "mock"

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
        "900001": (30000, 0.018, 0.0003),
        "900002": (15000, 0.020, -0.0004),
    }

    def __init__(
        self,
        settings,
        transport=None,
        scenario: str | None = None,
        seed: int | None = None,
    ) -> None:
        super().__init__(settings, transport)
        self.scenario = (
            scenario if scenario is not None else getattr(settings, "mock_scenario", "normal")
        )
        if self.scenario not in SCENARIOS:
            raise ValueError(
                f"unknown mock scenario {self.scenario!r}; valid scenarios: {', '.join(SCENARIOS)}"
            )
        self.seed = int(seed if seed is not None else getattr(settings, "mock_seed", DEFAULT_SEED))

    # -- identity / capability -------------------------------------------
    def capabilities(self) -> list[CapabilityInfo]:
        note = f"synthetic mock data (scenario={self.scenario}, seed={self.seed})"
        return [
            CapabilityInfo(Capability.INSTRUMENT_MASTER, True, (), note),
            CapabilityInfo(Capability.INSTRUMENT_HISTORY, True, (), note),
            CapabilityInfo(Capability.HISTORICAL_BARS, True, ("1d", "1w"), note),
            CapabilityInfo(Capability.INTRADAY_BARS, True, ("1m", "5m"), note),
            CapabilityInfo(Capability.INDEX_BARS, True, ("1d",), note),
            CapabilityInfo(Capability.MARKET_SESSION, True, (), note),
            CapabilityInfo(Capability.FUNDAMENTALS, True, (), note),
            CapabilityInfo(Capability.DISCLOSURES, True, (), note),
            CapabilityInfo(Capability.INVESTOR_FLOW, True, (), note),
            CapabilityInfo(Capability.CORPORATE_ACTIONS, True, (), note),
        ]

    def rate_limit_policy(self) -> RateLimitPolicy:
        return RateLimitPolicy(
            requests_per_second=self._rps(1000.0),
            burst=1000,
            daily_quota=None,
            notes="synthetic mock provider; no real provider rate limit applies",
        )

    def is_configured(self) -> bool:
        return True

    def health_check(self) -> HealthStatus:
        if self.scenario in FAILURE_SCENARIOS:
            return HealthStatus(
                self.name,
                "degraded",
                True,
                datetime.now(UTC),
                f"mock scenario {self.scenario}: data fetches raise simulated errors",
                self.data_kind,
            )
        return HealthStatus(
            self.name,
            "ok",
            True,
            datetime.now(UTC),
            f"synthetic mock provider (scenario={self.scenario}, seed={self.seed})",
            self.data_kind,
        )

    def market_session(self, day: date) -> MarketSession:
        trading = _is_trading_day(day)
        if trading:
            note = "synthetic mock session (weekday rule + fixed mock holidays)"
        elif day.weekday() >= 5:
            note = "synthetic mock session: weekend"
        else:
            note = "synthetic mock session: mock holiday (not official KRX calendar)"
        return MarketSession(
            day=day,
            is_trading_day=trading,
            open_kst="09:00" if trading else None,
            close_kst="15:30" if trading else None,
            provider=self.name,
            note=note,
        )

    # -- failure scenarios -------------------------------------------------
    def _raise_if_failure(self) -> None:
        """Failure scenarios raise on every data fetch, checked first."""
        message = f"mock scenario {self.scenario}: simulated {self.scenario}"
        code = f"mock_{self.scenario}"
        if self.scenario == "timeout":
            raise ProviderTimeoutError(self.name, message, code=code)
        if self.scenario == "auth_failure":
            raise ProviderAuthError(self.name, message, code=code)
        if self.scenario == "rate_limit":
            raise ProviderRateLimitError(self.name, message, code=code, retry_after=1.0)
        if self.scenario == "pagination_failure":
            raise ProviderPaginationError(self.name, message, code=code)

    # -- instrument master ---------------------------------------------------
    def list_instruments(self) -> list[Instrument]:
        if self.scenario == "listing_delisting":
            return list(MOCK_INSTRUMENTS) + list(LISTING_DELISTING_INSTRUMENTS)
        return list(MOCK_INSTRUMENTS)

    def instrument_history(self, instrument_id: str) -> list[InstrumentHistoryRecord]:
        for inst in LISTING_DELISTING_INSTRUMENTS:
            if inst.instrument_id != instrument_id:
                continue
            records = []
            if inst.listed_date is not None and inst.delisted_date is None:
                records.append(
                    InstrumentHistoryRecord(
                        instrument_id=inst.instrument_id,
                        isin=inst.isin,
                        event_type="listed",
                        effective_date=inst.listed_date,
                        market_to=inst.market,
                        provider=self.name,
                        detail="synthetic mock listing (listing_delisting scenario)",
                    )
                )
            if inst.delisted_date is not None:
                records.append(
                    InstrumentHistoryRecord(
                        instrument_id=inst.instrument_id,
                        isin=inst.isin,
                        event_type="delisted",
                        effective_date=inst.delisted_date,
                        market_from=inst.market,
                        provider=self.name,
                        detail="synthetic mock delisting (listing_delisting scenario)",
                    )
                )
            return records
        return []

    # -- bars ------------------------------------------------------------------
    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        self._raise_if_failure()
        if interval not in _INTERVALS:
            raise ValueError(f"mock provider does not serve interval {interval!r}")
        if not self._in_listing_window(instrument, day) or not _is_trading_day(day):
            return []
        if interval == "1m":
            bars = self._minute_bars(instrument, day)
        elif interval == "5m":
            bars = self._aggregate(self._minute_bars(instrument, day), 5)
        elif interval == "1d":
            bars = self._daily_bar(instrument, day)
        else:
            bars = self._weekly_bar(instrument, day)
        if self.scenario == "missing_duplicate":
            bars = self._missing_duplicate(bars)
        elif self.scenario == "revision":
            bars = [self._revise(b) for b in bars]
        return bars

    def fetch_bars_range(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> list[Bar]:
        if interval != "1w":
            return super().fetch_bars_range(instrument, interval, start, end)
        self._raise_if_failure()
        out: list[Bar] = []
        seen_weeks: set[date] = set()
        day = start
        while day <= end:
            monday = day - timedelta(days=day.weekday())
            if day.weekday() < 5 and monday not in seen_weeks:
                bars = self.fetch_bars(instrument, interval, day)
                if bars:
                    seen_weeks.add(monday)
                    out.extend(bars)
            day += timedelta(days=1)
        return out

    @staticmethod
    def _in_listing_window(instrument: Instrument, day: date) -> bool:
        if instrument.listed_date is not None and day < instrument.listed_date:
            return False
        return not (instrument.delisted_date is not None and day > instrument.delisted_date)

    def _bar_seed(self, instrument_id: str, day: date) -> int:
        if self.seed == DEFAULT_SEED:
            return _seed_for(instrument_id, day, "1m")  # legacy, bit-identical
        return _hash_int("mock", f"seed={self.seed}", instrument_id, day.isoformat(), "1m")

    def _rng(self, kind: str, *parts: object) -> np.random.Generator:
        return np.random.default_rng(_hash_int("mock", f"seed={self.seed}", kind, *parts))

    def _minute_bars(self, instrument: Instrument, day: date) -> list[Bar]:
        base, vol, drift = self._PROFILE.get(instrument.instrument_id, (50000, 0.015, 0.0))
        # Scenario parameters; the random draws below are unchanged, so
        # scenarios differ from normal only through these parameters.
        if self.scenario == "bull":
            drift = 0.02
        elif self.scenario == "bear":
            drift = -0.02
        elif self.scenario == "sideways":
            drift, vol = 0.0, vol * 0.25
        elif self.scenario == "high_volatility":
            vol = vol * 4
        elif self.scenario == "gap":
            sign = 1 if _hash_int(self.seed, instrument.instrument_id, day, "gap") % 2 else -1
            base = base * (1 + 0.05 * sign)
        rng = np.random.default_rng(self._bar_seed(instrument.instrument_id, day))
        # Random walk in log space; per-minute vol scaled from daily vol.
        rets = rng.normal(drift / BARS_PER_DAY, vol / np.sqrt(BARS_PER_DAY), BARS_PER_DAY)
        # U-shaped volume: high at open/close, low midday.
        minute_idx = np.arange(BARS_PER_DAY)
        u_shape = (
            1.0 + 0.9 * np.cos(np.pi * (minute_idx - BARS_PER_DAY / 2) / (BARS_PER_DAY / 2)) ** 2
        )
        volumes = (rng.integers(800, 5200, BARS_PER_DAY) * u_shape).astype(int)
        volumes = np.maximum(volumes, 1)
        if self.scenario == "volume_surge":  # 10:00–10:30 KST starts
            volumes[60:90] = volumes[60:90] * 10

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
            flags: tuple[str, ...] = ()
            volume = int(volumes[i])
            if self.scenario == "halt" and 120 <= i < 180:  # 11:00–12:00 KST
                close = o
                h = low = o
                volume = 0
                flags = ("halt",)
            else:
                exponent = float(rets[i])
                if self.scenario == "sideways":
                    exponent -= 0.05 * math.log(o / float(base))  # mean reversion
                c = o * float(np.exp(exponent))
                h = max(o, c) * (1 + abs(step))
                low = min(o, c) * (1 - abs(step))
                close = c
            amount = Decimal(str(round(close * volume, 2)))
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
                    volume=volume,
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
                    quality_flags=flags,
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
                    revision=max(b.revision for b in chunk),
                    price_basis="raw",
                    quality_flags=tuple(dict.fromkeys(f for b in chunk for f in b.quality_flags)),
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
                revision=max(b.revision for b in minutes),
                price_basis="raw",
                quality_flags=tuple(dict.fromkeys(f for b in minutes for f in b.quality_flags)),
            )
        ]

    def _weekly_bar(self, instrument: Instrument, day: date) -> list[Bar]:
        monday = day - timedelta(days=day.weekday())
        dailies: list[Bar] = []
        for offset in range(5):  # Mon–Fri trading days of this ISO week
            week_day = monday + timedelta(days=offset)
            if _is_trading_day(week_day) and self._in_listing_window(instrument, week_day):
                dailies.extend(self._daily_bar(instrument, week_day))
        if not dailies:
            return []
        first, last = dailies[0], dailies[-1]
        monday_open = _kst(monday, 9)
        return [
            Bar(
                instrument_id=first.instrument_id,
                isin=first.isin,
                ticker=first.ticker,
                exchange=first.exchange,
                market=first.market,
                open=first.open,
                high=max(b.high for b in dailies),
                low=min(b.low for b in dailies),
                close=last.close,
                volume=sum(b.volume for b in dailies),
                amount=sum((b.amount or Decimal(0)) for b in dailies),
                interval="1w",
                bar_start=monday_open,
                event_ts=monday_open,
                received_ts=last.received_ts,
                available_ts=last.available_ts,
                provider="mock",
                revision=max(b.revision for b in dailies),
                price_basis="raw",
                quality_flags=tuple(dict.fromkeys(f for b in dailies for f in b.quality_flags)),
            )
        ]

    @staticmethod
    def _missing_duplicate(bars: list[Bar]) -> list[Bar]:
        remaining = [b for i, b in enumerate(bars) if (i + 1) % 37 != 0]
        return remaining + remaining[::97]

    @staticmethod
    def _revise(bar: Bar) -> Bar:
        close = Decimal(str(round(float(bar.close) * 1.001, 2)))
        available = _bar_end(bar) + timedelta(days=1)
        return replace(
            bar,
            close=close,
            high=max(bar.high, close),
            amount=Decimal(str(round(float(close) * bar.volume, 2))),
            received_ts=available,
            available_ts=available,
            revision=2,
            quality_flags=("revised",),
        )

    # -- index bars -------------------------------------------------------------
    def fetch_index_bars(self, index_code: str, interval: str, day: date) -> list[Bar]:
        self._raise_if_failure()
        if index_code not in _INDEX_BASE:
            raise ValueError(
                f"unknown mock index_code {index_code!r}; valid: {', '.join(_INDEX_BASE)}"
            )
        if interval != "1d":
            raise UnsupportedCapability(self.name, Capability.INDEX_BARS)
        if not _is_trading_day(day):
            return []
        base = _INDEX_BASE[index_code]
        # Bounded synthetic level path around the base (seeded phase).
        phase = _hash_int(self.seed, index_code, "index-phase") % 628 / 100.0
        n = (day - date(2020, 1, 1)).days
        level = base * math.exp(0.08 * math.sin(n / 91 + phase) + 0.03 * math.sin(n / 17 + phase))
        rng = self._rng("index", index_code, day.isoformat())
        o = level
        c = o * float(np.exp(rng.normal(0, 0.008)))
        h = max(o, c) * (1 + abs(float(rng.normal(0, 0.002))))
        low = min(o, c) * (1 - abs(float(rng.normal(0, 0.002))))
        volume = int(rng.integers(200_000_000, 600_000_000))
        start = _kst(day, 9)
        end = _kst(day, 15, 30)
        return [
            Bar(
                instrument_id=index_code,
                isin=None,
                ticker=index_code,
                exchange="KRX",
                market="INDEX",
                open=Decimal(str(round(o, 2))),
                high=Decimal(str(round(h, 2))),
                low=Decimal(str(round(low, 2))),
                close=Decimal(str(round(c, 2))),
                volume=volume,
                amount=Decimal(str(round(c * volume, 2))),
                interval="1d",
                bar_start=start,
                event_ts=start,
                received_ts=end,
                available_ts=end + timedelta(seconds=1),
                provider="mock",
                revision=1,
                price_basis="raw",
            )
        ]

    # -- investor flow ------------------------------------------------------------
    def fetch_investor_flow(
        self, instrument: Instrument, start: date, end: date
    ) -> list[InvestorFlowRecord]:
        self._raise_if_failure()
        if start > end:
            raise ValueError(f"start {start} is after end {end}")
        base = self._PROFILE.get(instrument.instrument_id, (50000, 0.015, 0.0))[0]
        out: list[InvestorFlowRecord] = []
        day = start
        while day <= end:
            if _is_trading_day(day) and self._in_listing_window(instrument, day):
                rng = self._rng("flow", instrument.instrument_id, day.isoformat())
                scale = base * 200_000
                individual = round(float(rng.normal(0, scale)) / 1000) * 1000
                foreign = round(float(rng.normal(0, scale * 0.8)) / 1000) * 1000
                # Zero-sum construction: institution offsets the other two.
                amounts = {
                    "individual": individual,
                    "foreign": foreign,
                    "institution": -(individual + foreign),
                }
                for investor_class, amount in amounts.items():
                    out.append(
                        InvestorFlowRecord(
                            instrument_id=instrument.instrument_id,
                            day=day,
                            investor_class=investor_class,
                            net_buy_amount=Decimal(amount),
                            net_buy_volume=round(amount / base),
                            provider=self.name,
                            available_ts=_kst(day, 16),
                        )
                    )
            day += timedelta(days=1)
        return out

    # -- fundamentals ---------------------------------------------------------------
    @staticmethod
    def _corp_code(instrument_id: str) -> str:
        """Synthetic 8-digit corp code derived from the instrument id."""
        return f"{_hash_int('corp', instrument_id) % 100_000_000:08d}"

    def fetch_financials(
        self, instrument: Instrument, fiscal_year: int, report_code: str
    ) -> list[FinancialRecord]:
        self._raise_if_failure()
        if report_code not in _REPORTS:
            raise ValueError(f"unknown report_code {report_code!r}; valid: {', '.join(_REPORTS)}")
        month, day_of_month, lag_days, fraction = _REPORTS[report_code]
        period_end = date(fiscal_year, month, day_of_month)
        available = _kst(period_end + timedelta(days=lag_days), 18)
        base = self._PROFILE.get(instrument.instrument_id, (50000, 0.015, 0.0))[0]
        rng = self._rng("financials", instrument.instrument_id, fiscal_year, report_code)
        annual_revenue = base * 1_000_000 * float(rng.uniform(0.8, 1.2))
        annual_revenue *= 1 + 0.03 * (fiscal_year - 2024)
        revenue = annual_revenue * fraction * float(rng.uniform(0.95, 1.05))
        operating_income = revenue * float(rng.uniform(0.05, 0.18))
        net_income = operating_income * float(rng.uniform(0.65, 0.85))
        total_assets = annual_revenue * float(rng.uniform(1.0, 1.5))
        total_equity = total_assets * float(rng.uniform(0.35, 0.55))
        total_liabilities = total_assets - total_equity  # accounting identity
        lines = [
            ("IS", "ifrs-full_Revenue", "Revenue", revenue),
            ("IS", "dart_OperatingIncomeLoss", "Operating income", operating_income),
            ("IS", "ifrs-full_ProfitLoss", "Net income", net_income),
            ("BS", "ifrs-full_Assets", "Total assets", total_assets),
            ("BS", "ifrs-full_Equity", "Total equity", total_equity),
            ("BS", "ifrs-full_Liabilities", "Total liabilities", total_liabilities),
        ]
        return [
            FinancialRecord(
                instrument_id=instrument.instrument_id,
                corp_code=self._corp_code(instrument.instrument_id),
                fiscal_year=fiscal_year,
                report_code=report_code,
                statement=statement,
                account_id=account_id,
                account_name=account_name,
                amount=Decimal(str(round(amount, 2))),
                currency="KRW",
                period_end=period_end,
                available_ts=available,
                provider=self.name,
                fs_div="CFS",
            )
            for statement, account_id, account_name, amount in lines
        ]

    # -- disclosures ------------------------------------------------------------------
    def fetch_disclosures(
        self, instrument: Instrument, start: date, end: date
    ) -> list[DisclosureRecord]:
        self._raise_if_failure()
        if start > end:
            raise ValueError(f"start {start} is after end {end}")
        out: list[DisclosureRecord] = []
        year, month = start.year, start.month
        while (year, month) <= (end.year, end.month):
            rng = self._rng("disclosures", instrument.instrument_id, year, month)
            for j in range(int(rng.integers(0, 4))):  # 0–3 per month
                receipt = date(year, month, int(rng.integers(1, 29)))
                name = _DISCLOSURE_NAMES[int(rng.integers(0, len(_DISCLOSURE_NAMES)))]
                seq = int(rng.integers(0, 10000))
                if start <= receipt <= end:
                    out.append(
                        DisclosureRecord(
                            instrument_id=instrument.instrument_id,
                            corp_code=self._corp_code(instrument.instrument_id),
                            receipt_no=f"{receipt:%Y%m%d}{j:02d}{seq:04d}",
                            report_name=name,
                            receipt_date=receipt,
                            filer=f"{instrument.name} (mock)",
                            provider=self.name,
                            available_ts=_kst(receipt, 18),
                        )
                    )
            month += 1
            if month == 13:
                year, month = year + 1, 1
        return sorted(out, key=lambda r: (r.receipt_date, r.receipt_no))

    # -- corporate actions --------------------------------------------------------------
    def fetch_corporate_actions(
        self, instrument: Instrument, start: date, end: date
    ) -> list[CorporateActionRecord]:
        self._raise_if_failure()
        if start > end:
            raise ValueError(f"start {start} is after end {end}")
        base = self._PROFILE.get(instrument.instrument_id, (50000, 0.015, 0.0))[0]
        out: list[CorporateActionRecord] = []
        for year in range(start.year, end.year + 1):
            # Annual April dividend: every full-year range yields >= 1.
            rng = self._rng("dividend", instrument.instrument_id, year)
            dividend_day = _weekday_on_or_after(date(year, 4, 10 + int(rng.integers(0, 11))))
            cash = Decimal(str(round(base * float(rng.uniform(0.005, 0.03)), 2)))
            if start <= dividend_day <= end:
                out.append(
                    CorporateActionRecord(
                        instrument_id=instrument.instrument_id,
                        action_type="dividend",
                        effective_date=dividend_day,
                        provider=self.name,
                        cash_amount=cash,
                        detail="synthetic mock cash dividend",
                        available_ts=_kst(dividend_day - timedelta(days=30), 18),
                    )
                )
            # Occasional deterministic 2:1 split.
            if _hash_int(self.seed, instrument.instrument_id, year, "split") % 7 == 0:
                split_day = _weekday_on_or_after(
                    date(year, 7, 1 + _hash_int(self.seed, instrument.instrument_id, year) % 20)
                )
                if start <= split_day <= end:
                    out.append(
                        CorporateActionRecord(
                            instrument_id=instrument.instrument_id,
                            action_type="split",
                            effective_date=split_day,
                            provider=self.name,
                            ratio=2.0,
                            detail="synthetic mock 2:1 split",
                            available_ts=_kst(split_day - timedelta(days=30), 18),
                        )
                    )
        return sorted(out, key=lambda r: (r.effective_date, r.action_type))


def _weekday_on_or_after(day: date) -> date:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day
