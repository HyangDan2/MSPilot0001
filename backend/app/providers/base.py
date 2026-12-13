"""Common provider interface (PROVIDER_CONTRACT.md, WO-MSP-0002 §3.2).

Every adapter implements this contract and returns common records.
Engines never read provider-native formats and never depend on provider
names, auth schemes, or response fields. Capabilities an adapter does
not serve raise :class:`UnsupportedCapability`; they are never faked.
Live adapters refuse to call out without credentials
(:class:`ProviderNotConfigured`) — credentials arrive only at the Final
API Configuration Gate.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import UTC, date, datetime

from ..models import Bar, Instrument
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
    ProviderNotConfigured,
    ProviderStatus,
    RateLimitPolicy,
    UnsupportedCapability,
)
from .transport import HttpTransport, ProviderHttpClient, RateLimiter


class ProviderAdapter(ABC):
    name: str = "base"
    version: str = "0.2.0"
    data_kind: str = "live"

    def __init__(self, settings, transport: HttpTransport | None = None) -> None:
        self.settings = settings
        self._transport = transport
        self._client: ProviderHttpClient | None = None

    # -- identity / capability -------------------------------------------
    @abstractmethod
    def capabilities(self) -> list[CapabilityInfo]:
        """Declared capability matrix (supported + explicitly unsupported)."""

    def supports(self, capability: Capability) -> bool:
        return any(c.capability == capability and c.supported for c in self.capabilities())

    def require(self, capability: Capability) -> None:
        if not self.supports(capability):
            raise UnsupportedCapability(self.name, capability)

    def rate_limit_policy(self) -> RateLimitPolicy | None:
        return None

    def _rps(self, default: float) -> float:
        """Settings-UI rate-limit override (Stage 06) over adapter default."""
        overrides = getattr(self.settings, "rate_limit_overrides", None) or {}
        value = overrides.get(self.name)
        return float(value) if value else default

    def is_configured(self) -> bool:
        return True

    def status(self) -> dict:
        return ProviderStatus(
            provider=self.name,
            version=self.version,
            configured=self.is_configured(),
            data_kind=self.data_kind,
            capabilities=self.capabilities(),
            rate_limit=self.rate_limit_policy(),
            live_verified=False,
        ).to_dict()

    def health_check(self) -> HealthStatus:
        """Default: configuration state only, no network call. Adapters
        with a cheap authenticated probe override this; the probe must
        not run when unconfigured."""
        if not self.is_configured():
            return HealthStatus(
                self.name,
                "not_configured",
                False,
                datetime.now(UTC),
                "credentials not set (Final API Configuration Gate)",
                self.data_kind,
            )
        return HealthStatus(
            self.name,
            "ok",
            True,
            datetime.now(UTC),
            "configured; live behaviour UNVERIFIED until Live Integration Gate",
            self.data_kind,
        )

    # -- http plumbing for live adapters -----------------------------------
    @property
    def client(self) -> ProviderHttpClient:
        if self._client is None:
            transport = self._transport
            if transport is None:
                from .transport import HttpxTransport

                transport = HttpxTransport()
            policy = self.rate_limit_policy()
            limiter = RateLimiter(policy.requests_per_second, policy.burst) if policy else None
            self._client = ProviderHttpClient(self.name, transport, limiter)
        return self._client

    def require_configured(self) -> None:
        if not self.is_configured():
            raise ProviderNotConfigured(
                self.name,
                "credentials are not set; live calls are refused until the "
                "Final API Configuration Gate",
            )

    # -- data surface --------------------------------------------------------
    @abstractmethod
    def list_instruments(self) -> list[Instrument]:
        """Instrument master this provider can serve ([] if unavailable)."""

    def instrument_history(self, instrument_id: str) -> list[InstrumentHistoryRecord]:
        raise UnsupportedCapability(self.name, Capability.INSTRUMENT_HISTORY)

    @abstractmethod
    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        """One trading day of bars for one instrument (common record)."""

    def fetch_bars_range(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> list[Bar]:
        """Bars for [start, end]. Default: per-day loop over weekdays;
        adapters with range endpoints override for efficiency."""
        from datetime import timedelta

        out: list[Bar] = []
        day = start
        while day <= end:
            if day.weekday() < 5:
                out.extend(self.fetch_bars(instrument, interval, day))
            day += timedelta(days=1)
        return out

    def fetch_index_bars(self, index_code: str, interval: str, day: date) -> list[Bar]:
        raise UnsupportedCapability(self.name, Capability.INDEX_BARS)

    def fetch_investor_flow(
        self, instrument: Instrument, start: date, end: date
    ) -> list[InvestorFlowRecord]:
        raise UnsupportedCapability(self.name, Capability.INVESTOR_FLOW)

    def fetch_financials(
        self, instrument: Instrument, fiscal_year: int, report_code: str
    ) -> list[FinancialRecord]:
        raise UnsupportedCapability(self.name, Capability.FUNDAMENTALS)

    def fetch_disclosures(
        self, instrument: Instrument, start: date, end: date
    ) -> list[DisclosureRecord]:
        raise UnsupportedCapability(self.name, Capability.DISCLOSURES)

    def fetch_corporate_actions(
        self, instrument: Instrument, start: date, end: date
    ) -> list[CorporateActionRecord]:
        raise UnsupportedCapability(self.name, Capability.CORPORATE_ACTIONS)

    def market_session(self, day: date) -> MarketSession:
        """Default KRX regular session calendar (weekday rule). Adapters
        with an official holiday calendar override; the weekday rule is
        an approximation and is labelled as such."""
        trading = day.weekday() < 5
        return MarketSession(
            day=day,
            is_trading_day=trading,
            open_kst="09:00" if trading else None,
            close_kst="15:30" if trading else None,
            provider=self.name,
            note="weekday rule approximation; official holiday calendar UNVERIFIED",
        )
