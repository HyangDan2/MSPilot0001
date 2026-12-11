"""Common data-contract types (DATA_CONTRACT.md §1, §4).

Every observation carries event / received / available timestamps.
Prices are exact decimals (KRW); volumes are integers; codes are strings
preserving leading zeros. A score is a ranking signal — never a profit
probability.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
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
    """One strategy evaluation result (DATA_CONTRACT.md §4)."""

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


# Mock universe for B0.1 (deterministic synthetic data; clearly Mock, never Live).
MOCK_UNIVERSE: list[Instrument] = [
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
