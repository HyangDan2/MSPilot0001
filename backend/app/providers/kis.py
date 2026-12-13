"""KIS (Korea Investment & Securities) Open API adapter — Stage 02 (B0.2).

Implemented against the official KIS Open API specification facts below.
Live behaviour is UNVERIFIED: no credentials exist yet, none are requested
here, and every code path is exercised only through ``MockTransport`` with
spec-shaped fixtures until the Final API Configuration Gate / Live
Integration Gate. ``status()`` therefore reports ``live_verified=False``.

Spec facts used (KIS Open API docs, domestic-stock quotations):

- Base URLs: real ``https://openapi.koreainvestment.com:9443``, paper
  (모의투자) ``https://openapivts.koreainvestment.com:29443``;
  ``settings.kis_paper`` selects.
- OAuth token: ``POST /oauth2/tokenP`` JSON
  ``{grant_type: "client_credentials", appkey, appsecret}`` ->
  ``{access_token, token_type: "Bearer", expires_in, ...}``. The token is
  cached until expiry (60s safety margin) and re-issued on expiry or once
  after an auth error.
- Common headers: ``authorization: Bearer <token>``, ``appkey``,
  ``appsecret``, ``tr_id``, ``custtype: P``, ``tr_cont`` ("" first /
  "N" continuation). Response header ``tr_cont`` "F"/"M" means more pages,
  "D"/"E" means last page. This adapter paginates chart endpoints by
  moving the date/hour cursor backwards (each page is a fresh query, so
  request ``tr_cont`` stays ""), and treats a response ``tr_cont`` of
  "F"/"M" as a continuation signal.
- Daily/weekly/monthly bars: ``GET .../quotations/inquire-daily-itemchartprice``
  tr_id ``FHKST03010100``, ``FID_PERIOD_DIV_CODE`` D|W|M,
  ``FID_ORG_ADJ_PRC`` 0=adjusted / 1=raw (this adapter requests raw, so
  ``price_basis="raw"``), max 100 rows/call (UNVERIFIED live).
- Minute bars, today: ``GET .../quotations/inquire-time-itemchartprice``
  tr_id ``FHKST03010200``; historical minute bars:
  ``GET .../quotations/inquire-time-dailychartprice`` tr_id
  ``FHKST03010230``. 30 rows/call (UNVERIFIED live), paginated by moving
  ``FID_INPUT_HOUR_1`` to the earliest returned minute minus one. 5m bars
  are aggregated client-side from 1m bars, completed buckets only (all
  five constituent minutes present).
- Investor flow: ``GET .../quotations/inquire-investor`` tr_id
  ``FHKST01010900``; net-buy amounts are documented in million KRW and are
  converted to KRW (x1,000,000) here (unit UNVERIFIED live). The endpoint
  takes no date range and returns a recent window only (UNVERIFIED).
- Index daily bars: ``GET .../quotations/inquire-daily-indexchartprice``
  tr_id ``FHKUP03500100``, ``FID_COND_MRKT_DIV_CODE=U``, index codes
  0001=KOSPI / 1001=KOSDAQ.
- Holiday/session: ``GET .../quotations/chk-holiday`` tr_id ``CTCA0903R``;
  ``opnd_yn == "Y"`` is a trading day, regular session 09:00-15:30 KST.
- KIS REST has no full instrument-master list endpoint in this scope:
  ``list_instruments()`` returns ``[]`` and the master capability is
  declared unsupported (the master comes from the KRX adapter).
  Fundamentals / disclosures / corporate actions are DART/KRX scope and
  likewise unsupported here — never fabricated.
- Errors: ``rt_cd != "0"`` is an error; ``msg_cd`` EGW00123/EGW00121 =
  token expired/invalid (auth), EGW00201 = per-second rate limit
  (초당 거래건수 초과, retryable). HTTP 429 = rate limit (``Retry-After``
  honoured), 401/403 = auth, other >=400 = provider error, malformed
  JSON / missing output array = invalid response. An empty output array
  with ``rt_cd == "0"`` is a valid empty result (e.g. a holiday).
- Rate limits: real 20 req/s, paper 5 req/s, burst 1 — commonly
  documented figures, UNVERIFIED live; enforced locally by the transport
  rate limiter.
- Timestamps: ``bar_start`` is the KST session time converted to UTC;
  ``event_ts == bar_start``; ``received_ts`` is the (injectable) clock at
  fetch time; ``available_ts`` is bar end + 1s for intraday bars and
  session close 15:30 KST + 60s for daily/weekly/monthly bars (a
  conservative point-in-time convention, UNVERIFIED against actual
  publication times).
- ``is_configured`` requires app key + app secret only; the account
  number is not required for quotation endpoints.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from datetime import time as dt_time
from decimal import Decimal, InvalidOperation

from ..models import Bar, Instrument
from .base import ProviderAdapter
from .contract import (
    Capability,
    CapabilityInfo,
    HealthStatus,
    InvestorFlowRecord,
    MarketSession,
    ProviderAuthError,
    ProviderError,
    ProviderInvalidResponse,
    ProviderPaginationError,
    ProviderRateLimitError,
    RateLimitPolicy,
    UnsupportedCapability,
)
from .transport import HttpRequest, HttpResponse, HttpTransport, ProviderHttpClient, RateLimiter

KST = timezone(timedelta(hours=9))  # Korea has no DST; fixed offset is exact.
REAL_BASE_URL = "https://openapi.koreainvestment.com:9443"
PAPER_BASE_URL = "https://openapivts.koreainvestment.com:29443"

SESSION_OPEN = dt_time(9, 0)
SESSION_CLOSE = dt_time(15, 30)

_DAILY_PAGE_SIZE = 100  # documented max rows/call (UNVERIFIED live)
_MINUTE_PAGE_SIZE = 30  # documented rows/call (UNVERIFIED live)
_MAX_PAGES = 1000  # hard guard against unbounded pagination loops
_TOKEN_MARGIN = timedelta(seconds=60)
_AUTH_MSG_CODES = frozenset({"EGW00123", "EGW00121"})  # token expired / invalid
_RATE_LIMIT_MSG_CODE = "EGW00201"  # 초당 거래건수 초과

_PERIOD_DIV = {"1d": "D", "1w": "W", "1M": "M"}
_INTRADAY_INTERVALS = ("1m", "5m")


@dataclass(frozen=True)
class _KisResponse:
    payload: dict
    tr_cont: str | None  # response continuation header: F/M more, D/E last


class KisAdapter(ProviderAdapter):
    name = "kis"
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
        # Injectable clock (UTC-aware) drives token expiry, "today" (KST)
        # endpoint selection, and received_ts; injectable sleep drives the
        # rate limiter / retry backoff so tests never really wait.
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleep = sleep or time.sleep
        self._token: str | None = None
        self._token_expires_at: datetime | None = None

    # -- identity / capability -------------------------------------------
    @property
    def base_url(self) -> str:
        return PAPER_BASE_URL if self.settings.kis_paper else REAL_BASE_URL

    def is_configured(self) -> bool:
        # Quotations need app key + secret only; kis_account is for trading
        # endpoints, which are out of scope.
        s = self.settings
        return bool((s.kis_app_key or "").strip() and (s.kis_app_secret or "").strip())

    def capabilities(self) -> list[CapabilityInfo]:
        return [
            CapabilityInfo(
                Capability.INSTRUMENT_MASTER,
                False,
                notes="no full master list endpoint in KIS REST scope; "
                "instrument master comes from the KRX adapter",
            ),
            CapabilityInfo(
                Capability.INSTRUMENT_HISTORY,
                False,
                notes="listing/delisting history is KRX scope",
            ),
            CapabilityInfo(
                Capability.HISTORICAL_BARS,
                True,
                intervals=("1d", "1w", "1M"),
                notes="inquire-daily-itemchartprice FHKST03010100, raw prices "
                "(FID_ORG_ADJ_PRC=1), 100 rows/call paginated by date cursor; "
                "live behaviour UNVERIFIED",
            ),
            CapabilityInfo(
                Capability.INTRADAY_BARS,
                True,
                intervals=_INTRADAY_INTERVALS,
                notes="today FHKST03010200 / historical FHKST03010230, 30 rows/call "
                "paginated by hour cursor; 5m aggregated client-side from 1m, "
                "completed buckets only; live behaviour UNVERIFIED",
            ),
            CapabilityInfo(
                Capability.INDEX_BARS,
                True,
                intervals=("1d", "1w", "1M"),
                notes="inquire-daily-indexchartprice FHKUP03500100, codes "
                "0001 KOSPI / 1001 KOSDAQ; live behaviour UNVERIFIED",
            ),
            CapabilityInfo(
                Capability.MARKET_SESSION,
                True,
                notes="chk-holiday CTCA0903R opnd_yn; unconfigured falls back to "
                "the weekday rule without any network call",
            ),
            CapabilityInfo(
                Capability.FUNDAMENTALS,
                False,
                notes="financial statements are DART scope",
            ),
            CapabilityInfo(
                Capability.DISCLOSURES,
                False,
                notes="disclosures are DART scope",
            ),
            CapabilityInfo(
                Capability.INVESTOR_FLOW,
                True,
                notes="inquire-investor FHKST01010900, individual/foreign/institution; "
                "amounts documented in million KRW, converted to KRW; endpoint has "
                "no date range (recent window only); units/window UNVERIFIED live",
            ),
            CapabilityInfo(
                Capability.CORPORATE_ACTIONS,
                False,
                notes="corporate actions are KRX/DART scope",
            ),
        ]

    def rate_limit_policy(self) -> RateLimitPolicy:
        if self.settings.kis_paper:
            return RateLimitPolicy(
                requests_per_second=self._rps(5.0),
                burst=1,
                notes="paper (모의투자) limit, commonly documented; UNVERIFIED live",
            )
        return RateLimitPolicy(
            requests_per_second=self._rps(20.0),
            burst=1,
            notes="real-account limit, commonly documented; UNVERIFIED live",
        )

    def health_check(self) -> HealthStatus:
        if not self.is_configured():
            return HealthStatus(
                self.name,
                "not_configured",
                False,
                self._now(),
                "KIS_APP_KEY / KIS_APP_SECRET not set (Final API Configuration Gate)",
                self.data_kind,
            )
        try:
            self._get_token()
        except ProviderAuthError as exc:
            return HealthStatus(
                self.name, "auth_failed", True, self._now(), exc.message, self.data_kind
            )
        except ProviderError as exc:
            state = "unreachable" if exc.kind in ("timeout", "network") else "degraded"
            return HealthStatus(self.name, state, True, self._now(), exc.message, self.data_kind)
        return HealthStatus(
            self.name,
            "ok",
            True,
            self._now(),
            "token issued; live behaviour UNVERIFIED until Live Integration Gate",
            self.data_kind,
        )

    # -- http plumbing -----------------------------------------------------
    @property
    def client(self) -> ProviderHttpClient:
        # Same construction as the base class, plus the injectable sleep so
        # rate-limit waits and retry backoff are testable without real delays.
        if self._client is None:
            transport = self._transport
            if transport is None:
                from .transport import HttpxTransport

                transport = HttpxTransport()
            policy = self.rate_limit_policy()
            limiter = RateLimiter(policy.requests_per_second, policy.burst, sleep=self._sleep)
            self._client = ProviderHttpClient(self.name, transport, limiter, sleep=self._sleep)
        return self._client

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now.astimezone(UTC)

    def _today_kst(self) -> date:
        return self._now().astimezone(KST).date()

    # -- token ---------------------------------------------------------------
    def _clear_token(self) -> None:
        self._token = None
        self._token_expires_at = None

    def _get_token(self, *, force: bool = False) -> str:
        if (
            not force
            and self._token is not None
            and self._token_expires_at is not None
            and self._now() < self._token_expires_at - _TOKEN_MARGIN
        ):
            return self._token
        request = HttpRequest(
            method="POST",
            url=f"{self.base_url}/oauth2/tokenP",
            headers={"content-type": "application/json"},
            json_body={
                "grant_type": "client_credentials",
                "appkey": self.settings.kis_app_key,
                "appsecret": self.settings.kis_app_secret,
            },
        )
        payload = self.client.execute(request, self._classify_token)
        token = payload.get("access_token")
        if not token or not isinstance(token, str):
            raise ProviderInvalidResponse(self.name, "token response missing access_token")
        issued_at = self._now()
        expires_at = self._token_expiry(payload, issued_at)
        self._token = token
        self._token_expires_at = expires_at
        return token

    def _token_expiry(self, payload: dict, issued_at: datetime) -> datetime:
        expires_in = payload.get("expires_in")
        try:
            seconds = float(expires_in)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            seconds = 0.0
        if seconds > 0:
            return issued_at + timedelta(seconds=seconds)
        # Fallback: "access_token_token_expired": "YYYY-MM-DD HH:MM:SS" (KST).
        raw = payload.get("access_token_token_expired")
        if isinstance(raw, str):
            try:
                parsed = datetime.strptime(raw.strip(), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                parsed = None
            if parsed is not None:
                return parsed.replace(tzinfo=KST).astimezone(UTC)
        raise ProviderInvalidResponse(
            self.name, "token response missing expires_in / access_token_token_expired"
        )

    def _classify_token(self, response: HttpResponse) -> dict:
        self._raise_for_http_status(response)
        payload = self._parse_json_object(response)
        if not payload.get("access_token"):
            # KIS token errors carry error_code/error_description (shape
            # UNVERIFIED live); treat a credential rejection as auth.
            code = str(payload.get("error_code") or payload.get("msg_cd") or "")
            message = str(
                payload.get("error_description") or payload.get("msg1") or "token issue failed"
            )
            if code or response.status_code in (400, 401, 403):
                raise ProviderAuthError(self.name, message, code=code)
            raise ProviderInvalidResponse(self.name, "token response missing access_token")
        return payload

    # -- generic API call ------------------------------------------------------
    def _api_get(self, path: str, tr_id: str, params: dict) -> _KisResponse:
        """Authenticated GET; on auth error, clear the cached token and
        retry exactly once with a freshly issued token."""
        token = self._get_token()
        try:
            return self._api_get_once(path, tr_id, params, token)
        except ProviderAuthError:
            self._clear_token()
            token = self._get_token(force=True)
            return self._api_get_once(path, tr_id, params, token)

    def _api_get_once(self, path: str, tr_id: str, params: dict, token: str) -> _KisResponse:
        request = HttpRequest(
            method="GET",
            url=f"{self.base_url}{path}",
            headers={
                "authorization": f"Bearer {token}",
                "appkey": self.settings.kis_app_key,
                "appsecret": self.settings.kis_app_secret,
                "tr_id": tr_id,
                "custtype": "P",
                # Each page is a fresh date/hour-cursor query, not a
                # tr_cont continuation, so this stays "" (see module doc).
                "tr_cont": "",
            },
            params=params,
        )
        return self.client.execute(request, self._classify)

    def _classify(self, response: HttpResponse) -> _KisResponse:
        self._raise_for_http_status(response)
        payload = self._parse_json_object(response)
        rt_cd = payload.get("rt_cd")
        if rt_cd is None:
            raise ProviderInvalidResponse(self.name, "response missing rt_cd")
        if str(rt_cd) != "0":
            msg_cd = str(payload.get("msg_cd") or "")
            message = str(payload.get("msg1") or f"KIS error rt_cd={rt_cd}")
            if msg_cd in _AUTH_MSG_CODES:
                raise ProviderAuthError(self.name, message, code=msg_cd)
            if msg_cd == _RATE_LIMIT_MSG_CODE:
                raise ProviderRateLimitError(self.name, message, code=msg_cd)
            raise ProviderError(self.name, message, code=msg_cd)
        return _KisResponse(payload=payload, tr_cont=response.header("tr_cont"))

    def _raise_for_http_status(self, response: HttpResponse) -> None:
        status = response.status_code
        if status < 400:
            return
        if status == 429:
            retry_after = None
            raw = response.header("Retry-After")
            if raw is not None:
                try:
                    retry_after = float(raw)
                except ValueError:
                    retry_after = None
            raise ProviderRateLimitError(
                self.name, "HTTP 429 rate limit", code="429", retry_after=retry_after
            )
        if status in (401, 403):
            raise ProviderAuthError(self.name, f"HTTP {status} auth failure", code=str(status))
        raise ProviderError(self.name, f"HTTP {status} error", code=str(status))

    def _parse_json_object(self, response: HttpResponse) -> dict:
        try:
            payload = response.json()
        except Exception as exc:
            raise ProviderInvalidResponse(self.name, f"malformed JSON response: {exc}") from exc
        if not isinstance(payload, dict):
            raise ProviderInvalidResponse(self.name, "response JSON is not an object")
        return payload

    def _output_rows(self, payload: dict, key: str) -> list[dict]:
        if key not in payload:
            raise ProviderInvalidResponse(self.name, f"response missing {key}")
        rows = payload[key]
        if rows is None:
            return []
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ProviderInvalidResponse(self.name, f"{key} is not a list of objects")
        return rows

    # -- field parsing -----------------------------------------------------------
    def _decimal(self, row: dict, field: str) -> Decimal:
        raw = row.get(field)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raise ProviderInvalidResponse(self.name, f"row missing numeric field {field}")
        try:
            return Decimal(str(raw).strip().replace(",", ""))
        except InvalidOperation as exc:
            raise ProviderInvalidResponse(
                self.name, f"field {field} is not numeric: {raw!r}"
            ) from exc

    def _integer(self, row: dict, field: str) -> int:
        value = self._decimal(row, field)
        return int(value)

    def _row_date(self, row: dict, field: str = "stck_bsop_date") -> date:
        raw = str(row.get(field) or "").strip()
        try:
            return datetime.strptime(raw, "%Y%m%d").date()
        except ValueError as exc:
            raise ProviderInvalidResponse(
                self.name, f"field {field} is not YYYYMMDD: {raw!r}"
            ) from exc

    @staticmethod
    def _session_instant(day: date, at: dt_time) -> datetime:
        """KST wall-clock session time as a UTC instant."""
        return datetime.combine(day, at, tzinfo=KST).astimezone(UTC)

    # -- instrument master ---------------------------------------------------------
    def list_instruments(self) -> list[Instrument]:
        # No KIS master endpoint in scope; never substitute another
        # provider's universe. No network call, configured or not.
        return []

    # -- bars ------------------------------------------------------------------------
    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        self.require_configured()
        if interval in _PERIOD_DIV:
            bars = self._daily_bars(instrument, interval, day, day)
            if interval == "1d":
                bars = [b for b in bars if b.bar_start.astimezone(KST).date() == day]
            return bars
        if interval in _INTRADAY_INTERVALS:
            return self._intraday_bars(instrument, interval, day)
        raise ValueError(f"kis provider does not serve interval {interval!r}")

    def fetch_bars_range(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> list[Bar]:
        self.require_configured()
        if start > end:
            raise ValueError(f"start {start} is after end {end}")
        if interval in _PERIOD_DIV:
            # Range endpoint: one paginated query, not a per-day loop.
            return self._daily_bars(instrument, interval, start, end)
        if interval in _INTRADAY_INTERVALS:
            out: list[Bar] = []
            day = start
            while day <= end:
                if day.weekday() < 5:
                    out.extend(self._intraday_bars(instrument, interval, day))
                day += timedelta(days=1)
            return out
        raise ValueError(f"kis provider does not serve interval {interval!r}")

    def _chart_rows(
        self,
        *,
        path: str,
        tr_id: str,
        base_params: dict,
        start: date,
        end: date,
    ) -> list[dict]:
        """Paginated daily-chart query shared by stock and index bars.

        Pages move ``FID_INPUT_DATE_2`` backwards to the day before the
        earliest returned row until the range is covered, a short page
        (with no continuation signal) arrives, or progress stops — the
        last case is a :class:`ProviderPaginationError`, never a loop.
        Rows are de-duplicated by date and returned ascending.
        """
        by_date: dict[date, dict] = {}
        cursor_end = end
        for _ in range(_MAX_PAGES):
            params = {
                **base_params,
                "FID_INPUT_DATE_1": start.strftime("%Y%m%d"),
                "FID_INPUT_DATE_2": cursor_end.strftime("%Y%m%d"),
            }
            response = self._api_get(path, tr_id, params)
            rows = self._output_rows(response.payload, "output2")
            if not rows:
                break
            dates = [self._row_date(row) for row in rows]
            for row_day, row in zip(dates, rows, strict=True):
                if start <= row_day <= end:
                    by_date.setdefault(row_day, row)
            earliest = min(dates)
            more = len(rows) >= _DAILY_PAGE_SIZE or (response.tr_cont or "").upper() in (
                "F",
                "M",
            )
            if earliest <= start or not more:
                break
            next_cursor = earliest - timedelta(days=1)
            if next_cursor >= cursor_end:
                raise ProviderPaginationError(
                    self.name,
                    f"daily chart pagination made no progress at {cursor_end} "
                    f"(earliest row {earliest})",
                )
            cursor_end = next_cursor
            if cursor_end < start:
                break
        else:
            raise ProviderPaginationError(
                self.name, f"daily chart pagination exceeded {_MAX_PAGES} pages"
            )
        return [by_date[d] for d in sorted(by_date)]

    def _daily_bars(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> list[Bar]:
        rows = self._chart_rows(
            path="/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
            tr_id="FHKST03010100",
            base_params={
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_INPUT_ISCD": instrument.instrument_id,
                "FID_PERIOD_DIV_CODE": _PERIOD_DIV[interval],
                "FID_ORG_ADJ_PRC": "1",  # raw (unadjusted) prices
            },
            start=start,
            end=end,
        )
        received = self._now()
        bars = []
        for row in rows:
            day = self._row_date(row)
            bar_start = self._session_instant(day, SESSION_OPEN)
            bars.append(
                Bar(
                    instrument_id=instrument.instrument_id,
                    isin=instrument.isin,
                    ticker=instrument.ticker,
                    exchange=instrument.exchange,
                    market=instrument.market,
                    open=self._decimal(row, "stck_oprc"),
                    high=self._decimal(row, "stck_hgpr"),
                    low=self._decimal(row, "stck_lwpr"),
                    close=self._decimal(row, "stck_clpr"),
                    volume=self._integer(row, "acml_vol"),
                    amount=self._decimal(row, "acml_tr_pbmn"),
                    interval=interval,
                    bar_start=bar_start,
                    event_ts=bar_start,
                    received_ts=received,
                    available_ts=self._session_instant(day, SESSION_CLOSE) + timedelta(seconds=60),
                    provider=self.name,
                    price_basis="raw",
                )
            )
        return bars

    def _intraday_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        minute_bars = self._minute_bars(instrument, day)
        if interval == "1m":
            return minute_bars
        return self._aggregate_5m(minute_bars)

    def _minute_bars(self, instrument: Instrument, day: date) -> list[Bar]:
        """All 1m bars for one day, paginating the hour cursor backwards
        from the session close to the open."""
        is_today = day == self._today_kst()
        if is_today:
            path = "/uapi/domestic-stock/v1/quotations/inquire-time-itemchartprice"
            tr_id = "FHKST03010200"
            base_params = {
                "FID_ETC_CLS_CODE": "",
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_INPUT_ISCD": instrument.instrument_id,
                "FID_PW_DATA_INCU_YN": "Y",
            }
            now_kst = self._now().astimezone(KST).time()
            cursor_time = min(max(now_kst, SESSION_OPEN), SESSION_CLOSE)
        else:
            path = "/uapi/domestic-stock/v1/quotations/inquire-time-dailychartprice"
            tr_id = "FHKST03010230"
            base_params = {
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_INPUT_ISCD": instrument.instrument_id,
                "FID_INPUT_DATE_1": day.strftime("%Y%m%d"),
                "FID_PW_DATA_INCU_YN": "Y",
                "FID_FAKE_TICK_INCU_YN": "",
            }
            cursor_time = SESSION_CLOSE
        cursor = datetime.combine(day, cursor_time).replace(second=0)
        open_dt = datetime.combine(day, SESSION_OPEN)
        close_dt = datetime.combine(day, SESSION_CLOSE)

        by_start: dict[datetime, dict] = {}
        previous_earliest: datetime | None = None
        for _ in range(_MAX_PAGES):
            params = {**base_params, "FID_INPUT_HOUR_1": cursor.strftime("%H%M%S")}
            response = self._api_get(path, tr_id, params)
            rows = self._output_rows(response.payload, "output2")
            if not rows:
                break
            stamps = [self._minute_stamp(row) for row in rows]
            for stamp, row in zip(stamps, rows, strict=True):
                if open_dt <= stamp <= close_dt:
                    by_start.setdefault(stamp, row)
            earliest = min(stamps)
            if earliest <= open_dt or len(rows) < _MINUTE_PAGE_SIZE:
                break
            if previous_earliest is not None and earliest >= previous_earliest:
                raise ProviderPaginationError(
                    self.name,
                    f"minute chart pagination made no progress at cursor "
                    f"{cursor:%H%M%S} (earliest row {earliest:%H:%M})",
                )
            previous_earliest = earliest
            cursor = earliest - timedelta(minutes=1)
            if cursor < open_dt:
                break
        else:
            raise ProviderPaginationError(
                self.name, f"minute chart pagination exceeded {_MAX_PAGES} pages"
            )

        received = self._now()
        bars = []
        for stamp in sorted(by_start):
            row = by_start[stamp]
            bar_start = stamp.replace(tzinfo=KST).astimezone(UTC)
            bars.append(
                Bar(
                    instrument_id=instrument.instrument_id,
                    isin=instrument.isin,
                    ticker=instrument.ticker,
                    exchange=instrument.exchange,
                    market=instrument.market,
                    open=self._decimal(row, "stck_oprc"),
                    high=self._decimal(row, "stck_hgpr"),
                    low=self._decimal(row, "stck_lwpr"),
                    close=self._decimal(row, "stck_prpr"),
                    volume=self._integer(row, "cntg_vol"),
                    amount=None,  # minute endpoint carries no traded amount
                    interval="1m",
                    bar_start=bar_start,
                    event_ts=bar_start,
                    received_ts=received,
                    available_ts=bar_start + timedelta(seconds=61),
                    provider=self.name,
                    price_basis="raw",
                )
            )
        return bars

    def _minute_stamp(self, row: dict) -> datetime:
        """Naive KST wall-clock minute stamp from a minute-chart row."""
        day = self._row_date(row)
        raw = str(row.get("stck_cntg_hour") or "").strip()
        try:
            parsed = datetime.strptime(raw, "%H%M%S")
        except ValueError as exc:
            raise ProviderInvalidResponse(
                self.name, f"stck_cntg_hour is not HHMMSS: {raw!r}"
            ) from exc
        return datetime.combine(day, parsed.time().replace(second=0))

    @staticmethod
    def _aggregate_5m(minute_bars: list[Bar]) -> list[Bar]:
        """Client-side 5m aggregation; only completed buckets (all five
        constituent 1m bars present) are emitted."""
        buckets: dict[datetime, list[Bar]] = {}
        for bar in minute_bars:
            start_kst = bar.bar_start.astimezone(KST)
            bucket_kst = start_kst.replace(minute=start_kst.minute - start_kst.minute % 5)
            buckets.setdefault(bucket_kst.astimezone(UTC), []).append(bar)
        out = []
        for bucket_start in sorted(buckets):
            members = sorted(buckets[bucket_start], key=lambda b: b.bar_start)
            if len(members) != 5:
                continue  # incomplete bucket: not a completed 5m bar
            first = members[0]
            amounts = [m.amount for m in members if m.amount is not None]
            out.append(
                Bar(
                    instrument_id=first.instrument_id,
                    isin=first.isin,
                    ticker=first.ticker,
                    exchange=first.exchange,
                    market=first.market,
                    open=first.open,
                    high=max(m.high for m in members),
                    low=min(m.low for m in members),
                    close=members[-1].close,
                    volume=sum(m.volume for m in members),
                    amount=sum(amounts, Decimal(0)) if len(amounts) == 5 else None,
                    interval="5m",
                    bar_start=bucket_start,
                    event_ts=bucket_start,
                    received_ts=max(m.received_ts for m in members),
                    available_ts=bucket_start + timedelta(minutes=5, seconds=1),
                    provider=first.provider,
                    price_basis=first.price_basis,
                )
            )
        return out

    # -- index bars ---------------------------------------------------------------------
    def fetch_index_bars(self, index_code: str, interval: str, day: date) -> list[Bar]:
        self.require_configured()
        if interval in _INTRADAY_INTERVALS:
            raise UnsupportedCapability(self.name, Capability.INDEX_BARS)
        if interval not in _PERIOD_DIV:
            raise ValueError(f"kis provider does not serve interval {interval!r}")
        rows = self._chart_rows(
            path="/uapi/domestic-stock/v1/quotations/inquire-daily-indexchartprice",
            tr_id="FHKUP03500100",
            base_params={
                "FID_COND_MRKT_DIV_CODE": "U",
                "FID_INPUT_ISCD": index_code,
                "FID_PERIOD_DIV_CODE": _PERIOD_DIV[interval],
            },
            start=day,
            end=day,
        )
        received = self._now()
        bars = []
        for row in rows:
            row_day = self._row_date(row)
            if interval == "1d" and row_day != day:
                continue
            bar_start = self._session_instant(row_day, SESSION_OPEN)
            bars.append(
                Bar(
                    instrument_id=index_code,
                    isin=None,
                    ticker=index_code,
                    exchange="KRX",
                    market="INDEX",
                    open=self._decimal(row, "bstp_nmix_oprc"),
                    high=self._decimal(row, "bstp_nmix_hgpr"),
                    low=self._decimal(row, "bstp_nmix_lwpr"),
                    close=self._decimal(row, "bstp_nmix_prpr"),
                    volume=self._integer(row, "acml_vol"),
                    amount=self._decimal(row, "acml_tr_pbmn"),
                    interval=interval,
                    bar_start=bar_start,
                    event_ts=bar_start,
                    received_ts=received,
                    available_ts=self._session_instant(row_day, SESSION_CLOSE)
                    + timedelta(seconds=60),
                    provider=self.name,
                    price_basis="raw",
                )
            )
        return bars

    # -- investor flow ---------------------------------------------------------------------
    def fetch_investor_flow(
        self, instrument: Instrument, start: date, end: date
    ) -> list[InvestorFlowRecord]:
        self.require_configured()
        if start > end:
            raise ValueError(f"start {start} is after end {end}")
        # The endpoint takes no date range; it returns a recent window
        # (UNVERIFIED live), filtered to [start, end] here.
        response = self._api_get(
            "/uapi/domestic-stock/v1/quotations/inquire-investor",
            "FHKST01010900",
            {
                "FID_COND_MRKT_DIV_CODE": "J",
                "FID_INPUT_ISCD": instrument.instrument_id,
            },
        )
        rows = self._output_rows(response.payload, "output")
        classes = (
            ("individual", "prsn_ntby_qty", "prsn_ntby_tr_pbmn"),
            ("foreign", "frgn_ntby_qty", "frgn_ntby_tr_pbmn"),
            ("institution", "orgn_ntby_qty", "orgn_ntby_tr_pbmn"),
        )
        records = []
        for row in rows:
            day = self._row_date(row)
            if not (start <= day <= end):
                continue
            for investor_class, qty_field, amount_field in classes:
                records.append(
                    InvestorFlowRecord(
                        instrument_id=instrument.instrument_id,
                        day=day,
                        investor_class=investor_class,
                        # Documented unit is million KRW -> convert to KRW
                        # (unit UNVERIFIED live; see module docstring).
                        net_buy_amount=self._decimal(row, amount_field) * Decimal(1_000_000),
                        net_buy_volume=self._integer(row, qty_field),
                        provider=self.name,
                        available_ts=self._session_instant(day, SESSION_CLOSE)
                        + timedelta(seconds=60),
                    )
                )
        records.sort(key=lambda r: (r.day, r.investor_class))
        return records

    # -- market session ---------------------------------------------------------------------
    def market_session(self, day: date) -> MarketSession:
        if not self.is_configured():
            # Weekday-rule fallback from the base class; no network call.
            return super().market_session(day)
        response = self._api_get(
            "/uapi/domestic-stock/v1/quotations/chk-holiday",
            "CTCA0903R",
            {
                "BASS_DT": day.strftime("%Y%m%d"),
                "CTX_AREA_NK": "",
                "CTX_AREA_FK": "",
            },
        )
        rows = self._output_rows(response.payload, "output")
        for row in rows:
            if self._row_date(row, "bass_dt") == day:
                trading = str(row.get("opnd_yn") or "").strip().upper() == "Y"
                return MarketSession(
                    day=day,
                    is_trading_day=trading,
                    open_kst="09:00" if trading else None,
                    close_kst="15:30" if trading else None,
                    provider=self.name,
                    note=f"KIS chk-holiday opnd_yn={row.get('opnd_yn')}",
                )
        raise ProviderInvalidResponse(
            self.name, f"chk-holiday returned no row for {day.isoformat()}"
        )
