"""Kiwoom Securities REST API adapter (WO-MSP-0002 Stage 02, B0.2).

Implements the frozen provider contract against the Kiwoom REST API
specification facts supplied for this stage. No credentials exist yet
and no live call has ever been made from this codebase: every
spec-shaped behaviour below is exercised only through ``MockTransport``
fixtures, so live behaviour is UNVERIFIED until the Live Integration
Gate. Points that could not be confirmed from the spec are marked
UNVERIFIED inline and in capability notes.

Spec summary implemented here:

- Bases: real ``https://api.kiwoom.com``, paper/mock
  ``https://mockapi.kiwoom.com`` (``settings.kiwoom_paper``).
- OAuth2 client-credentials token: ``POST /oauth2/token`` with
  ``{grant_type, appkey, secretkey}`` returning ``{expires_dt
  (YYYYMMDDHHMMSS, KST), token_type, token}``; cached until 60 s
  before expiry. ``POST /oauth2/revoke`` revokes best-effort.
- Data calls are POSTs with a JSON body and headers ``Content-Type:
  application/json;charset=UTF-8``, ``authorization: Bearer <token>``,
  ``api-id: <TR>``, ``cont-yn: Y/N``, ``next-key: <key>``.
  Continuation is driven by response headers ``cont-yn: Y`` +
  ``next-key``; no-progress continuations and runaway pagination
  raise :class:`ProviderPaginationError`.
- TRs: ka10081 daily / ka10082 weekly / ka10083 monthly / ka10080
  minute bars (``/api/dostk/chart``), ka20006 index daily bars,
  ka10099 instrument master and ka10059 investor flow
  (``/api/dostk/stkinfo``). ``upd_stkpc_tp: "0"`` = raw prices, so
  ``price_basis`` is always ``"raw"``.
- Response envelope: ``return_code`` (0 = ok) + ``return_msg`` + a
  per-TR list key. Auth-ish failures (return_code 3 or a message
  mentioning 토큰/인증, or HTTP 401/403) clear the cached token and
  retry the call once with a fresh token; rate-limit failures
  (호출 제한/초당 messages or HTTP 429) raise
  :class:`ProviderRateLimitError` and are retried by the shared
  transport client.
- Timestamps are KST on the wire, UTC in common records. Daily
  ``bar_start`` is 09:00 KST, ``available_ts`` 15:30 KST + 60 s;
  minute ``cntr_tm`` is the bar *end*, so ``bar_start = cntr_tm -
  interval`` and ``available_ts`` is bar end + 1 s.
- Rate limit is documented commonly as 5 req/s per appkey
  (UNVERIFIED), burst 1.
- No official holiday-calendar TR is in scope: ``market_session``
  uses the base weekday approximation and the capability is declared
  unsupported. Fundamentals, disclosures, corporate actions and
  instrument history are unsupported and raise
  :class:`UnsupportedCapability` (base-class behaviour).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from datetime import time as dtime
from decimal import Decimal, InvalidOperation

from ..models import Bar, Instrument
from .base import ProviderAdapter
from .contract import (
    Capability,
    CapabilityInfo,
    HealthStatus,
    InvestorFlowRecord,
    ProviderAuthError,
    ProviderError,
    ProviderInvalidResponse,
    ProviderPaginationError,
    ProviderRateLimitError,
    RateLimitPolicy,
    UnsupportedCapability,
)
from .transport import HttpRequest, HttpResponse, ProviderHttpClient, RateLimiter

KST = timezone(timedelta(hours=9))
SESSION_OPEN = dtime(9, 0)
SESSION_CLOSE = dtime(15, 30)

REAL_BASE = "https://api.kiwoom.com"
PAPER_BASE = "https://mockapi.kiwoom.com"

MAX_PAGES = 200
TOKEN_REFRESH_MARGIN = timedelta(seconds=60)
MILLION = Decimal(1_000_000)  # trde_prica / investor amounts: million KRW

# Platform index code -> Kiwoom inds_cd (ka20006). Documented mapping;
# the Kiwoom codes themselves are accepted as a pass-through.
INDEX_CODE_MAP = {"0001": "001", "1001": "101", "001": "001", "101": "101"}
INDEX_NAMES = {"001": "KOSPI", "101": "KOSDAQ"}

# interval -> (api-id, list key) for the period chart TRs. List-key
# naming follows the 일봉 stk_dt_ / 주봉 stk_stk_ / 월봉 stk_mth_
# pole_chart_qry pattern (UNVERIFIED for weekly/monthly).
_PERIOD_TR = {
    "1d": ("ka10081", "stk_dt_pole_chart_qry"),
    "1w": ("ka10082", "stk_stk_pole_chart_qry"),
    "1M": ("ka10083", "stk_mth_pole_chart_qry"),
}
_MINUTE_TIC = {"1m": "1", "5m": "5"}
_MINUTE_LIST_KEY = "stk_min_pole_chart_qry"
_INDEX_LIST_KEY = "inds_dt_pole_qry"
_MASTER_LIST_KEY = "list"
_FLOW_LIST_KEY = "stk_invsr_orgn"  # UNVERIFIED

_AUTH_KEYWORDS = ("토큰", "인증", "token", "auth")
_RATE_KEYWORDS = ("호출 제한", "호출제한", "초당", "rate limit", "too many")

# ka10059 row field -> common investor class. Field names UNVERIFIED;
# the parser tolerates missing fields by skipping that class.
_FLOW_FIELDS = (
    ("ind_invsr", "individual"),
    ("frgnr_invsr", "foreign"),
    ("orgn", "institution"),
)


class KiwoomAdapter(ProviderAdapter):
    name = "kiwoom"
    version = "0.2.0"
    data_kind = "live"

    def __init__(
        self,
        settings,
        transport=None,
        *,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        super().__init__(settings, transport)
        # Injectable clock (UTC now) drives received_ts and token
        # cache expiry; injectable sleep drives rate-limit/retry
        # waits so tests never really sleep.
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleep = sleep or time.sleep
        self._token: str | None = None
        self._token_expires_at: datetime | None = None

    # -- identity / capability -------------------------------------------
    @property
    def base_url(self) -> str:
        return PAPER_BASE if self.settings.kiwoom_paper else REAL_BASE

    def is_configured(self) -> bool:
        s = self.settings
        return bool(s.kiwoom_app_key and s.kiwoom_app_secret)

    def capabilities(self) -> list[CapabilityInfo]:
        return [
            CapabilityInfo(
                Capability.INSTRUMENT_MASTER,
                True,
                notes="ka10099 KOSPI/KOSDAQ master; isin/par_value not provided",
            ),
            CapabilityInfo(Capability.INSTRUMENT_HISTORY, False, notes="no TR in scope"),
            CapabilityInfo(
                Capability.HISTORICAL_BARS,
                True,
                intervals=("1d", "1w", "1M"),
                notes="ka10081/ka10082/ka10083 raw prices (upd_stkpc_tp=0); "
                "weekly/monthly list keys UNVERIFIED",
            ),
            CapabilityInfo(
                Capability.INTRADAY_BARS,
                True,
                intervals=("1m", "5m"),
                notes="ka10080 native tic_scope 1/5; no amount field (amount=None)",
            ),
            CapabilityInfo(
                Capability.INDEX_BARS,
                True,
                intervals=("1d",),
                notes="ka20006; index_code 0001->001 (KOSPI), 1001->101 (KOSDAQ)",
            ),
            CapabilityInfo(
                Capability.MARKET_SESSION,
                False,
                notes="no holiday TR in scope; platform weekday approximation used",
            ),
            CapabilityInfo(Capability.FUNDAMENTALS, False, notes="no TR in scope"),
            CapabilityInfo(Capability.DISCLOSURES, False, notes="no TR in scope"),
            CapabilityInfo(
                Capability.INVESTOR_FLOW,
                True,
                notes="ka10059 net-buy amount by class (million KRW); "
                "field names UNVERIFIED, volume not fetched",
            ),
            CapabilityInfo(Capability.CORPORATE_ACTIONS, False, notes="no TR in scope"),
        ]

    def rate_limit_policy(self) -> RateLimitPolicy:
        return RateLimitPolicy(
            requests_per_second=self._rps(5.0),
            burst=1,
            notes="5 req/s per appkey as commonly documented; UNVERIFIED",
        )

    def health_check(self) -> HealthStatus:
        if not self.is_configured():
            return HealthStatus(
                self.name,
                "not_configured",
                False,
                self._clock(),
                "KIWOOM_APP_KEY / KIWOOM_APP_SECRET not set (Final API Configuration Gate)",
                self.data_kind,
            )
        try:
            self._ensure_token()
        except ProviderAuthError as exc:
            return HealthStatus(
                self.name, "auth_failed", True, self._clock(), exc.message, self.data_kind
            )
        except ProviderError as exc:
            return HealthStatus(
                self.name, "unreachable", True, self._clock(), exc.message, self.data_kind
            )
        return HealthStatus(
            self.name,
            "ok",
            True,
            self._clock(),
            "token issue probe succeeded; live behaviour UNVERIFIED until Live Integration Gate",
            self.data_kind,
        )

    # -- http plumbing -----------------------------------------------------
    @property
    def client(self) -> ProviderHttpClient:
        # Same construction as the base class, plus the injectable
        # sleep so rate-limit/retry waits are testable.
        if self._client is None:
            transport = self._transport
            if transport is None:
                from .transport import HttpxTransport

                transport = HttpxTransport()
            policy = self.rate_limit_policy()
            limiter = RateLimiter(policy.requests_per_second, policy.burst, sleep=self._sleep)
            self._client = ProviderHttpClient(self.name, transport, limiter, sleep=self._sleep)
        return self._client

    # -- token -------------------------------------------------------------
    def _ensure_token(self) -> str:
        if (
            self._token
            and self._token_expires_at is not None
            and self._clock() < self._token_expires_at - TOKEN_REFRESH_MARGIN
        ):
            return self._token
        request = HttpRequest(
            method="POST",
            url=f"{self.base_url}/oauth2/token",
            headers={"Content-Type": "application/json;charset=UTF-8"},
            json_body={
                "grant_type": "client_credentials",
                "appkey": self.settings.kiwoom_app_key,
                "secretkey": self.settings.kiwoom_app_secret,
            },
        )
        payload = self.client.execute(request, self._classify_token_response)
        token = payload.get("token")
        expires_raw = str(payload.get("expires_dt") or "")
        if not token or not isinstance(token, str):
            raise ProviderInvalidResponse(self.name, "token response missing 'token'")
        try:
            expires_kst = datetime.strptime(expires_raw, "%Y%m%d%H%M%S").replace(tzinfo=KST)
        except ValueError as exc:
            raise ProviderInvalidResponse(
                self.name, f"token response has unparseable expires_dt {expires_raw!r}"
            ) from exc
        self._token = token
        self._token_expires_at = expires_kst.astimezone(UTC)
        return token

    def _classify_token_response(self, response: HttpResponse) -> dict:
        if response.status_code == 429:
            raise ProviderRateLimitError(
                self.name, "token endpoint rate limited", retry_after=self._retry_after(response)
            )
        if response.status_code in (401, 403):
            raise ProviderAuthError(
                self.name,
                f"token issue rejected (HTTP {response.status_code})",
                code=str(response.status_code),
            )
        if response.status_code != 200:
            raise ProviderError(
                self.name,
                f"token issue failed (HTTP {response.status_code})",
                code=str(response.status_code),
            )
        payload = self._parse_json(response)
        return_code = payload.get("return_code")
        if return_code not in (None, 0, "0"):
            msg = str(payload.get("return_msg") or "token issue failed")
            raise ProviderAuthError(self.name, msg, code=str(return_code))
        return payload

    def revoke(self) -> bool:
        """Best-effort token revocation. Returns True when a revoke
        call was made and accepted; never raises, and makes no network
        call when unconfigured or when no token is cached."""
        if not self.is_configured() or not self._token:
            return False
        token, self._token, self._token_expires_at = self._token, None, None
        request = HttpRequest(
            method="POST",
            url=f"{self.base_url}/oauth2/revoke",
            headers={"Content-Type": "application/json;charset=UTF-8"},
            json_body={
                "appkey": self.settings.kiwoom_app_key,
                "secretkey": self.settings.kiwoom_app_secret,
                "token": token,
            },
        )
        try:
            self.client.execute(request, self._classify_token_response)
        except ProviderError:
            return False
        return True

    # -- generic TR call with continuation pagination ----------------------
    def _call(
        self,
        api_id: str,
        path: str,
        body: dict,
        list_key: str,
        *,
        stop_when: Callable[[list[dict]], bool] | None = None,
    ) -> list[dict]:
        """POST a TR, following cont-yn/next-key continuation.

        ``stop_when`` receives all rows accumulated so far (newest
        first) and ends pagination early once the requested range is
        covered, even if the provider offers more pages.
        """
        rows: list[dict] = []
        cont_yn, next_key = "N", ""
        seen_next_keys: set[str] = set()
        for _page in range(MAX_PAGES):
            page_rows, resp_cont, resp_next = self._call_once(
                api_id, path, body, list_key, cont_yn, next_key
            )
            rows.extend(page_rows)
            if rows and stop_when is not None and stop_when(rows):
                return rows
            if resp_cont != "Y":
                return rows
            if not page_rows:
                raise ProviderPaginationError(
                    self.name, f"{api_id}: empty page with cont-yn=Y (no progress)"
                )
            if not resp_next or resp_next in seen_next_keys:
                raise ProviderPaginationError(
                    self.name,
                    f"{api_id}: continuation next-key did not advance ({resp_next!r})",
                )
            seen_next_keys.add(resp_next)
            cont_yn, next_key = "Y", resp_next
        raise ProviderPaginationError(
            self.name, f"{api_id}: exceeded {MAX_PAGES} continuation pages"
        )

    def _call_once(
        self,
        api_id: str,
        path: str,
        body: dict,
        list_key: str,
        cont_yn: str,
        next_key: str,
    ) -> tuple[list[dict], str | None, str | None]:
        # One auth retry: an auth failure (expired/invalid token)
        # clears the cache and replays the call with a fresh token.
        for attempt in (0, 1):
            token = self._ensure_token()
            request = HttpRequest(
                method="POST",
                url=f"{self.base_url}{path}",
                headers={
                    "Content-Type": "application/json;charset=UTF-8",
                    "authorization": f"Bearer {token}",
                    "api-id": api_id,
                    "cont-yn": cont_yn,
                    "next-key": next_key,
                },
                json_body=dict(body),
            )
            try:
                return self.client.execute(
                    request, lambda resp: self._classify_data_response(resp, list_key)
                )
            except ProviderAuthError:
                self._token = None
                self._token_expires_at = None
                if attempt == 1:
                    raise
        raise AssertionError("unreachable")  # pragma: no cover

    def _classify_data_response(
        self, response: HttpResponse, list_key: str
    ) -> tuple[list[dict], str | None, str | None]:
        if response.status_code == 429:
            raise ProviderRateLimitError(
                self.name, "rate limited (HTTP 429)", retry_after=self._retry_after(response)
            )
        if response.status_code in (401, 403):
            raise ProviderAuthError(
                self.name,
                f"authentication rejected (HTTP {response.status_code})",
                code=str(response.status_code),
            )
        if response.status_code != 200:
            raise ProviderError(
                self.name,
                f"request failed (HTTP {response.status_code}): {response.text[:200]}",
                code=str(response.status_code),
            )
        payload = self._parse_json(response)
        return_code = self._return_code(payload)
        if return_code != 0:
            msg = str(payload.get("return_msg") or f"return_code {return_code}")
            lowered = msg.lower()
            # return_code 3 is treated as token invalid/expired
            # (UNVERIFIED); auth-ish messages likewise.
            if return_code == 3 or any(k in lowered for k in _AUTH_KEYWORDS):
                raise ProviderAuthError(self.name, msg, code=str(return_code))
            if any(k in lowered for k in _RATE_KEYWORDS):
                raise ProviderRateLimitError(self.name, msg, code=str(return_code), retry_after=1.0)
            raise ProviderError(self.name, msg, code=str(return_code))
        if list_key not in payload:
            raise ProviderInvalidResponse(self.name, f"response missing list key {list_key!r}")
        rows = payload[list_key]
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ProviderInvalidResponse(
                self.name, f"list key {list_key!r} is not a list of objects"
            )
        return rows, response.header("cont-yn"), response.header("next-key")

    def _parse_json(self, response: HttpResponse) -> dict:
        try:
            payload = response.json()
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderInvalidResponse(self.name, "response body is not JSON") from exc
        if not isinstance(payload, dict):
            raise ProviderInvalidResponse(self.name, "response JSON is not an object")
        return payload

    def _return_code(self, payload: dict) -> int:
        raw = payload.get("return_code", 0)
        try:
            return int(raw)
        except (TypeError, ValueError) as exc:
            raise ProviderInvalidResponse(self.name, f"unparseable return_code {raw!r}") from exc

    @staticmethod
    def _retry_after(response: HttpResponse) -> float:
        raw = response.header("Retry-After")
        if raw:
            try:
                return max(float(raw), 0.0)
            except ValueError:
                pass
        return 1.0

    # -- field parsing -------------------------------------------------------
    def _decimal(self, row: dict, field_name: str, *, absolute: bool = False) -> Decimal:
        raw = row.get(field_name)
        if raw is None or str(raw).strip() in ("", "-"):
            raise ProviderInvalidResponse(self.name, f"missing numeric field {field_name!r}")
        try:
            value = Decimal(str(raw).replace(",", "").strip())
        except InvalidOperation as exc:
            raise ProviderInvalidResponse(
                self.name, f"unparseable numeric field {field_name}={raw!r}"
            ) from exc
        return abs(value) if absolute else value

    def _decimal_opt(self, row: dict, field_name: str) -> Decimal | None:
        raw = row.get(field_name)
        if raw is None or str(raw).strip() in ("", "-"):
            return None
        return self._decimal(row, field_name)

    def _int(self, row: dict, field_name: str, *, absolute: bool = False) -> int:
        return int(self._decimal(row, field_name, absolute=absolute))

    def _row_date(self, row: dict, field_name: str = "dt") -> date:
        raw = str(row.get(field_name) or "").strip()
        try:
            return datetime.strptime(raw, "%Y%m%d").date()
        except ValueError as exc:
            raise ProviderInvalidResponse(
                self.name, f"unparseable date field {field_name}={raw!r}"
            ) from exc

    @staticmethod
    def _optional_date(raw: object) -> date | None:
        try:
            return datetime.strptime(str(raw or "").strip(), "%Y%m%d").date()
        except ValueError:
            return None

    @staticmethod
    def _normalize_code(raw: object) -> str:
        code = str(raw or "").strip()
        # Some Kiwoom surfaces prefix stock codes with "A" (UNVERIFIED
        # for ka10099); the common record keeps the bare KRX code.
        if len(code) == 7 and code[0] == "A" and code[1:].isdigit():
            return code[1:]
        return code

    # -- instrument master (ka10099) -----------------------------------------
    def list_instruments(self) -> list[Instrument]:
        # Unconfigured: no network, empty master (never substitute
        # another provider's universe). Fetch-style methods raise.
        if not self.is_configured():
            return []
        instruments: list[Instrument] = []
        seen: set[str] = set()
        for mrkt_tp, market in (("0", "KOSPI"), ("10", "KOSDAQ")):
            rows = self._call(
                "ka10099", "/api/dostk/stkinfo", {"mrkt_tp": mrkt_tp}, _MASTER_LIST_KEY
            )
            for row in rows:
                code = self._normalize_code(row.get("code"))
                if not code or code in seen:
                    continue
                seen.add(code)
                listed_shares = self._decimal_opt(row, "listCount")
                instruments.append(
                    Instrument(
                        instrument_id=code,
                        isin=None,  # ka10099 does not provide ISIN
                        ticker=code,
                        name=str(row.get("name") or ""),
                        exchange="KRX",
                        market=market,
                        sector=str(row.get("upName") or ""),
                        listed_date=self._optional_date(row.get("regDay")),
                        delisted_date=None,
                        par_value=None,
                        listed_shares=(int(listed_shares) if listed_shares is not None else None),
                    )
                )
        return instruments

    # -- bars ------------------------------------------------------------------
    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        return self.fetch_bars_range(instrument, interval, day, day)

    def fetch_bars_range(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> list[Bar]:
        self.require_configured()
        if start > end:
            raise ValueError(f"start {start} is after end {end}")
        if interval in _PERIOD_TR:
            return self._period_bars(instrument, interval, start, end)
        if interval in _MINUTE_TIC:
            return self._minute_bars(instrument, interval, start, end)
        capability = (
            Capability.INTRADAY_BARS if interval.endswith("m") else Capability.HISTORICAL_BARS
        )
        raise UnsupportedCapability(self.name, capability)

    def _period_bars(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> list[Bar]:
        api_id, list_key = _PERIOD_TR[interval]
        # Pagination stops once rows pass the start of the requested
        # period: daily rows at/before start, weekly/monthly rows
        # before the period containing start.
        if interval == "1d":
            threshold, strict = start, False
        elif interval == "1w":
            threshold, strict = start - timedelta(days=start.weekday()), True
        else:
            threshold, strict = start.replace(day=1), True

        def covered(rows: list[dict]) -> bool:
            oldest = min(self._row_date(r) for r in rows)
            return oldest < threshold if strict else oldest <= threshold

        rows = self._call(
            api_id,
            "/api/dostk/chart",
            {
                "stk_cd": instrument.instrument_id,
                "base_dt": end.strftime("%Y%m%d"),
                "upd_stkpc_tp": "0",  # raw prices
            },
            list_key,
            stop_when=covered,
        )
        bars: dict[datetime, Bar] = {}
        for row in rows:
            row_day = self._row_date(row)
            if interval == "1d":
                period_start = row_day
                period_end = row_day
            elif interval == "1w":
                # dt is taken as a day inside the bar's week (the
                # week's last trading day; UNVERIFIED). The bar is
                # keyed by its Monday.
                period_start = row_day - timedelta(days=row_day.weekday())
                period_end = period_start + timedelta(days=6)
            else:
                period_start = row_day.replace(day=1)
                next_month = (period_start + timedelta(days=32)).replace(day=1)
                period_end = next_month - timedelta(days=1)
            if period_end < start or period_start > end:
                continue
            bar = self._period_bar(instrument, interval, row, row_day, period_start)
            bars.setdefault(bar.bar_start, bar)
        return [bars[k] for k in sorted(bars)]

    def _period_bar(
        self,
        instrument: Instrument,
        interval: str,
        row: dict,
        row_day: date,
        period_start: date,
    ) -> Bar:
        bar_start = datetime.combine(period_start, SESSION_OPEN, tzinfo=KST)
        close_kst = datetime.combine(row_day, SESSION_CLOSE, tzinfo=KST)
        amount = self._decimal_opt(row, "trde_prica")
        return Bar(
            instrument_id=instrument.instrument_id,
            isin=instrument.isin,
            ticker=instrument.ticker,
            exchange=instrument.exchange,
            market=instrument.market,
            open=self._decimal(row, "open_pric", absolute=True),
            high=self._decimal(row, "high_pric", absolute=True),
            low=self._decimal(row, "low_pric", absolute=True),
            close=self._decimal(row, "cur_prc", absolute=True),
            volume=self._int(row, "trde_qty", absolute=True),
            amount=amount * MILLION if amount is not None else None,
            interval=interval,
            bar_start=bar_start.astimezone(UTC),
            event_ts=close_kst.astimezone(UTC),
            received_ts=self._clock(),
            available_ts=(close_kst + timedelta(seconds=60)).astimezone(UTC),
            provider=self.name,
            revision=1,
            price_basis="raw",
        )

    def _minute_bars(
        self, instrument: Instrument, interval: str, start: date, end: date
    ) -> list[Bar]:
        minutes = int(_MINUTE_TIC[interval])
        # Rows are newest first; stop once a row at/before the first
        # requested session open appears (cntr_tm sorts lexically).
        floor = f"{start:%Y%m%d}090000"

        def covered(rows: list[dict]) -> bool:
            return min(str(r.get("cntr_tm") or "") for r in rows) <= floor

        rows = self._call(
            "ka10080",
            "/api/dostk/chart",
            {
                "stk_cd": instrument.instrument_id,
                "tic_scope": _MINUTE_TIC[interval],
                "upd_stkpc_tp": "0",
                "base_dt": end.strftime("%Y%m%d"),
            },
            _MINUTE_LIST_KEY,
            stop_when=covered,
        )
        bars: dict[datetime, Bar] = {}
        for row in rows:
            raw_tm = str(row.get("cntr_tm") or "").strip()
            try:
                bar_end_kst = datetime.strptime(raw_tm, "%Y%m%d%H%M%S").replace(tzinfo=KST)
            except ValueError as exc:
                raise ProviderInvalidResponse(self.name, f"unparseable cntr_tm {raw_tm!r}") from exc
            if not (start <= bar_end_kst.date() <= end):
                continue
            bar_start_kst = bar_end_kst - timedelta(minutes=minutes)
            bar = Bar(
                instrument_id=instrument.instrument_id,
                isin=instrument.isin,
                ticker=instrument.ticker,
                exchange=instrument.exchange,
                market=instrument.market,
                open=self._decimal(row, "open_pric", absolute=True),
                high=self._decimal(row, "high_pric", absolute=True),
                low=self._decimal(row, "low_pric", absolute=True),
                close=self._decimal(row, "cur_prc", absolute=True),
                volume=self._int(row, "trde_qty", absolute=True),
                amount=None,  # ka10080 has no amount field
                interval=interval,
                bar_start=bar_start_kst.astimezone(UTC),
                event_ts=bar_end_kst.astimezone(UTC),
                received_ts=self._clock(),
                available_ts=(bar_end_kst + timedelta(seconds=1)).astimezone(UTC),
                provider=self.name,
                revision=1,
                price_basis="raw",
            )
            bars.setdefault(bar.bar_start, bar)
        return [bars[k] for k in sorted(bars)]

    # -- index bars (ka20006) --------------------------------------------------
    def fetch_index_bars(self, index_code: str, interval: str, day: date) -> list[Bar]:
        self.require_configured()
        if interval != "1d":
            raise UnsupportedCapability(self.name, Capability.INDEX_BARS)
        inds_cd = INDEX_CODE_MAP.get(str(index_code).strip())
        if inds_cd is None:
            raise ValueError(
                f"unknown index_code {index_code!r}; supported: 0001 (KOSPI), 1001 (KOSDAQ)"
            )

        def covered(rows: list[dict]) -> bool:
            return min(self._row_date(r) for r in rows) <= day

        rows = self._call(
            "ka20006",
            "/api/dostk/chart",
            {"inds_cd": inds_cd, "base_dt": day.strftime("%Y%m%d")},
            _INDEX_LIST_KEY,
            stop_when=covered,
        )
        bars: list[Bar] = []
        for row in rows:
            row_day = self._row_date(row)
            if row_day != day:
                continue
            bar_start = datetime.combine(day, SESSION_OPEN, tzinfo=KST)
            close_kst = datetime.combine(day, SESSION_CLOSE, tzinfo=KST)
            amount = self._decimal_opt(row, "trde_prica")
            bars.append(
                Bar(
                    instrument_id=str(index_code),
                    isin=None,
                    ticker=str(index_code),
                    exchange="KRX",
                    market="INDEX",
                    open=self._decimal(row, "open_pric", absolute=True),
                    high=self._decimal(row, "high_pric", absolute=True),
                    low=self._decimal(row, "low_pric", absolute=True),
                    close=self._decimal(row, "cur_prc", absolute=True),
                    volume=self._int(row, "trde_qty", absolute=True),
                    # trde_prica unit assumed million KRW as in ka10081
                    # (UNVERIFIED for index bars).
                    amount=amount * MILLION if amount is not None else None,
                    interval="1d",
                    bar_start=bar_start.astimezone(UTC),
                    event_ts=close_kst.astimezone(UTC),
                    received_ts=self._clock(),
                    available_ts=(close_kst + timedelta(seconds=60)).astimezone(UTC),
                    provider=self.name,
                    revision=1,
                    price_basis="raw",
                )
            )
        return bars

    # -- investor flow (ka10059) -------------------------------------------------
    def fetch_investor_flow(
        self, instrument: Instrument, start: date, end: date
    ) -> list[InvestorFlowRecord]:
        self.require_configured()
        if start > end:
            raise ValueError(f"start {start} is after end {end}")

        def covered(rows: list[dict]) -> bool:
            return min(self._row_date(r) for r in rows) <= start

        rows = self._call(
            "ka10059",
            "/api/dostk/stkinfo",
            {
                "dt": end.strftime("%Y%m%d"),
                "stk_cd": instrument.instrument_id,
                "amt_qty_tp": "1",  # amount (million KRW), signed net buy
                "trde_tp": "0",  # net buy
                "unit_tp": "1",
            },
            _FLOW_LIST_KEY,
            stop_when=covered,
        )
        records: list[InvestorFlowRecord] = []
        for row in rows:
            row_day = self._row_date(row)
            if not (start <= row_day <= end):
                continue
            # Publication time UNVERIFIED; aligned with the daily bar
            # availability (15:30 KST + 60 s).
            available = (
                datetime.combine(row_day, SESSION_CLOSE, tzinfo=KST) + timedelta(seconds=60)
            ).astimezone(UTC)
            for field_name, investor_class in _FLOW_FIELDS:
                amount = self._decimal_opt(row, field_name)
                if amount is None:
                    continue  # tolerant: class absent in this row
                records.append(
                    InvestorFlowRecord(
                        instrument_id=instrument.instrument_id,
                        day=row_day,
                        investor_class=investor_class,
                        net_buy_amount=amount * MILLION,
                        net_buy_volume=None,  # amount mode only
                        provider=self.name,
                        available_ts=available,
                        revision=1,
                    )
                )
        order = {name: i for i, (_f, name) in enumerate(_FLOW_FIELDS)}
        records.sort(key=lambda r: (r.day, order[r.investor_class]))
        return records
