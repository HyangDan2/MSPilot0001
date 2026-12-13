"""OpenDART (전자공시시스템) adapter — Stage 02 (B0.2 Data Platform).

Implements the frozen provider contract against the official OpenDART
specification (https://opendart.fss.or.kr). Live behaviour is UNVERIFIED:
no API key exists yet, so every path here is exercised only through
MockTransport with spec-shaped fixtures. Credentials arrive at the Final
API Configuration Gate; until then fetch methods refuse to call out.

Spec facts this adapter relies on:

- Base ``https://opendart.fss.or.kr/api/``; auth is the ``crtfc_key``
  query parameter (40 chars). A missing key or missing User-Agent
  redirects (302) to an HTML error page, so 3xx is treated as
  :class:`ProviderInvalidResponse` and a User-Agent is always sent.
- Errors are HTTP 200 with a body ``status`` field — the body status
  MUST be checked: ``000`` ok, ``010`` unregistered key / ``011``
  suspended key / ``012`` IP not allowed (auth), ``013`` no data (a
  valid empty result, not an error), ``014`` file not found, ``020``
  request limit exceeded (20,000/day, rate limit), ``021`` too many
  companies, ``100`` invalid field value, ``800``/``900`` system errors
  (retryable network class).
- ``corpCode.xml`` returns a ZIP containing ``CORPCODE.xml`` with one
  ``<list>`` per corporation (8-digit ``corp_code``, ``corp_name``,
  6-digit ``stock_code`` or blank when unlisted, ``modify_date``). On
  error it returns plain XML ``<result><status/><message/></result>``
  instead of a ZIP. DART does not provide market (KOSPI/KOSDAQ) or ISIN,
  so instruments carry ``market=""`` and ``isin=None``.
- ``list.json`` (disclosures): ``corp_code``, ``bgn_de``/``end_de``
  (YYYYMMDD), ``page_no``, ``page_count`` (max 100), optional
  ``pblntf_ty``. Rows carry ``report_nm``, ``rcept_no``, ``flr_nm``,
  ``rcept_dt``. A filing is public on its receipt date; the
  point-in-time ``available_ts`` is conservatively receipt date 18:00
  KST (end of day), converted to UTC.
- ``fnlttSinglAcntAll.json`` (single-company all accounts):
  ``corp_code``, ``bsns_year``, ``reprt_code`` (11011 annual / 11012
  half / 11013 Q1 / 11014 Q3), ``fs_div`` CFS (consolidated) or OFS
  (separate). ``thstrm_amount`` is the period amount and is what we
  record; ``thstrm_add_amount`` (cumulative) is deliberately NOT used.
  ``available_ts`` must come from the filing receipt date: rows carry
  ``rcept_no``, which is looked up in ``list.json`` (periodic reports,
  ``pblntf_ty="A"``). If no matching disclosure is found,
  ``available_ts`` is None — never fabricated — and PIT queries exclude
  such records.
- Corporate actions are disclosure-derived only: ``list.json`` report
  names are scanned for keywords (주식분할/주식병합/유상증자/무상증자/
  배당결정/합병). Terms (ratio, cash amount) are not parsed and stay
  None; ``effective_date`` is the receipt date. The DS005 major-report
  APIs are out of scope.
- DART serves filings, not quotes: bars, index, investor flow, market
  session, and instrument history are unsupported.
"""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

from ..models import Bar, Instrument
from .base import ProviderAdapter
from .contract import (
    Capability,
    CapabilityInfo,
    CorporateActionRecord,
    DisclosureRecord,
    FinancialRecord,
    HealthStatus,
    ProviderAuthError,
    ProviderError,
    ProviderInvalidResponse,
    ProviderNetworkError,
    ProviderPaginationError,
    ProviderRateLimitError,
    RateLimitPolicy,
    UnsupportedCapability,
)
from .transport import HttpRequest, HttpResponse

BASE_URL = "https://opendart.fss.or.kr/api/"
USER_AGENT = "MSPilot0001/0.2"
KST = timezone(timedelta(hours=9))

# reprt_code -> (month, day) of the accounting period end.
_PERIOD_END = {
    "11013": (3, 31),  # Q1
    "11012": (6, 30),  # half year
    "11014": (9, 30),  # Q3
    "11011": (12, 31),  # annual
}

