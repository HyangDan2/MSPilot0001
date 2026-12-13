"""Provider contract (WO-MSP-0002 §3.2, PROVIDER_CONTRACT.md).

Every external data source implements this contract; core engines depend
only on these types, never on provider names, auth schemes, or
provider-native response fields. Capabilities a provider does not serve
are declared ``unsupported`` and raise :class:`UnsupportedCapability`
instead of returning fabricated data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum


class Capability(StrEnum):
    INSTRUMENT_MASTER = "instrument_master"
    INSTRUMENT_HISTORY = "instrument_history"
    HISTORICAL_BARS = "historical_bars"
    INTRADAY_BARS = "intraday_bars"
    INDEX_BARS = "index_bars"
    MARKET_SESSION = "market_session"
    FUNDAMENTALS = "fundamentals"
    DISCLOSURES = "disclosures"
    INVESTOR_FLOW = "investor_flow"
    CORPORATE_ACTIONS = "corporate_actions"


class ErrorKind(StrEnum):
    NOT_CONFIGURED = "not_configured"
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    NETWORK = "network"
    PAGINATION = "pagination"
    UNSUPPORTED = "unsupported"
    INVALID_RESPONSE = "invalid_response"
    PROVIDER_ERROR = "provider_error"


class ProviderError(Exception):
    """Normalized provider failure. ``retryable`` drives the retry policy."""

    kind = ErrorKind.PROVIDER_ERROR
    retryable = False

    def __init__(self, provider: str, message: str, *, code: str = "") -> None:
        super().__init__(f"[{provider}:{self.kind}] {message}")
        self.provider = provider
        self.message = message
        self.code = code

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "kind": str(self.kind),
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }


class ProviderNotConfigured(ProviderError):
    kind = ErrorKind.NOT_CONFIGURED


class ProviderAuthError(ProviderError):
    kind = ErrorKind.AUTH


class ProviderRateLimitError(ProviderError):
    kind = ErrorKind.RATE_LIMIT
    retryable = True

    def __init__(
        self, provider: str, message: str, *, code: str = "", retry_after: float | None = None
    ):
        super().__init__(provider, message, code=code)
        self.retry_after = retry_after


class ProviderTimeoutError(ProviderError):
    kind = ErrorKind.TIMEOUT
    retryable = True


class ProviderNetworkError(ProviderError):
    kind = ErrorKind.NETWORK
    retryable = True


class ProviderPaginationError(ProviderError):
    kind = ErrorKind.PAGINATION


class UnsupportedCapability(ProviderError):
    kind = ErrorKind.UNSUPPORTED

    def __init__(self, provider: str, capability: Capability | str) -> None:
        super().__init__(provider, f"capability not supported: {capability}")
        self.capability = str(capability)


class ProviderInvalidResponse(ProviderError):
    kind = ErrorKind.INVALID_RESPONSE


@dataclass(frozen=True)
class CapabilityInfo:
    capability: Capability
    supported: bool
    intervals: tuple[str, ...] = ()
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "capability": str(self.capability),
            "supported": self.supported,
            "intervals": list(self.intervals),
            "notes": self.notes,
        }


@dataclass(frozen=True)
class RateLimitPolicy:
    """Declared call budget. ``requests_per_second`` is enforced locally by
    the transport rate limiter; ``daily_quota`` is recorded for planning
    and surfaced in status (enforcement is provider-side)."""

    requests_per_second: float
    burst: int = 1
    daily_quota: int | None = None
    notes: str = ""

    def to_dict(self) -> dict:
        return {
            "requests_per_second": self.requests_per_second,
            "burst": self.burst,
            "daily_quota": self.daily_quota,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class HealthStatus:
    provider: str
    state: str  # ok | not_configured | auth_failed | unreachable | degraded
    configured: bool
    checked_at: datetime
    detail: str = ""
    data_kind: str = "live"

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "state": self.state,
            "configured": self.configured,
            "checked_at": self.checked_at.isoformat(),
            "detail": self.detail,
            "data_kind": self.data_kind,
        }


@dataclass(frozen=True)
class MarketSession:
    day: date
    is_trading_day: bool
    open_kst: str | None  # "09:00"
    close_kst: str | None  # "15:30"
    provider: str
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "day": self.day.isoformat(),
            "is_trading_day": self.is_trading_day,
            "open_kst": self.open_kst,
            "close_kst": self.close_kst,
            "provider": self.provider,
            "note": self.note,
        }


@dataclass(frozen=True)
class InstrumentHistoryRecord:
    """Listing / delisting / market-transfer / identity-change event."""

    instrument_id: str
    isin: str | None
    event_type: str  # listed | delisted | market_transfer | isin_change | name_change
    effective_date: date
    market_from: str = ""
    market_to: str = ""
    provider: str = ""
    detail: str = ""


@dataclass(frozen=True)
class InvestorFlowRecord:
    """Net buying by investor class for one instrument/day (KRW, shares)."""

    instrument_id: str
    day: date
    investor_class: str  # individual | foreign | institution | pension | etc.
    net_buy_amount: Decimal | None
    net_buy_volume: int | None
    provider: str
    available_ts: datetime | None = None
    revision: int = 1
    dataset_id: str = ""

    @property
    def data_kind(self) -> str:
        return "mock" if self.provider == "mock" else "live"


@dataclass(frozen=True)
class FinancialRecord:
    """One financial-statement account line, point-in-time by filing date.

    ``period_end`` is the accounting period end; ``available_ts`` is when
    the filing became public (receipt date). Backtests must key on
    ``available_ts`` — using period_end would leak future information.
    """

    instrument_id: str
    corp_code: str
    fiscal_year: int
    report_code: str  # 11011 annual, 11012 half, 11013 Q1, 11014 Q3
    statement: str  # BS | IS | CIS | CF | SCE
    account_id: str
    account_name: str
    amount: Decimal | None
    currency: str
    period_end: date
    available_ts: datetime | None
    provider: str
    fs_div: str = "CFS"  # CFS consolidated / OFS separate
    revision: int = 1
    dataset_id: str = ""

    @property
    def data_kind(self) -> str:
        return "mock" if self.provider == "mock" else "live"


@dataclass(frozen=True)
class DisclosureRecord:
    instrument_id: str
    corp_code: str
    receipt_no: str
    report_name: str
    receipt_date: date
    filer: str
    provider: str
    available_ts: datetime | None = None
    dataset_id: str = ""

    @property
    def data_kind(self) -> str:
        return "mock" if self.provider == "mock" else "live"


@dataclass(frozen=True)
class CorporateActionRecord:
    instrument_id: str
    action_type: str  # split | reverse_split | dividend | rights_issue | merger | ...
    effective_date: date
    provider: str
    ratio: float | None = None
    cash_amount: Decimal | None = None
    detail: str = ""
    available_ts: datetime | None = None
    dataset_id: str = ""

    @property
    def data_kind(self) -> str:
        return "mock" if self.provider == "mock" else "live"


@dataclass
class ProviderStatus:
    provider: str
    version: str
    configured: bool
    data_kind: str
    capabilities: list[CapabilityInfo] = field(default_factory=list)
    rate_limit: RateLimitPolicy | None = None
    live_verified: bool = False  # True only after Live Integration Gate

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "version": self.version,
            "configured": self.configured,
            "data_kind": self.data_kind,
            "capabilities": [c.to_dict() for c in self.capabilities],
            "rate_limit": self.rate_limit.to_dict() if self.rate_limit else None,
            "live_verified": self.live_verified,
        }
