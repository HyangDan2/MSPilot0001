"""Common data-contract types (DATA_CONTRACT.md §1, §4).

Every observation carries event / received / available timestamps.
Prices are exact decimals (KRW); volumes are integers; codes are strings
preserving leading zeros. A score is a ranking signal — never a profit
probability.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class Instrument:
    instrument_id: str  # KRX stock code, e.g. "005930"
    isin: str | None
    ticker: str
    name: str
    exchange: str = "KRX"
    market: str = "KOSPI"  # KOSPI / KOSDAQ / KONEX
    sector: str = ""
    listed_date: date | None = None
    delisted_date: date | None = None
    par_value: Decimal | None = None
    listed_shares: int | None = None


@dataclass(frozen=True)
class Bar:
    """One common quote record (one bar of one instrument)."""

    instrument_id: str
    isin: str | None
    ticker: str
    exchange: str
    market: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    amount: Decimal | None
    interval: str  # 1m / 5m / 1d / 1w / 1M
    bar_start: datetime  # UTC
    event_ts: datetime  # UTC, when the market event happened
    received_ts: datetime  # UTC, when this server received the observation
    available_ts: datetime | None  # UTC, when usable for decisions; None until confirmed
    provider: str  # mock / kis / kiwoom / krx / dart / pykrx
    revision: int = 1
    dataset_id: str = ""
    price_basis: str = "raw"  # raw / adjusted — never mixed in one series
    quality_flags: tuple[str, ...] = ()

    @property
    def data_kind(self) -> str:
        """Mock/Live isolation tag (WO-MSP-0002 §3.4)."""
        return "mock" if self.provider == "mock" else "live"

    def content_hash(self) -> str:
        """Hash of the bar's market content (dedup: same content => no insert)."""
        import hashlib

        payload = "|".join(
            [
                self.instrument_id,
                self.interval,
                self.bar_start.isoformat(),
                str(self.open),
                str(self.high),
                str(self.low),
                str(self.close),
                str(self.volume),
                str(self.amount),
                self.price_basis,
            ]
        )
        return hashlib.sha256(payload.encode()).hexdigest()


@dataclass
class StrategyResult:
    """One strategy evaluation result (DATA_CONTRACT.md §4).

    Identity fields (WO-MSP-0002 §3.4 Mock/Live isolation): every signal
    carries dataset, provider, data kind, input revision, experiment,
    and strategy version so Mock results can never pass as Live.
    """

    instrument_id: str
    strategy_id: str
    strategy_version: str
    evaluated_at: datetime  # UTC decision time
    dataset_id: str
    signal: str  # BUY / SELL / HOLD / WITHHELD
    score: float  # ranking signal in [-100, 100]; NEVER a profit probability
    rationale: str
    withheld_reason: str | None = None
    features: dict = field(default_factory=dict)
    provider: str = ""
    data_kind: str = ""  # mock | live
    revision: int = 0  # max input bar revision used
    experiment_id: str = ""
    policy: str = ""