# Disclosure report-name keywords -> corporate action type. Order matters:
# more specific phrases first (e.g. 무상증자 before a generic 증자 match).
_CORPORATE_ACTION_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("reverse_split", ("주식병합",)),
    ("split", ("주식분할",)),
    ("bonus_issue", ("무상증자",)),
    ("rights_issue", ("유상증자",)),
    # 현금ㆍ현물배당결정 contains both 현물배당 and 배당결정 regardless of
    # which middle-dot character the filing uses.
    ("dividend", ("현물배당", "배당결정")),
    ("merger", ("합병",)),
)

_MAX_PAGES = 1000


def _receipt_available_ts(receipt: date) -> datetime:
    """Filing public timestamp: receipt date 18:00 KST, as UTC.

    Filings are public on the receipt date; 18:00 KST is a conservative
    end-of-day point-in-time bound (no intraday receipt time is given).
    """
    return datetime(receipt.year, receipt.month, receipt.day, 18, 0, tzinfo=KST).astimezone(UTC)


def _parse_amount(raw: object) -> Decimal | None:
    """Parse a DART amount: commas, ``-`` sign, parentheses, blank/dash.

    ``"-"`` and empty mean "no amount" and become None. DART writes
    negatives with a leading ``-``; parenthesised negatives are handled
    too for robustness. Unparseable values become None rather than a
    fabricated number.
    """
    if raw is None:
        return None
    text = str(raw).strip().replace(",", "")
    if text in ("", "-"):
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return -value if negative else value


