"""KRX Open API adapter (WO-MSP-0002 Stage 02, B0.2 Data Platform).

Implements the frozen provider contract against the KRX Open API
(한국거래소 Open API, https://openapi.krx.co.kr) official specification:

- Base URL ``https://data-dbg.krx.co.kr/svc/apis``; every call is a GET
  with header ``AUTH_KEY: <key>`` and query parameter ``basDd=YYYYMMDD``
  (기준일자). Responses are JSON ``{"OutBlock_1": [row, ...]}`` where all
  values are strings and numbers may contain thousands separators.
- Daily trading info is whole-market-per-day: ``sto/stk_bydd_trd``
  (KOSPI), ``sto/ksq_bydd_trd`` (KOSDAQ), ``sto/knx_bydd_trd`` (KONEX).
- Instrument base info is a per-day snapshot: ``sto/stk_isu_base_info``,
  ``sto/ksq_isu_base_info``, ``sto/knx_isu_base_info``.
- Index daily: ``idx/kospi_dd_trd``, ``idx/kosdaq_dd_trd``,
  ``idx/krx_dd_trd`` (the KRX-series endpoint is not mapped yet; see
  ``INDEX_ENDPOINTS``).

Access model: an AUTH_KEY alone is not enough — KRX requires a separate
per-service usage approval (서비스별 이용신청 승인) for each API service
before calls succeed. That approval is provider-side state this adapter
cannot see; an unapproved service surfaces as an auth error.

Live behaviour is UNVERIFIED: no key exists yet, so this adapter is
exercised only against spec-shaped fixtures through MockTransport.
Nothing here has been confirmed against the real service.

Point-in-time rule: KRX publishes day D's daily data after 08:00 KST on
day D+1 (documented behaviour), so daily/weekly/index bars carry
``available_ts = D+1 08:00 KST`` even when ``received_ts`` is earlier.
Backtests keying on ``available_ts`` therefore cannot see a bar before
the morning after its trading day.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from ..models import Bar, Instrument
from .base import ProviderAdapter
from .contract import (
    Capability,
    CapabilityInfo,
    HealthStatus,
    ProviderAuthError,
    ProviderError,
    ProviderInvalidResponse,
    ProviderNetworkError,
    ProviderRateLimitError,
    RateLimitPolicy,
    UnsupportedCapability,
)
from .transport import HttpRequest, HttpResponse, HttpTransport, ProviderHttpClient, RateLimiter

KST = timezone(timedelta(hours=9))
BASE_URL = "https://data-dbg.krx.co.kr/svc/apis"

# Market -> endpoint path suffix (official service names).
BASE_INFO_ENDPOINTS = {
    "KOSPI": "sto/stk_isu_base_info",
    "KOSDAQ": "sto/ksq_isu_base_info",
    "KONEX": "sto/knx_isu_base_info",
}
DAILY_ENDPOINTS = {
    "KOSPI": "sto/stk_bydd_trd",
    "KOSDAQ": "sto/ksq_bydd_trd",
    "KONEX": "sto/knx_bydd_trd",
}
# Platform index_code -> (endpoint, IDX_NM match tokens). The headline
# index is selected by exact IDX_NM match first (e.g. "코스피" must not
# resolve to "코스피 200"); otherwise the first row whose IDX_NM contains
# a token wins. KRX300 ("1028", idx/krx_dd_trd) is intentionally not
# mapped until its IDX_NM values are live-verified.
INDEX_ENDPOINTS = {
    "0001": ("idx/kospi_dd_trd", ("코스피", "KOSPI")),
    "1001": ("idx/kosdaq_dd_trd", ("코스닥", "KOSDAQ")),
}

# list_instruments()/health probe step back at most this many days when
# the requested basDd returns no rows (weekend / holiday / pre-publish).
MAX_STEP_BACK_DAYS = 7

_APPROVAL_NOTE = (
    "requires AUTH_KEY plus per-service usage approval on the KRX Open API "
    "portal; live behaviour UNVERIFIED (no key issued yet)"
)


def _bas_dd(day: date) -> str:
    return day.strftime("%Y%m%d")


def _parse_decimal(value: object, field: str) -> Decimal | None:
    """KRX numeric string -> Decimal. Empty/'-' means absent (None);
    anything unparseable is an invalid response, never silently zero."""
    if value is None:
        return None
    text = str(value).replace(",", "").strip()
    if text in ("", "-"):
        return None
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ProviderInvalidResponse("krx", f"field {field} is not numeric: {value!r}") from exc


def _require_decimal(value: object, field: str) -> Decimal:
    parsed = _parse_decimal(value, field)
    if parsed is None:
        raise ProviderInvalidResponse("krx", f"required field {field} is empty")
    return parsed


def _parse_int(value: object, field: str) -> int | None:
    parsed = _parse_decimal(value, field)
    return None if parsed is None else int(parsed)


def _parse_yyyymmdd(value: object) -> date | None:
    text = str(value or "").replace("-", "").strip()
    if len(text) != 8 or not text.isdigit():
        return None
    try:
        return date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None


class KrxAdapter(ProviderAdapter):
    """KRX Open API: instrument master snapshots + daily/weekly bars.

    Whole-market-per-day endpoints mean one HTTP call serves every
    instrument of a market for a day; responses are cached per
    (endpoint, basDd) in the instance so universe collection does not
    refetch per instrument. The cache is intentionally unbounded within
    the instance lifetime — callers collecting long histories should use
    a fresh adapter per collection run.
    """

    name = "krx"
    version = "0.2.0"

    def __init__(
        self,
        settings,
        transport: HttpTransport | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        super().__init__(settings, transport)
        # Injectable clock (aware datetime) for received_ts / "today KST"
        # and sleep for retry/rate-limit waits; both exist for tests.
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleep = sleep or time.sleep
        self._rows_cache: dict[tuple[str, str], list[dict]] = {}
        self._snapshot_cache: dict[date, list[Instrument]] = {}

    # -- identity / capability -------------------------------------------
    def is_configured(self) -> bool:
        return bool((getattr(self.settings, "krx_api_key", "") or "").strip())

    def capabilities(self) -> list[CapabilityInfo]:
        return [
            CapabilityInfo(
                Capability.INSTRUMENT_MASTER,
                True,
                notes=(
                    "per-basDd snapshot from sto/*_isu_base_info (KOSPI/KOSDAQ/KONEX); "
                    + _APPROVAL_NOTE
                ),
            ),
            CapabilityInfo(
                Capability.INSTRUMENT_HISTORY,
                False,
                notes=(
                    "KRX base info is snapshot-only; listing/delisting history is "
                    "derived platform-side by diffing instrument_snapshot(day) "
                    "across basDd values"
                ),
            ),
            CapabilityInfo(
                Capability.HISTORICAL_BARS,
                True,
                intervals=("1d", "1w"),
                notes=(
                    "whole-market daily endpoints sto/*_bydd_trd; 1w aggregated "
                    "client-side from daily bars; available_ts = next day 08:00 KST "
                    "(KRX publication delay); " + _APPROVAL_NOTE
                ),
            ),
            CapabilityInfo(
                Capability.INTRADAY_BARS,
                False,
                notes="KRX Open API daily services only; no intraday bars",
            ),
            CapabilityInfo(
                Capability.INDEX_BARS,
                True,
                intervals=("1d", "1w"),
                notes=(
                    "idx/kospi_dd_trd (0001), idx/kosdaq_dd_trd (1001); KRX300 "
                    "(1028) unmapped until IDX_NM values are live-verified; " + _APPROVAL_NOTE
                ),
            ),
            CapabilityInfo(
                Capability.MARKET_SESSION,
                False,
                notes="no official holiday calendar service mapped; weekday-rule "
                "fallback from the base adapter applies",
            ),
            CapabilityInfo(
                Capability.FUNDAMENTALS,
                False,
                notes="not served by the mapped KRX services (DART is the source)",
            ),
            CapabilityInfo(
                Capability.DISCLOSURES,
                False,
                notes="not served by the mapped KRX services (DART is the source)",
            ),
            CapabilityInfo(
                Capability.INVESTOR_FLOW,
                False,
                notes="investor-class flow is not part of the mapped KRX services",
            ),
            CapabilityInfo(
                Capability.CORPORATE_ACTIONS,
                False,
                notes="not served by the mapped KRX services",
            ),
        ]

    def rate_limit_policy(self) -> RateLimitPolicy:
        # Documented KRX quota: 10,000 calls/day. No per-second limit is
        # documented; 5 req/s is a conservative local policy (UNVERIFIED).
        return RateLimitPolicy(
            requests_per_second=self._rps(5.0),
            burst=1,
            daily_quota=10_000,
            notes="10,000 calls/day documented; 5 req/s local policy UNVERIFIED",
        )

    @property
    def client(self) -> ProviderHttpClient:
        # Same plumbing as the base adapter, plus the injectable sleep so
        # retry/rate-limit waits are testable without real delays.
        if self._client is None:
            transport = self._transport
            if transport is None:
                from .transport import HttpxTransport

                transport = HttpxTransport()
            policy = self.rate_limit_policy()
            limiter = RateLimiter(policy.requests_per_second, policy.burst, sleep=self._sleep)
            self._client = ProviderHttpClient(self.name, transport, limiter, sleep=self._sleep)
        return self._client

    def health_check(self) -> HealthStatus:
        if not self.is_configured():
            return super().health_check()  # not_configured, no network
        today = self._clock().astimezone(KST).date()
        try:
            for offset in range(MAX_STEP_BACK_DAYS + 1):
                day = today - timedelta(days=offset)
                rows = self._get_rows(BASE_INFO_ENDPOINTS["KOSPI"], day)
                if rows:
                    return HealthStatus(
                        self.name,
                        "ok",
                        True,
                        self._clock(),
                        f"probe sto/stk_isu_base_info basDd={_bas_dd(day)} "
                        f"returned {len(rows)} rows; live behaviour UNVERIFIED",
                        self.data_kind,
                    )
        except ProviderAuthError as exc:
            return HealthStatus(
                self.name, "auth_failed", True, self._clock(), str(exc), self.data_kind
            )
        except ProviderError as exc:
            return HealthStatus(
                self.name, "unreachable", True, self._clock(), str(exc), self.data_kind
            )
        return HealthStatus(
            self.name,
            "degraded",
            True,
            self._clock(),
            f"probe returned no rows for basDd within {MAX_STEP_BACK_DAYS} days",
            self.data_kind,
        )

    # -- HTTP plumbing -----------------------------------------------------
    def _get_rows(self, endpoint: str, day: date) -> list[dict]:
        """Rows for one (endpoint, basDd), cached in the instance.

        Empty OutBlock_1 (non-trading day / not yet published) is a valid
        empty result and is cached too. Errors are never cached.
        """
        key = (endpoint, _bas_dd(day))
        if key in self._rows_cache:
            return self._rows_cache[key]
        request = HttpRequest(
            method="GET",
            url=f"{BASE_URL}/{endpoint}",
            headers={"AUTH_KEY": self.settings.krx_api_key.strip()},
            params={"basDd": _bas_dd(day)},
        )
        rows = self.client.execute(request, self._classify)
        self._rows_cache[key] = rows
        return rows

    def _classify(self, response: HttpResponse) -> list[dict]:
        status = response.status_code
        if status in (401, 403):
            # 401: key missing/invalid. 403: treated as auth too — an
            # unapproved service is the expected cause (UNVERIFIED which
            # status KRX returns for that case).
            raise ProviderAuthError(
                self.name,
                f"HTTP {status}: AUTH_KEY missing/invalid or service not "
                "approved for this key (per-service approval required)",
                code=str(status),
            )
        if status == 429:
            raise ProviderRateLimitError(
                self.name,
                "HTTP 429: KRX rate limit / daily quota exceeded",
                code="429",
                retry_after=self._retry_after(response),
            )
        if status >= 500:
            # Mapped to ProviderNetworkError (retryable) so the shared
            # retry policy applies to transient KRX-side failures.
            raise ProviderNetworkError(
                self.name, f"HTTP {status}: KRX server error", code=str(status)
            )
        if status != 200:
            raise ProviderError(self.name, f"unexpected HTTP {status}", code=str(status))
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderInvalidResponse(self.name, f"response is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("OutBlock_1"), list):
            raise ProviderInvalidResponse(self.name, "response JSON has no OutBlock_1 row list")
        rows = payload["OutBlock_1"]
        if not all(isinstance(row, dict) for row in rows):
            raise ProviderInvalidResponse(self.name, "OutBlock_1 rows are not objects")
        return rows

    @staticmethod
    def _retry_after(response: HttpResponse) -> float | None:
        raw = response.header("Retry-After")
        if raw is None:
            return None
        try:
            return max(float(raw), 0.0)
        except ValueError:
            return None  # HTTP-date form not parsed; default backoff applies

    # -- instrument master ---------------------------------------------------
    def list_instruments(self) -> list[Instrument]:
        """Latest available instrument master across KOSPI/KOSDAQ/KONEX.

        Unconfigured: returns [] with no network call (Stage 01
        compatibility — live providers never substitute another universe,
        and listing must not raise). Configured: fetches today's (KST)
        snapshot, stepping back up to 7 days while snapshots are empty
        (weekend/holiday/pre-publish). Returns [] if every stepped-back
        snapshot is empty.
        """
        if not self.is_configured():
            return []
        today = self._clock().astimezone(KST).date()
        for offset in range(MAX_STEP_BACK_DAYS + 1):
            instruments = self.instrument_snapshot(today - timedelta(days=offset))
            if instruments:
                return instruments
        return []

    def instrument_snapshot(self, day: date) -> list[Instrument]:
        """Instrument master as of one basDd (public extra method).

        KRX base info is snapshot-only, so instrument history is derived
        platform-side by diffing snapshots across days; this is the
        primitive for that diffing. Cached per day in the instance.
        Raises ProviderNotConfigured when unconfigured.
        """
        self.require_configured()
        if day in self._snapshot_cache:
            return list(self._snapshot_cache[day])
        merged: list[Instrument] = []
        seen: set[str] = set()
        for market, endpoint in BASE_INFO_ENDPOINTS.items():
            for row in self._get_rows(endpoint, day):
                instrument = self._to_instrument(row, market)
                if instrument.instrument_id in seen:
                    continue  # same code in two markets same day: keep first
                seen.add(instrument.instrument_id)
                merged.append(instrument)
        self._snapshot_cache[day] = merged
        return list(merged)

    @staticmethod
    def _to_instrument(row: dict, market: str) -> Instrument:
        short_code = str(row.get("ISU_SRT_CD") or "").strip()
        if not short_code:
            raise ProviderInvalidResponse("krx", "base-info row without ISU_SRT_CD")
        return Instrument(
            instrument_id=short_code,
            isin=str(row.get("ISU_CD") or "").strip() or None,
            ticker=short_code,
            name=str(row.get("ISU_ABBRV") or row.get("ISU_NM") or "").strip(),
            exchange="KRX",
            market=market,
            sector=str(row.get("SECT_TP_NM") or "").strip(),
            listed_date=_parse_yyyymmdd(row.get("LIST_DD")),
            par_value=_parse_decimal(row.get("PARVAL"), "PARVAL"),
            listed_shares=_parse_int(row.get("LIST_SHRS"), "LIST_SHRS"),
        )

    # -- bars ------------------------------------------------------------------
    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        if interval not in ("1d", "1w"):
            raise self._unsupported_interval(interval)
        self.require_configured()
        if interval == "1w":
            monday = day - timedelta(days=day.weekday())
            daily = self.fetch_bars_range(instrument, "1d", monday, monday + timedelta(days=6))
            return [self._aggregate_weekly(daily)] if daily else []
        endpoint = DAILY_ENDPOINTS.get(instrument.market)
        if endpoint is None:
            raise ValueError(
                f"krx: unknown market {instrument.market!r} for instrument "
                f"{instrument.instrument_id}; expected one of {sorted(DAILY_ENDPOINTS)}"
            )
        for row in self._get_rows(endpoint, day):
            if str(row.get("ISU_CD") or "").strip() == instrument.instrument_id:
                return [self._to_daily_bar(row, instrument, day)]
        # Missing row = halted / delisted / not listed that day: valid empty.
        return []

    def fetch_bars_range(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> list[Bar]:
        """Weekday loop reusing the (endpoint, basDd) cache. For 1w, one
        whole-week (Mon-Sun) aggregate per week overlapping [start, end]."""
        if interval not in ("1d", "1w"):
            raise self._unsupported_interval(interval)
        self.require_configured()
        if interval == "1w":
            out: list[Bar] = []
            monday = start - timedelta(days=start.weekday())
            while monday <= end:
                out.extend(self.fetch_bars(instrument, "1w", monday))
                monday += timedelta(days=7)
            return out
        out = []
        day = start
        while day <= end:
            if day.weekday() < 5:
                out.extend(self.fetch_bars(instrument, "1d", day))
            day += timedelta(days=1)
        return out

    def fetch_index_bars(self, index_code: str, interval: str, day: date) -> list[Bar]:
        """Daily/weekly index bar. Codes: "0001" KOSPI, "1001" KOSDAQ.

        Unknown codes raise ValueError (KRX300 "1028" is deliberately
        unmapped until live-verified). A missing index row (non-trading
        day) is a valid empty result.
        """
        if interval not in ("1d", "1w"):
            raise self._unsupported_interval(interval)
        if index_code not in INDEX_ENDPOINTS:
            raise ValueError(
                f"krx: unknown index_code {index_code!r}; supported: {sorted(INDEX_ENDPOINTS)}"
            )
        self.require_configured()
        if interval == "1w":
            monday = day - timedelta(days=day.weekday())
            daily: list[Bar] = []
            for offset in range(5):
                daily.extend(
                    self.fetch_index_bars(index_code, "1d", monday + timedelta(days=offset))
                )
            return [self._aggregate_weekly(daily)] if daily else []
        endpoint, tokens = INDEX_ENDPOINTS[index_code]
        row = self._select_index_row(self._get_rows(endpoint, day), tokens)
        if row is None:
            return []
        return [self._to_index_bar(row, index_code, day)]

    @staticmethod
    def _select_index_row(rows: list[dict], tokens: tuple[str, ...]) -> dict | None:
        names = [(str(row.get("IDX_NM") or "").strip(), row) for row in rows]
        for name, row in names:  # exact headline name first (코스피 != 코스피 200)
            if name.upper() in {token.upper() for token in tokens}:
                return row
        for name, row in names:
            if any(token.upper() in name.upper() for token in tokens):
                return row
        return None

    def _unsupported_interval(self, interval: str) -> UnsupportedCapability:
        if interval in ("1m", "5m"):
            return UnsupportedCapability(self.name, Capability.INTRADAY_BARS)
        return UnsupportedCapability(self.name, f"interval:{interval}")

    # -- bar construction --------------------------------------------------------
    def _bar_times(self, day: date) -> tuple[datetime, datetime]:
        """(bar_start, available_ts) in UTC for a trading day.

        bar_start = 09:00 KST on the day; available_ts = 08:00 KST the
        next day (KRX publishes prior-day data after 08:00 next morning).
        """
        bar_start = datetime(day.year, day.month, day.day, 9, 0, tzinfo=KST).astimezone(UTC)
        nxt = day + timedelta(days=1)
        available = datetime(nxt.year, nxt.month, nxt.day, 8, 0, tzinfo=KST).astimezone(UTC)
        return bar_start, available

    def _to_daily_bar(self, row: dict, instrument: Instrument, day: date) -> Bar:
        bar_start, available = self._bar_times(day)
        open_ = _require_decimal(row.get("TDD_OPNPRC"), "TDD_OPNPRC")
        high = _require_decimal(row.get("TDD_HGPRC"), "TDD_HGPRC")
        low = _require_decimal(row.get("TDD_LWPRC"), "TDD_LWPRC")
        close = _require_decimal(row.get("TDD_CLSPRC"), "TDD_CLSPRC")
        flags = ("zero_ohlc",) if 0 in (open_, high, low, close) else ()
        return Bar(
            instrument_id=instrument.instrument_id,
            isin=instrument.isin,
            ticker=instrument.ticker or instrument.instrument_id,
            exchange="KRX",
            market=instrument.market,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=_parse_int(row.get("ACC_TRDVOL"), "ACC_TRDVOL") or 0,
            amount=_parse_decimal(row.get("ACC_TRDVAL"), "ACC_TRDVAL"),
            interval="1d",
            bar_start=bar_start,
            event_ts=bar_start,
            received_ts=self._clock(),
            available_ts=available,
            provider=self.name,
            price_basis="raw",
            quality_flags=flags,
        )

    def _to_index_bar(self, row: dict, index_code: str, day: date) -> Bar:
        bar_start, available = self._bar_times(day)
        return Bar(
            instrument_id=index_code,
            isin=None,
            ticker=index_code,
            exchange="KRX",
            market="INDEX",
            open=_require_decimal(row.get("OPNPRC_IDX"), "OPNPRC_IDX"),
            high=_require_decimal(row.get("HGPRC_IDX"), "HGPRC_IDX"),
            low=_require_decimal(row.get("LWPRC_IDX"), "LWPRC_IDX"),
            close=_require_decimal(row.get("CLSPRC_IDX"), "CLSPRC_IDX"),
            volume=_parse_int(row.get("ACC_TRDVOL"), "ACC_TRDVOL") or 0,
            amount=_parse_decimal(row.get("ACC_TRDVAL"), "ACC_TRDVAL"),
            interval="1d",
            bar_start=bar_start,
            event_ts=bar_start,
            received_ts=self._clock(),
            available_ts=available,
            provider=self.name,
            price_basis="raw",
        )

    def _aggregate_weekly(self, daily: list[Bar]) -> Bar:
        """Mon-Sun week aggregate of daily bars (bar_start Monday 09:00 KST)."""
        first, last = daily[0], daily[-1]
        monday = first.bar_start.astimezone(KST).date()
        monday -= timedelta(days=monday.weekday())
        bar_start, _ = self._bar_times(monday)
        amounts = [bar.amount for bar in daily if bar.amount is not None]
        flags = tuple(sorted({flag for bar in daily for flag in bar.quality_flags}))
        return Bar(
            instrument_id=first.instrument_id,
            isin=first.isin,
            ticker=first.ticker,
            exchange=first.exchange,
            market=first.market,
            open=first.open,
            high=max(bar.high for bar in daily),
            low=min(bar.low for bar in daily),
            close=last.close,
            volume=sum(bar.volume for bar in daily),
            amount=sum(amounts, Decimal(0)) if amounts else None,
            interval="1w",
            bar_start=bar_start,
            event_ts=bar_start,
            received_ts=max(bar.received_ts for bar in daily),
            # Usable only once the last constituent day is published.
            available_ts=max(
                (bar.available_ts for bar in daily if bar.available_ts is not None),
                default=None,
            ),
            provider=self.name,
            price_basis="raw",
            quality_flags=flags,
        )
