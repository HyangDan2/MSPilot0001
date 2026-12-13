"""Contract tests for the KIS adapter (Stage 02 B0.2).

All traffic goes through MockTransport with spec-shaped fixtures under
tests/fixtures/kis/ and fake credentials — no network, no real keys.
Live KIS behaviour remains UNVERIFIED until the Live Integration Gate.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.models import Instrument
from app.providers.contract import (
    Capability,
    ProviderAuthError,
    ProviderError,
    ProviderInvalidResponse,
    ProviderNotConfigured,
    ProviderPaginationError,
    ProviderRateLimitError,
    UnsupportedCapability,
)
from app.providers.kis import PAPER_BASE_URL, REAL_BASE_URL, KisAdapter
from app.providers.transport import (
    HttpResponse,
    MockTransport,
    TransportNetworkError,
    json_response,
)

FIXTURES = Path(__file__).parent / "fixtures" / "kis"
SAMSUNG = Instrument("005930", "KR7005930003", "005930", "삼성전자", "KRX", "KOSPI")
# 2026-12-11 is a Friday; 07:00 UTC == 16:00 KST (after the close).
FIXED_NOW = datetime(2026, 12, 11, 7, 0, tzinfo=UTC)


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def fixture(name: str, headers: dict | None = None) -> HttpResponse:
    return json_response(load(name), headers=headers)


class MutableClock:
    def __init__(self, now: datetime = FIXED_NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def make_adapter(
    tmp_path,
    transport: MockTransport,
    *,
    configured: bool = True,
    paper: bool = False,
    clock: MutableClock | None = None,
    delays: list | None = None,
) -> KisAdapter:
    settings = Settings(
        kis_app_key="test-app-key" if configured else "",
        kis_app_secret="test-app-secret" if configured else "",
        kis_paper=paper,
        data_dir=tmp_path,
    )
    return KisAdapter(
        settings,
        transport,
        clock=clock or MutableClock(),
        sleep=(delays.append if delays is not None else lambda _s: None),
    )


def add_token(transport: MockTransport, *payloads: dict) -> MockTransport:
    responses = [json_response(p) for p in payloads] or [fixture("token.json")]
    return transport.add("POST", "/oauth2/tokenP", *responses)


def token_requests(transport: MockTransport) -> list:
    return [r for r in transport.requests if r.path.endswith("/oauth2/tokenP")]


def data_requests(transport: MockTransport) -> list:
    return [r for r in transport.requests if not r.path.endswith("/oauth2/tokenP")]


# -- token -----------------------------------------------------------------


def test_token_request_shape_headers_and_caching(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", fixture("daily_bars.json"))
    adapter = make_adapter(tmp_path, transport)

    adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 9), date(2026, 12, 11))
    adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 9), date(2026, 12, 11))

    tokens = token_requests(transport)
    assert len(tokens) == 1  # second call reuses the cached token
    assert tokens[0].method == "POST"
    assert tokens[0].url == f"{REAL_BASE_URL}/oauth2/tokenP"
    assert tokens[0].json_body == {
        "grant_type": "client_credentials",
        "appkey": "test-app-key",
        "appsecret": "test-app-secret",
    }
    data = data_requests(transport)
    assert len(data) == 2
    headers = data[0].headers
    assert headers["authorization"] == "Bearer test-access-token-1"
    assert headers["appkey"] == "test-app-key"
    assert headers["appsecret"] == "test-app-secret"
    assert headers["tr_id"] == "FHKST03010100"
    assert headers["custtype"] == "P"
    assert headers["tr_cont"] == ""


def test_token_expiry_reissue_with_injected_clock(tmp_path):
    clock = MutableClock()
    short_lived = {**load("token.json"), "expires_in": 120}
    transport = add_token(MockTransport(), short_lived, {**short_lived, "access_token": "tok-2"})
    transport.add("GET", "inquire-daily-itemchartprice", fixture("daily_bars.json"))
    adapter = make_adapter(tmp_path, transport, clock=clock)
    day = date(2026, 12, 11)

    adapter.fetch_bars(SAMSUNG, "1d", day)
    clock.now += timedelta(seconds=30)  # within expiry minus 60s margin
    adapter.fetch_bars(SAMSUNG, "1d", day)
    assert len(token_requests(transport)) == 1

    clock.now += timedelta(seconds=31)  # past expiry minus margin
    adapter.fetch_bars(SAMSUNG, "1d", day)
    assert len(token_requests(transport)) == 2
    assert data_requests(transport)[-1].headers["authorization"] == "Bearer tok-2"


def test_paper_base_url_selected(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", fixture("daily_bars.json"))
    adapter = make_adapter(tmp_path, transport, paper=True)

    adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))

    assert transport.requests
    assert all(r.url.startswith(PAPER_BASE_URL) for r in transport.requests)


def test_token_response_missing_access_token_is_invalid(tmp_path):
    transport = MockTransport().add("POST", "/oauth2/tokenP", json_response({"expires_in": 60}))
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderInvalidResponse):
        adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))


# -- daily bars --------------------------------------------------------------


def test_daily_bars_parse_exact_fields(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", fixture("daily_bars.json"))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 9), date(2026, 12, 11))

    assert [b.bar_start.date() for b in bars] == [
        date(2026, 12, 9),
        date(2026, 12, 10),
        date(2026, 12, 11),
    ]  # ascending despite descending wire order
    bar = bars[-1]
    assert bar.instrument_id == "005930"
    assert bar.isin == "KR7005930003"
    assert bar.ticker == "005930"
    assert bar.exchange == "KRX"
    assert bar.market == "KOSPI"
    assert bar.open == Decimal(71000)
    assert bar.high == Decimal(72000)
    assert bar.low == Decimal(70500)
    assert bar.close == Decimal(71500)
    assert bar.volume == 12345678
    assert bar.amount == Decimal(880000000000)
    assert bar.interval == "1d"
    # 09:00 KST == 00:00 UTC; available at 15:30 KST + 60s == 06:31 UTC.
    assert bar.bar_start == datetime(2026, 12, 11, 0, 0, tzinfo=UTC)
    assert bar.event_ts == bar.bar_start
    assert bar.received_ts == FIXED_NOW
    assert bar.available_ts == datetime(2026, 12, 11, 6, 31, tzinfo=UTC)
    assert bar.provider == "kis"
    assert bar.data_kind == "live"
    assert bar.price_basis == "raw"

    params = data_requests(transport)[0].params
    assert params == {
        "FID_COND_MRKT_DIV_CODE": "J",
        "FID_INPUT_ISCD": "005930",
        "FID_PERIOD_DIV_CODE": "D",
        "FID_ORG_ADJ_PRC": "1",  # raw prices
        "FID_INPUT_DATE_1": "20261209",
        "FID_INPUT_DATE_2": "20261211",
    }
    # Range endpoint: one data request for the whole range, not per-day.
    assert len(data_requests(transport)) == 1


def test_fetch_bars_filters_to_requested_day(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", fixture("daily_bars.json"))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 10))

    assert len(bars) == 1
    assert bars[0].close == Decimal(71000)
    params = data_requests(transport)[0].params
    assert params["FID_INPUT_DATE_1"] == params["FID_INPUT_DATE_2"] == "20261210"


def test_weekly_period_div_code(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", fixture("daily_bars.json"))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars_range(SAMSUNG, "1w", date(2026, 12, 7), date(2026, 12, 11))

    assert bars and all(b.interval == "1w" for b in bars)
    assert data_requests(transport)[0].params["FID_PERIOD_DIV_CODE"] == "W"


def test_daily_pagination_follows_tr_cont_and_moves_date_cursor(tmp_path):
    transport = add_token(MockTransport())
    transport.add(
        "GET",
        "inquire-daily-itemchartprice",
        fixture("daily_bars_page1.json", headers={"tr_cont": "F"}),
        fixture("daily_bars_page2.json", headers={"tr_cont": "D"}),
    )
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 8), date(2026, 12, 11))

    assert [b.bar_start.date().day for b in bars] == [8, 9, 10, 11]
    requests = data_requests(transport)
    assert len(requests) == 2
    assert requests[0].params["FID_INPUT_DATE_2"] == "20261211"
    # Earliest page-1 row is 2026-12-10, so the cursor moves to 12-09.
    assert requests[1].params["FID_INPUT_DATE_2"] == "20261209"
    assert requests[1].params["FID_INPUT_DATE_1"] == "20261208"


def test_daily_pagination_full_100_row_pages(tmp_path):
    end = date(2026, 12, 11)
    start = end - timedelta(days=149)  # 150 calendar days inclusive

    def handler(request):
        page_end = datetime.strptime(request.params["FID_INPUT_DATE_2"], "%Y%m%d").date()
        page_start = datetime.strptime(request.params["FID_INPUT_DATE_1"], "%Y%m%d").date()
        count = min(100, (page_end - page_start).days + 1)
        rows = [
            {
                "stck_bsop_date": (page_end - timedelta(days=i)).strftime("%Y%m%d"),
                "stck_oprc": "70000",
                "stck_hgpr": "71000",
                "stck_lwpr": "69000",
                "stck_clpr": "70500",
                "acml_vol": "1000",
                "acml_tr_pbmn": "70500000",
            }
            for i in range(count)
        ]
        return json_response({"rt_cd": "0", "msg_cd": "MCA00000", "output2": rows})

    transport = add_token(MockTransport())
    transport.add_handler(lambda r: r.path.endswith("inquire-daily-itemchartprice"), handler)
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars_range(SAMSUNG, "1d", start, end)

    assert len(bars) == 150
    assert bars[0].bar_start.date() == start
    assert bars[-1].bar_start.date() == end
    assert len({b.bar_start for b in bars}) == 150
    requests = data_requests(transport)
    assert len(requests) == 2
    assert requests[1].params["FID_INPUT_DATE_2"] == (end - timedelta(days=100)).strftime("%Y%m%d")


def test_daily_pagination_no_progress_raises(tmp_path):
    transport = add_token(MockTransport())
    # Server ignores the cursor and always returns the same page with tr_cont=F.
    transport.add(
        "GET",
        "inquire-daily-itemchartprice",
        fixture("daily_bars_page1.json", headers={"tr_cont": "F"}),
    )
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(ProviderPaginationError):
        adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 8), date(2026, 12, 11))
    assert len(data_requests(transport)) == 2


def test_empty_output2_is_valid_empty_result(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", fixture("daily_bars_empty.json"))
    adapter = make_adapter(tmp_path, transport)

    assert adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 25)) == []


# -- minute bars ---------------------------------------------------------------


def test_minute_bars_today_endpoint_and_parse(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-time-itemchartprice", fixture("minute_bars.json"))
    adapter = make_adapter(tmp_path, transport)  # clock: 2026-12-11 16:00 KST

    bars = adapter.fetch_bars(SAMSUNG, "1m", date(2026, 12, 11))

    assert len(bars) == 12
    first = bars[0]
    assert first.bar_start == datetime(2026, 12, 11, 0, 0, tzinfo=UTC)  # 09:00 KST
    assert first.open == Decimal(69950)
    assert first.close == Decimal(70000)  # stck_prpr
    assert first.volume == 1000
    assert first.amount is None
    assert first.available_ts == first.bar_start + timedelta(seconds=61)
    assert bars[-1].bar_start == datetime(2026, 12, 11, 0, 11, tzinfo=UTC)

    request = data_requests(transport)[0]
    assert request.path.endswith("/quotations/inquire-time-itemchartprice")
    assert request.headers["tr_id"] == "FHKST03010200"
    assert request.params["FID_INPUT_HOUR_1"] == "153000"  # cursor starts at close
    assert request.params["FID_ETC_CLS_CODE"] == ""
    assert request.params["FID_PW_DATA_INCU_YN"] == "Y"
    assert request.params["FID_INPUT_ISCD"] == "005930"


def test_minute_bars_historical_endpoint_for_past_day(tmp_path):
    clock = MutableClock(datetime(2026, 12, 14, 7, 0, tzinfo=UTC))  # Monday
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-time-dailychartprice", fixture("minute_bars.json"))
    adapter = make_adapter(tmp_path, transport, clock=clock)

    bars = adapter.fetch_bars(SAMSUNG, "1m", date(2026, 12, 11))

    assert len(bars) == 12
    request = data_requests(transport)[0]
    assert request.path.endswith("/quotations/inquire-time-dailychartprice")
    assert request.headers["tr_id"] == "FHKST03010230"
    assert request.params["FID_INPUT_DATE_1"] == "20261211"
    assert request.params["FID_INPUT_HOUR_1"] == "153000"
    assert request.params["FID_FAKE_TICK_INCU_YN"] == ""


def test_minute_pagination_by_hour_cursor(tmp_path):
    def handler(request):
        cursor = datetime.strptime(request.params["FID_INPUT_HOUR_1"], "%H%M%S")
        rows = []
        for i in range(30):  # full 30-row page ending at the cursor minute
            stamp = cursor - timedelta(minutes=i)
            rows.append(
                {
                    "stck_bsop_date": "20261211",
                    "stck_cntg_hour": stamp.strftime("%H%M%S"),
                    "stck_prpr": "70000",
                    "stck_oprc": "69950",
                    "stck_hgpr": "70080",
                    "stck_lwpr": "69910",
                    "cntg_vol": "100",
                }
            )
        return json_response({"rt_cd": "0", "msg_cd": "MCA00000", "output2": rows})

    transport = add_token(MockTransport())
    transport.add_handler(lambda r: r.path.endswith("inquire-time-itemchartprice"), handler)
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars(SAMSUNG, "1m", date(2026, 12, 11))

    # 09:00..15:30 KST inclusive, de-duplicated, ascending.
    assert len(bars) == 391
    assert bars[0].bar_start == datetime(2026, 12, 11, 0, 0, tzinfo=UTC)
    assert bars[-1].bar_start == datetime(2026, 12, 11, 6, 30, tzinfo=UTC)
    assert len({b.bar_start for b in bars}) == 391
    requests = data_requests(transport)
    assert len(requests) == 14
    assert requests[1].params["FID_INPUT_HOUR_1"] == "150000"  # earliest 15:01 - 1m


def test_5m_aggregation_completed_buckets_only(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-time-itemchartprice", fixture("minute_bars.json"))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars(SAMSUNG, "5m", date(2026, 12, 11))

    # Fixture has 09:00..09:11: two completed buckets, 09:10 partial dropped.
    assert len(bars) == 2
    first, second = bars
    assert first.interval == "5m"
    assert first.bar_start == datetime(2026, 12, 11, 0, 0, tzinfo=UTC)
    assert first.open == Decimal(69950)  # 09:00 open
    assert first.high == Decimal(70480)  # max high of 09:00..09:04
    assert first.low == Decimal(69910)  # min low
    assert first.close == Decimal(70400)  # 09:04 close
    assert first.volume == 1000 + 1010 + 1020 + 1030 + 1040
    assert first.available_ts == first.bar_start + timedelta(minutes=5, seconds=1)
    assert second.bar_start == datetime(2026, 12, 11, 0, 5, tzinfo=UTC)
    assert second.open == Decimal(70450)
    assert second.close == Decimal(70900)
    assert second.volume == 1050 + 1060 + 1070 + 1080 + 1090


# -- investor flow / index / session -------------------------------------------


def test_investor_flow_mapping_and_unit_conversion(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-investor", fixture("investor_flow.json"))
    adapter = make_adapter(tmp_path, transport)

    records = adapter.fetch_investor_flow(SAMSUNG, date(2026, 12, 10), date(2026, 12, 11))

    assert len(records) == 6  # 2 days x 3 classes
    by_key = {(r.day, r.investor_class): r for r in records}
    foreign = by_key[(date(2026, 12, 11), "foreign")]
    assert foreign.net_buy_volume == 200000
    assert foreign.net_buy_amount == Decimal(14300) * Decimal(1_000_000)  # million KRW -> KRW
    assert foreign.provider == "kis"
    assert foreign.data_kind == "live"
    individual = by_key[(date(2026, 12, 11), "individual")]
    assert individual.net_buy_volume == -150000
    assert individual.net_buy_amount == Decimal(-10725000000)
    assert by_key[(date(2026, 12, 10), "institution")].net_buy_volume == -20000

    request = data_requests(transport)[0]
    assert request.headers["tr_id"] == "FHKST01010900"
    assert request.params == {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": "005930"}

    # Range filter applies to the returned recent window.
    only_11th = adapter.fetch_investor_flow(SAMSUNG, date(2026, 12, 11), date(2026, 12, 11))
    assert len(only_11th) == 3
    assert all(r.day == date(2026, 12, 11) for r in only_11th)


def test_index_bars_parse(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-indexchartprice", fixture("index_bars.json"))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_index_bars("0001", "1d", date(2026, 12, 11))

    assert len(bars) == 1  # filtered to the requested day
    bar = bars[0]
    assert bar.instrument_id == "0001"
    assert bar.ticker == "0001"
    assert bar.isin is None
    assert bar.market == "INDEX"
    assert bar.open == Decimal("2640.10")
    assert bar.high == Decimal("2660.00")
    assert bar.low == Decimal("2635.50")
    assert bar.close == Decimal("2650.25")
    assert bar.volume == 350000000
    assert bar.amount == Decimal(9500000000000)
    assert bar.provider == "kis"
    assert bar.data_kind == "live"

    request = data_requests(transport)[0]
    assert request.headers["tr_id"] == "FHKUP03500100"
    assert request.params["FID_COND_MRKT_DIV_CODE"] == "U"
    assert request.params["FID_INPUT_ISCD"] == "0001"


def test_index_intraday_unsupported(tmp_path):
    transport = MockTransport()
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_index_bars("0001", "1m", date(2026, 12, 11))
    assert transport.requests == []


def test_market_session_trading_and_holiday(tmp_path):
    transport = add_token(MockTransport())
    transport.add(
        "GET", "chk-holiday", fixture("holiday_trading.json"), fixture("holiday_closed.json")
    )
    adapter = make_adapter(tmp_path, transport)

    trading = adapter.market_session(date(2026, 12, 11))
    assert trading.is_trading_day is True
    assert trading.open_kst == "09:00"
    assert trading.close_kst == "15:30"
    assert trading.provider == "kis"

    closed = adapter.market_session(date(2026, 12, 25))
    assert closed.is_trading_day is False
    assert closed.open_kst is None
    assert closed.close_kst is None

    request = data_requests(transport)[0]
    assert request.headers["tr_id"] == "CTCA0903R"
    assert request.params == {"BASS_DT": "20261211", "CTX_AREA_NK": "", "CTX_AREA_FK": ""}


def test_market_session_unconfigured_falls_back_without_network(tmp_path):
    transport = MockTransport()  # no routes: any call would raise
    adapter = make_adapter(tmp_path, transport, configured=False)

    friday = adapter.market_session(date(2026, 12, 11))
    saturday = adapter.market_session(date(2026, 12, 12))

    assert friday.is_trading_day is True
    assert friday.open_kst == "09:00"
    assert saturday.is_trading_day is False
    assert transport.requests == []


# -- error normalization ---------------------------------------------------------


def test_rt_cd_generic_error_normalized(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", fixture("error_generic.json"))
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(ProviderError) as excinfo:
        adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))
    assert excinfo.value.code == "EGW00001"
    assert excinfo.value.retryable is False
    assert len(data_requests(transport)) == 1  # not retried


def test_egw00201_rate_limit_retried_then_success(tmp_path):
    delays: list = []
    transport = add_token(MockTransport())
    transport.add(
        "GET",
        "inquire-daily-itemchartprice",
        fixture("error_rate_limit.json"),
        fixture("daily_bars.json"),
    )
    adapter = make_adapter(tmp_path, transport, delays=delays)

    bars = adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))

    assert len(bars) == 1
    assert len(data_requests(transport)) == 2
    assert adapter.client.retries == 1
    assert delays  # backoff went through the injected sleep


def test_http_429_retry_after_honoured_and_exhausts(tmp_path):
    delays: list = []
    transport = add_token(MockTransport())
    transport.add(
        "GET",
        "inquire-daily-itemchartprice",
        json_response({}, status=429, headers={"Retry-After": "7"}),
    )
    adapter = make_adapter(tmp_path, transport, delays=delays)

    with pytest.raises(ProviderRateLimitError) as excinfo:
        adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))
    assert excinfo.value.retry_after == 7.0
    assert len(data_requests(transport)) == 4  # retry policy max attempts
    assert 7.0 in delays


def test_auth_error_clears_token_and_retries_once(tmp_path):
    transport = add_token(
        MockTransport(), load("token.json"), {**load("token.json"), "access_token": "tok-2"}
    )
    transport.add(
        "GET",
        "inquire-daily-itemchartprice",
        fixture("error_auth.json"),  # EGW00123 token expired
        fixture("daily_bars.json"),
    )
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))

    assert len(bars) == 1
    assert len(token_requests(transport)) == 2  # fresh token issued
    data = data_requests(transport)
    assert len(data) == 2
    assert data[0].headers["authorization"] == "Bearer test-access-token-1"
    assert data[1].headers["authorization"] == "Bearer tok-2"


def test_auth_error_twice_raises(tmp_path):
    transport = add_token(MockTransport(), load("token.json"), load("token.json"))
    transport.add("GET", "inquire-daily-itemchartprice", fixture("error_auth.json"))
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(ProviderAuthError) as excinfo:
        adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))
    assert excinfo.value.code == "EGW00123"
    assert len(token_requests(transport)) == 2  # exactly one re-issue
    assert len(data_requests(transport)) == 2  # exactly one retry


def test_malformed_json_is_invalid_response(tmp_path):
    transport = add_token(MockTransport())
    transport.add(
        "GET",
        "inquire-daily-itemchartprice",
        HttpResponse(200, {"Content-Type": "text/html"}, b"<html>oops</html>"),
    )
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderInvalidResponse):
        adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))


def test_missing_output2_is_invalid_response(tmp_path):
    transport = add_token(MockTransport())
    transport.add(
        "GET",
        "inquire-daily-itemchartprice",
        json_response({"rt_cd": "0", "msg_cd": "MCA00000", "msg1": "ok"}),
    )
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderInvalidResponse):
        adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))


def test_http_500_is_provider_error(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", json_response({}, status=500))
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderError) as excinfo:
        adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))
    assert excinfo.value.code == "500"


# -- unconfigured / unsupported / status ------------------------------------------


def test_unconfigured_fetch_raises_and_no_network(tmp_path):
    transport = MockTransport()  # no routes registered
    adapter = make_adapter(tmp_path, transport, configured=False)

    assert adapter.is_configured() is False
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 9), date(2026, 12, 11))
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_investor_flow(SAMSUNG, date(2026, 12, 11), date(2026, 12, 11))
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_index_bars("0001", "1d", date(2026, 12, 11))
    assert transport.requests == []


def test_capabilities_matrix_complete_and_status_without_network(tmp_path):
    transport = MockTransport()
    adapter = make_adapter(tmp_path, transport, configured=False)

    caps = adapter.capabilities()
    assert {c.capability for c in caps} == set(Capability)  # every capability listed
    supported = {c.capability for c in caps if c.supported}
    assert supported == {
        Capability.HISTORICAL_BARS,
        Capability.INTRADAY_BARS,
        Capability.INDEX_BARS,
        Capability.MARKET_SESSION,
        Capability.INVESTOR_FLOW,
    }
    for cap in caps:
        if not cap.supported:
            assert cap.notes  # unsupported always explained

    status = adapter.status()
    assert status["provider"] == "kis"
    assert status["configured"] is False
    assert status["data_kind"] == "live"
    assert status["live_verified"] is False
    assert len(status["capabilities"]) == len(Capability)

    health = adapter.health_check()
    assert health.state == "not_configured"
    assert health.configured is False
    assert transport.requests == []


def test_unsupported_capabilities_raise(tmp_path):
    transport = MockTransport()
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(UnsupportedCapability):
        adapter.fetch_financials(SAMSUNG, 2026, "11011")
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_disclosures(SAMSUNG, date(2026, 12, 1), date(2026, 12, 11))
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_corporate_actions(SAMSUNG, date(2026, 12, 1), date(2026, 12, 11))
    with pytest.raises(UnsupportedCapability):
        adapter.instrument_history("005930")
    assert adapter.list_instruments() == []  # master is KRX scope, never faked
    assert transport.requests == []


def test_invalid_interval_and_range_rejected_without_network(tmp_path):
    transport = MockTransport()
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ValueError, match="interval"):
        adapter.fetch_bars(SAMSUNG, "3m", date(2026, 12, 11))
    with pytest.raises(ValueError, match="after end"):
        adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 11), date(2026, 12, 9))
    assert transport.requests == []


# -- health / rate limit ------------------------------------------------------------


def test_health_check_configured_ok(tmp_path):
    transport = add_token(MockTransport())
    adapter = make_adapter(tmp_path, transport)
    health = adapter.health_check()
    assert health.state == "ok"
    assert health.configured is True
    assert health.checked_at == FIXED_NOW
    assert len(token_requests(transport)) == 1


def test_health_check_auth_failed(tmp_path):
    transport = MockTransport().add(
        "POST",
        "/oauth2/tokenP",
        json_response(
            {"error_code": "EGW00133", "error_description": "invalid appkey"}, status=401
        ),
    )
    adapter = make_adapter(tmp_path, transport)
    health = adapter.health_check()
    assert health.state == "auth_failed"
    assert health.configured is True


def test_health_check_unreachable(tmp_path):
    transport = MockTransport().add(
        "POST", "/oauth2/tokenP", TransportNetworkError("connection refused")
    )
    adapter = make_adapter(tmp_path, transport)
    health = adapter.health_check()
    assert health.state == "unreachable"
    assert health.configured is True


def test_rate_limit_policy_values_and_client_attempts(tmp_path):
    transport = add_token(MockTransport())
    transport.add("GET", "inquire-daily-itemchartprice", fixture("daily_bars.json"))
    adapter = make_adapter(tmp_path, transport)

    policy = adapter.rate_limit_policy()
    assert policy.requests_per_second == 20.0  # real account, UNVERIFIED live
    assert policy.burst == 1
    assert "UNVERIFIED" in policy.notes

    paper = make_adapter(tmp_path, MockTransport(), paper=True)
    assert paper.rate_limit_policy().requests_per_second == 5.0
    assert paper.rate_limit_policy().burst == 1

    adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 11))
    assert adapter.client.attempts == 2  # token + one data call, via the limiter
    assert adapter.client.rate_limiter is not None
    assert adapter.client.rate_limiter.rate == 20.0