class DartAdapter(ProviderAdapter):
    name = "dart"
    version = "0.2.0"

    def __init__(self, settings, transport=None) -> None:
        super().__init__(settings, transport)
        # Cached corpCode master: list of (stock_code, corp_code, corp_name)
        # for listed corporations only. None until first successful fetch.
        self._corp_entries: list[tuple[str, str, str]] | None = None

    # -- identity / capability -------------------------------------------
    def is_configured(self) -> bool:
        return bool(self.settings.dart_api_key)

    def capabilities(self) -> list[CapabilityInfo]:
        no_quotes = "DART serves filings, not quotes"
        return [
            CapabilityInfo(
                Capability.INSTRUMENT_MASTER,
                True,
                notes="corpCode.xml listed corporations only; DART gives no "
                "market (KOSPI/KOSDAQ) or ISIN, so market='' and isin=None",
            ),
            CapabilityInfo(Capability.INSTRUMENT_HISTORY, False, notes="no listing history"),
            CapabilityInfo(Capability.HISTORICAL_BARS, False, notes=no_quotes),
            CapabilityInfo(Capability.INTRADAY_BARS, False, notes=no_quotes),
            CapabilityInfo(Capability.INDEX_BARS, False, notes="no index quotes"),
            CapabilityInfo(
                Capability.MARKET_SESSION,
                False,
                notes="no official calendar; base weekday rule only",
            ),
            CapabilityInfo(
                Capability.FUNDAMENTALS,
                True,
                notes="fnlttSinglAcntAll.json; CFS with OFS fallback on no-data; "
                "available_ts from filing receipt date (None if not found)",
            ),
            CapabilityInfo(Capability.DISCLOSURES, True, notes="list.json, paginated"),
            CapabilityInfo(Capability.INVESTOR_FLOW, False, notes="no investor flow data"),
            CapabilityInfo(
                Capability.CORPORATE_ACTIONS,
                True,
                notes="disclosure-derived from report-name keywords; terms (ratio/cash) not parsed",
            ),
        ]

    def rate_limit_policy(self) -> RateLimitPolicy:
        # Official daily quota is 20,000 requests (status 020 beyond it).
        # The 5 req/s local pace is a conservative self-limit, UNVERIFIED
        # against any documented per-second limit.
        return RateLimitPolicy(
            requests_per_second=self._rps(5.0),
            burst=1,
            daily_quota=20000,
            notes="OpenDART daily quota 20,000 (status 020); 5 req/s pace UNVERIFIED",
        )

    def health_check(self) -> HealthStatus:
        if not self.is_configured():
            return super().health_check()  # not_configured, no network
        today = datetime.now(KST).date().strftime("%Y%m%d")
        try:
            payload = self._get_json(
                "list.json", {"bgn_de": today, "end_de": today, "page_no": 1, "page_count": 1}
            )
        except ProviderAuthError as exc:
            state, detail = "auth_failed", exc.message
        except ProviderNetworkError as exc:
            state, detail = "unreachable", exc.message
        except ProviderError as exc:
            state, detail = "degraded", exc.message
        else:
            state = "ok"
            detail = (
                f"list.json probe ok (status {payload.get('status')}); "
                "live behaviour UNVERIFIED until Live Integration Gate"
            )
        return HealthStatus(self.name, state, True, datetime.now(UTC), detail, self.data_kind)

    # -- HTTP plumbing -----------------------------------------------------
    def _request(self, path: str, params: dict) -> HttpRequest:
        # The API key travels only as the crtfc_key query parameter; it is
        # never put in messages, logs, or error text.
        return HttpRequest(
            method="GET",
            url=BASE_URL + path,
            headers={"User-Agent": USER_AGENT},
            params={"crtfc_key": self.settings.dart_api_key, **params},
        )

    def _check_http(self, response: HttpResponse) -> None:
        code = response.status_code
        if code == 200:
            return
        if 300 <= code < 400:
            # Missing crtfc_key / User-Agent redirects to an HTML error page.
            raise ProviderInvalidResponse(
                self.name,
                f"unexpected redirect (HTTP {code}); OpenDART redirects to an "
                "error page when crtfc_key or User-Agent is missing",
                code=str(code),
            )
        if code == 429:
            raise ProviderRateLimitError(self.name, "HTTP 429 rate limited", code="429")
        if code >= 500:
            raise ProviderNetworkError(self.name, f"HTTP {code} from OpenDART", code=str(code))
        raise ProviderInvalidResponse(
            self.name, f"unexpected HTTP {code} from OpenDART", code=str(code)
        )

    def _error_for_status(self, status: str, message: str) -> ProviderError:
        text = f"OpenDART status {status}: {message}".strip()
        if status in ("010", "011", "012"):
            return ProviderAuthError(self.name, text, code=status)
        if status == "020":
            return ProviderRateLimitError(self.name, text, code=status)
        if status in ("800", "900"):
            return ProviderNetworkError(self.name, text, code=status)
        # 014 file not found, 021 too many companies, 100 invalid field
        # value, and anything unrecognised: non-retryable provider error.
        return ProviderError(self.name, text, code=status)

    def _get_json(self, path: str, params: dict) -> dict:
        """GET a JSON endpoint; body status 000/013 returns the payload.

        013 (no data) is a valid empty result, so callers decide what it
        means (empty list, or the CFS->OFS fallback). All other statuses
        raise the normalized error; retryable ones (020, 800, 900) are
        retried by the shared client.
        """

        def classify(response: HttpResponse) -> dict:
            self._check_http(response)
            try:
                payload = response.json()
            except ValueError as exc:
                raise ProviderInvalidResponse(self.name, f"{path}: response is not JSON") from exc
            if not isinstance(payload, dict) or "status" not in payload:
                raise ProviderInvalidResponse(self.name, f"{path}: response has no status field")
            status = str(payload["status"])
            if status not in ("000", "013"):
                raise self._error_for_status(status, str(payload.get("message", "")))
            return payload

        return self.client.execute(self._request(path, params), classify)

    # -- corpCode master ---------------------------------------------------
    def _fetch_corp_entries(self) -> list[tuple[str, str, str]]:
        if self._corp_entries is not None:
            return self._corp_entries
        self.require_configured()

        def classify(response: HttpResponse) -> bytes:
            self._check_http(response)
            return response.body

        body = self.client.execute(self._request("corpCode.xml", {}), classify)
        entries = self._parse_corp_code_body(body)
        self._corp_entries = entries  # cache only on success
        return entries

    def _parse_corp_code_body(self, body: bytes) -> list[tuple[str, str, str]]:
        try:
            archive = zipfile.ZipFile(io.BytesIO(body))
        except zipfile.BadZipFile:
            # Error path: plain XML <result><status/><message/></result>.
            raise self._corp_code_error(body) from None
        member = next(
            (n for n in archive.namelist() if n.upper().endswith("CORPCODE.XML")),
            next((n for n in archive.namelist() if n.lower().endswith(".xml")), None),
        )
        if member is None:
            raise ProviderInvalidResponse(self.name, "corpCode.zip contains no XML member")
        try:
            root = ElementTree.fromstring(archive.read(member))
        except ElementTree.ParseError as exc:
            raise ProviderInvalidResponse(self.name, "corpCode XML is malformed") from exc
        entries: list[tuple[str, str, str]] = []
        for node in root.iter("list"):
            stock_code = (node.findtext("stock_code") or "").strip()
            corp_code = (node.findtext("corp_code") or "").strip()
            corp_name = (node.findtext("corp_name") or "").strip()
            if stock_code and corp_code:  # listed corporations only
                entries.append((stock_code, corp_code, corp_name))
        return entries

    def _corp_code_error(self, body: bytes) -> ProviderError:
        try:
            root = ElementTree.fromstring(body)
        except ElementTree.ParseError:
            return ProviderInvalidResponse(
                self.name, "corpCode.xml returned neither ZIP nor error XML"
            )
        status = (root.findtext("status") or "").strip()
        message = (root.findtext("message") or "").strip()
        if status in ("000", "013", ""):
            # A corpCode master that is "empty" is not a valid empty
            # result — it would silently poison the cached master.
            return ProviderInvalidResponse(
                self.name, f"corpCode.xml returned no ZIP (status {status or '?'})"
            )
        return self._error_for_status(status, message)

    def corp_code_map(self) -> dict[str, str]:
        """stock_code -> corp_code for listed corporations (cached)."""
        return {stock: corp for stock, corp, _ in self._fetch_corp_entries()}

    def _resolve_corp_code(self, instrument: Instrument) -> str:
        corp_code = self.corp_code_map().get(instrument.instrument_id)
        if corp_code is None:
            raise ValueError(
                f"stock_code {instrument.instrument_id!r} is not in the OpenDART "
                "corpCode master (unlisted or unknown); cannot resolve corp_code"
            )
        return corp_code

    # -- data surface --------------------------------------------------------
    def list_instruments(self) -> list[Instrument]:
        # Unconfigured: no master available. Return [] without network and
        # never substitute the Mock universe (Stage 01 F04 contract).
        if not self.is_configured():
            return []
        return [
            Instrument(
                instrument_id=stock_code,
                isin=None,  # DART does not provide ISIN
                ticker=stock_code,
                name=corp_name,
                exchange="KRX",
                market="",  # DART does not provide KOSPI/KOSDAQ
            )
            for stock_code, _corp_code, corp_name in self._fetch_corp_entries()
        ]

    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        # Unsupported regardless of configuration: DART has no quotes.
        raise UnsupportedCapability(self.name, Capability.HISTORICAL_BARS)

    def _disclosure_rows(
        self, corp_code: str, start: date, end: date, pblntf_ty: str | None = None
    ) -> list[dict]:
        rows: list[dict] = []
        page_no = 1
        while True:
            if page_no > _MAX_PAGES:
                raise ProviderPaginationError(
                    self.name, f"list.json exceeded {_MAX_PAGES} pages for corp {corp_code}"
                )
            params: dict = {
                "corp_code": corp_code,
                "bgn_de": start.strftime("%Y%m%d"),
                "end_de": end.strftime("%Y%m%d"),
                "page_no": page_no,
                "page_count": 100,
            }
            if pblntf_ty:
                params["pblntf_ty"] = pblntf_ty
            payload = self._get_json("list.json", params)
            if str(payload.get("status")) == "013":
                return rows  # no data: valid empty result
            page_rows = payload.get("list") or []
            rows.extend(page_rows)
            try:
                total_page = int(payload.get("total_page") or 1)
            except (TypeError, ValueError) as exc:
                raise ProviderInvalidResponse(
                    self.name, "list.json total_page is not an integer"
                ) from exc
            if page_no >= total_page or not page_rows:
                return rows
            page_no += 1

    def fetch_disclosures(
        self, instrument: Instrument, start: date, end: date
    ) -> list[DisclosureRecord]:
        self.require_configured()
        if start > end:
            raise ValueError(f"start {start} is after end {end}")
        corp_code = self._resolve_corp_code(instrument)
        records = []
        for row in self._disclosure_rows(corp_code, start, end):
            receipt = self._parse_receipt_date(row)
            records.append(
                DisclosureRecord(
                    instrument_id=str(row.get("stock_code") or instrument.instrument_id),
                    corp_code=str(row.get("corp_code") or corp_code),
                    receipt_no=str(row.get("rcept_no") or ""),
                    report_name=str(row.get("report_nm") or ""),
                    receipt_date=receipt,
                    filer=str(row.get("flr_nm") or ""),
                    provider=self.name,
                    available_ts=_receipt_available_ts(receipt),
                )
            )
        return records

    def _parse_receipt_date(self, row: dict) -> date:
        raw = str(row.get("rcept_dt") or "").strip()
        try:
            return datetime.strptime(raw, "%Y%m%d").date()
        except ValueError as exc:
            raise ProviderInvalidResponse(
                self.name, f"list.json rcept_dt {raw!r} is not YYYYMMDD"
            ) from exc

    def _financial_rows(
        self, corp_code: str, fiscal_year: int, report_code: str, fs_div: str
    ) -> list[dict] | None:
        """Rows for one fs_div, or None on status 013 (no data)."""
        payload = self._get_json(
            "fnlttSinglAcntAll.json",
            {
                "corp_code": corp_code,
                "bsns_year": str(fiscal_year),
                "reprt_code": report_code,
                "fs_div": fs_div,
            },
        )
        if str(payload.get("status")) == "013":
            return None
        return payload.get("list") or []

    def _receipt_dates_by_no(
        self, corp_code: str, fiscal_year: int, receipt_nos: set[str]
    ) -> dict[str, date]:
        """Map rcept_no -> receipt date via periodic-report disclosures.

        Searches list.json (pblntf_ty="A") over fiscal_year..fiscal_year+1
        (annual reports are filed early the following year). Receipt
        numbers not found are simply absent: their available_ts stays
        None rather than being fabricated.
        """
        if not receipt_nos:
            return {}
        rows = self._disclosure_rows(
            corp_code, date(fiscal_year, 1, 1), date(fiscal_year + 1, 12, 31), pblntf_ty="A"
        )
        found: dict[str, date] = {}
        for row in rows:
            receipt_no = str(row.get("rcept_no") or "")
            if receipt_no in receipt_nos and receipt_no not in found:
                found[receipt_no] = self._parse_receipt_date(row)
        return found

    def fetch_financials(
        self, instrument: Instrument, fiscal_year: int, report_code: str
    ) -> list[FinancialRecord]:
        self.require_configured()
        if report_code not in _PERIOD_END:
            raise ValueError(
                f"report_code {report_code!r} is not one of {sorted(_PERIOD_END)} "
                "(11011 annual, 11012 half, 11013 Q1, 11014 Q3)"
            )
        corp_code = self._resolve_corp_code(instrument)
        # Consolidated first; separate statements only when DART has no
        # consolidated filing for the period (status 013). fs_div is
        # recorded on every record so the two are never silently mixed.
        fs_div = "CFS"
        rows = self._financial_rows(corp_code, fiscal_year, report_code, fs_div)
        if rows is None:
            fs_div = "OFS"
            rows = self._financial_rows(corp_code, fiscal_year, report_code, fs_div)
        if not rows:
            return []
        receipt_nos = {str(row.get("rcept_no") or "") for row in rows} - {""}
        receipt_dates = self._receipt_dates_by_no(corp_code, fiscal_year, receipt_nos)
        month, day = _PERIOD_END[report_code]
        period_end = date(fiscal_year, month, day)
        records = []
        for row in rows:
            receipt = receipt_dates.get(str(row.get("rcept_no") or ""))
            records.append(
                FinancialRecord(
                    instrument_id=instrument.instrument_id,
                    corp_code=str(row.get("corp_code") or corp_code),
                    fiscal_year=int(row.get("bsns_year") or fiscal_year),
                    report_code=str(row.get("reprt_code") or report_code),
                    statement=str(row.get("sj_div") or ""),
                    account_id=str(row.get("account_id") or ""),
                    account_name=str(row.get("account_nm") or ""),
                    # thstrm_amount is the period amount; thstrm_add_amount
                    # (cumulative) is deliberately not used.
                    amount=_parse_amount(row.get("thstrm_amount")),
                    currency=str(row.get("currency") or "").strip(),
                    period_end=period_end,
                    available_ts=_receipt_available_ts(receipt) if receipt else None,
                    provider=self.name,
                    fs_div=fs_div,
                )
            )
        return records

    def fetch_corporate_actions(
        self, instrument: Instrument, start: date, end: date
    ) -> list[CorporateActionRecord]:
        """Disclosure-derived actions; terms are not parsed (see module doc)."""
        records = []
        for disclosure in self.fetch_disclosures(instrument, start, end):
            action_type = next(
                (
                    kind
                    for kind, keywords in _CORPORATE_ACTION_KEYWORDS
                    if any(keyword in disclosure.report_name for keyword in keywords)
                ),
                None,
            )
            if action_type is None:
                continue
            records.append(
                CorporateActionRecord(
                    instrument_id=instrument.instrument_id,
                    action_type=action_type,
                    effective_date=disclosure.receipt_date,
                    provider=self.name,
                    ratio=None,  # not parsed from the filing
                    cash_amount=None,  # not parsed from the filing
                    detail=disclosure.report_name,
                    available_ts=disclosure.available_ts,
                )
            )
        return records
