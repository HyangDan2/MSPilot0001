"""Kiwoom adapter contract tests (WO-MSP-0002 Stage 02).

All traffic goes through MockTransport with spec-shaped fixtures under
tests/fixtures/kiwoom/; no credentials and no network. Live behaviour
remains UNVERIFIED until the Live Integration Gate.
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
from app.providers.kiwoom import KiwoomAdapter
from app.providers.transport import HttpResponse, MockTransport, json_response

FIXTURES = Path(__file__).parent / "fixtures" / "kiwoom"
SAMSUNG = Instrument("005930", None, "005930", "삼성전자", market="KOSPI", sector="전기전자")
FRI = date(2026, 12, 11)  # Friday; 2026-12-12 is a Saturday
# 2026-12-12 12:00 KST. Token fixture expires 2026-12-13 23:59:59 KST.
NOW = datetime(2026, 12, 12, 3, 0, tzinfo=UTC)


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeClock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def make_adapter(tmp_path, transport, *, paper=False, clock=None, sleeps=None):
    settings = Settings(
        kiwoom_app_key="t",
        kiwoom_app_secret="t",
        kiwoom_paper=paper,
        data_dir=tmp_path,
    )
    return KiwoomAdapter(
        settings,
        transport,
        clock=clock or FakeClock(),
        sleep=(sleeps.append if sleeps is not None else lambda _s: None),
    )


def with_token(transport: MockTransport, *token_fixtures: str) -> MockTransport:
    names = token_fixtures or ("token.json",)
    transport.add("POST", "/oauth2/token", *[json_response(fixture(n)) for n in names])
    return transport


def requests_to(transport: MockTransport, suffix: str):
    return [r for r in transport.requests if r.path.endswith(suffix)]


# -- token -------------------------------------------------------------------


def test_token_request_shape_and_headers(tmp_path):
    transport = with_token(MockTransport())
    transport.add("POST", "/api/dostk/chart", json_response(fixture("daily_ka10081.json")))
    adapter = make_adapter(tmp_path, transport)

    adapter.fetch_bars(SAMSUNG, "1d", FRI)

    token_req = requests_to(transport, "/oauth2/token")[0]
    assert token_req.url == "https://api.kiwoom.com/oauth2/token"
    assert token_req.json_body == {
        "grant_type": "client_credentials",
        "appkey": "t",
        "secretkey": "t",
    }
    chart_req = requests_to(transport, "/api/dostk/chart")[0]
    assert chart_req.headers["Content-Type"] == "application/json;charset=UTF-8"
    assert chart_req.headers["authorization"] == "Bearer test-token-1"
    assert chart_req.headers["api-id"] == "ka10081"
    assert chart_req.headers["cont-yn"] == "N"
    assert chart_req.headers["next-key"] == ""
    assert chart_req.json_body == {
        "stk_cd": "005930",
        "base_dt": "20261211",
        "upd_stkpc_tp": "0",
    }


def test_token_cached_until_expiry_margin(tmp_path):
    clock = FakeClock()
    transport = with_token(MockTransport())
    transport.add("POST", "/api/dostk/chart", json_response(fixture("daily_ka10081.json")))
    adapter = make_adapter(tmp_path, transport, clock=clock)

    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(requests_to(transport, "/oauth2/token")) == 1

    # Inside the 60 s refresh margin before 2026-12-13 23:59:59 KST
    # (= 14:59:59 UTC): a fresh token must be issued.
    clock.now = datetime(2026, 12, 13, 14, 59, 30, tzinfo=UTC)
    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(requests_to(transport, "/oauth2/token")) == 2


def test_paper_base_url(tmp_path):
    transport = with_token(MockTransport())
    transport.add("POST", "/api/dostk/chart", json_response(fixture("daily_ka10081.json")))
    adapter = make_adapter(tmp_path, transport, paper=True)

    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert all(r.url.startswith("https://mockapi.kiwoom.com/") for r in transport.requests)


def test_revoke_best_effort(tmp_path):
    transport = with_token(MockTransport())
    transport.add("POST", "/oauth2/revoke", json_response({"return_code": 0}))
    transport.add("POST", "/api/dostk/chart", json_response(fixture("daily_ka10081.json")))
    adapter = make_adapter(tmp_path, transport)

    assert adapter.revoke() is False  # nothing cached, no network
    assert transport.requests == []

    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert adapter.revoke() is True
    revoke_req = requests_to(transport, "/oauth2/revoke")[0]
    assert revoke_req.json_body == {
        "appkey": "t",
        "secretkey": "t",
        "token": "test-token-1",
    }
    # Cache cleared: next fetch issues a new token.
    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(requests_to(transport, "/oauth2/token")) == 2


# -- daily / weekly / monthly bars --------------------------------------------


def test_daily_parse_exact(tmp_path):
    transport = with_token(MockTransport())
    transport.add("POST", "/api/dostk/chart", json_response(fixture("daily_ka10081.json")))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 9), FRI)
    assert [b.bar_start for b in bars] == [
        datetime(2026, 12, 9, 0, 0, tzinfo=UTC),  # 09:00 KST
        datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 11, 0, 0, tzinfo=UTC),
    ]
    bar = bars[-1]
    assert (bar.open, bar.high, bar.low, bar.close) == (
        Decimal(71000),
        Decimal(72500),
        Decimal(70500),
        Decimal(72000),
    )
    assert bar.volume == 12345678
    assert bar.amount == Decimal(888123) * Decimal(1_000_000)  # million KRW -> KRW
    assert bar.event_ts == datetime(2026, 12, 11, 6, 30, tzinfo=UTC)  # 15:30 KST
    assert bar.available_ts == datetime(2026, 12, 11, 6, 31, tzinfo=UTC)  # +60 s
    assert bar.received_ts == NOW
    assert bar.provider == "kiwoom"
    assert bar.data_kind == "live"
    assert bar.price_basis == "raw"
    assert bar.interval == "1d"
    # Signed ("-") prices parse to absolute OHLC.
    assert bars[1].close == Decimal(71000)


def test_daily_single_day_filter_and_range_stops_pagination(tmp_path):
    transport = with_token(MockTransport())
    # Continuation offered, but the first page already covers the range.
    transport.add(
        "POST",
        "/api/dostk/chart",
        json_response(
            fixture("daily_ka10081.json"),
            headers={"cont-yn": "Y", "next-key": "KEY1"},
        ),
    )
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars(SAMSUNG, "1d", date(2026, 12, 10))
    assert len(bars) == 1
    assert bars[0].bar_start == datetime(2026, 12, 10, 0, 0, tzinfo=UTC)
    assert len(requests_to(transport, "/api/dostk/chart")) == 1


def test_pagination_two_pages(tmp_path):
    transport = with_token(MockTransport())
    transport.add(
        "POST",
        "/api/dostk/chart",
        json_response(
            fixture("daily_ka10081.json"),
            headers={"cont-yn": "Y", "next-key": "KEY1"},
        ),
        json_response(fixture("daily_page2_ka10081.json")),
    )
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 7), FRI)
    assert [b.bar_start.day for b in bars] == [7, 8, 9, 10, 11]
    chart_reqs = requests_to(transport, "/api/dostk/chart")
    assert len(chart_reqs) == 2
    assert chart_reqs[1].headers["cont-yn"] == "Y"
    assert chart_reqs[1].headers["next-key"] == "KEY1"


def test_pagination_no_progress_guard(tmp_path):
    transport = with_token(MockTransport())
    page = json_response(
        fixture("daily_ka10081.json"), headers={"cont-yn": "Y", "next-key": "KEY1"}
    )
    transport.add("POST", "/api/dostk/chart", page, page)
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(ProviderPaginationError):
        adapter.fetch_bars_range(SAMSUNG, "1d", date(2026, 12, 1), FRI)


def test_pagination_empty_page_guard(tmp_path):
    transport = with_token(MockTransport())
    transport.add(
        "POST",
        "/api/dostk/chart",
        json_response(fixture("empty_daily.json"), headers={"cont-yn": "Y", "next-key": "KEY1"}),
    )
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(ProviderPaginationError):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)


def test_pagination_page_cap(tmp_path):
    transport = with_token(MockTransport())
    counter = {"n": 0}

    def endless(_request):
        counter["n"] += 1
        return json_response(
            fixture("master_kospi_ka10099.json"),
            headers={"cont-yn": "Y", "next-key": f"KEY{counter['n']}"},
        )

    transport.add_handler(lambda r: r.path.endswith("/api/dostk/stkinfo"), endless)
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(ProviderPaginationError):
        adapter.list_instruments()
    assert counter["n"] == 200


def test_weekly_and_monthly(tmp_path):
    transport = with_token(MockTransport())
    transport.add(
        "POST",
        "/api/dostk/chart",
        json_response(fixture("weekly_ka10082.json")),
        json_response(fixture("monthly_ka10083.json")),
    )
    adapter = make_adapter(tmp_path, transport)

    weekly = adapter.fetch_bars(SAMSUNG, "1w", FRI)
    assert len(weekly) == 1
    assert weekly[0].interval == "1w"
    # Keyed by the Monday of the bar's week (2026-12-07), 09:00 KST.
    assert weekly[0].bar_start == datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    assert weekly[0].close == Decimal(72000)
    assert requests_to(transport, "/api/dostk/chart")[0].headers["api-id"] == "ka10082"

    monthly = adapter.fetch_bars(SAMSUNG, "1M", FRI)
    assert len(monthly) == 1
    assert monthly[0].interval == "1M"
    assert monthly[0].bar_start == datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    assert requests_to(transport, "/api/dostk/chart")[1].headers["api-id"] == "ka10083"


# -- minute bars ---------------------------------------------------------------


def test_minute_parse_cntr_tm_is_bar_end(tmp_path):
    transport = with_token(MockTransport())
    transport.add("POST", "/api/dostk/chart", json_response(fixture("minute_ka10080.json")))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars(SAMSUNG, "1m", FRI)
    # Previous day's 15:30 bar filtered out; ascending order.
    assert [b.bar_start for b in bars] == [
        datetime(2026, 12, 11, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 11, 0, 1, tzinfo=UTC),
        datetime(2026, 12, 11, 0, 2, tzinfo=UTC),
    ]
    first = bars[0]
    assert first.close == Decimal(71100)
    assert first.volume == 120000
    assert first.amount is None
    assert first.event_ts == datetime(2026, 12, 11, 0, 1, tzinfo=UTC)  # cntr_tm
    assert first.available_ts == first.event_ts + timedelta(seconds=1)
    chart_req = requests_to(transport, "/api/dostk/chart")[0]
    assert chart_req.headers["api-id"] == "ka10080"
    assert chart_req.json_body["tic_scope"] == "1"
    assert chart_req.json_body["base_dt"] == "20261211"


def test_minute_5m_native_tic_scope(tmp_path):
    transport = with_token(MockTransport())
    transport.add("POST", "/api/dostk/chart", json_response(fixture("minute5_ka10080.json")))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars(SAMSUNG, "5m", FRI)
    assert [b.bar_start for b in bars] == [
        datetime(2026, 12, 11, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 11, 0, 5, tzinfo=UTC),
    ]
    assert all(b.interval == "5m" for b in bars)
    assert requests_to(transport, "/api/dostk/chart")[0].json_body["tic_scope"] == "5"


# -- instrument master -----------------------------------------------------------


def test_master_both_markets_mapping(tmp_path):
    transport = with_token(MockTransport())
    transport.add(
        "POST",
        "/api/dostk/stkinfo",
        json_response(fixture("master_kospi_ka10099.json")),
        json_response(fixture("master_kosdaq_ka10099.json")),
    )
    adapter = make_adapter(tmp_path, transport)

    instruments = adapter.list_instruments()
    assert [i.instrument_id for i in instruments] == ["005930", "000660", "247540"]
    samsung = instruments[0]
    assert samsung.name == "삼성전자"
    assert samsung.market == "KOSPI"
    assert samsung.sector == "전기전자"
    assert samsung.listed_date == date(1975, 6, 11)
    assert samsung.listed_shares == 5969782550
    assert samsung.isin is None
    assert samsung.ticker == "005930"
    assert instruments[2].market == "KOSDAQ"
    bodies = [r.json_body for r in requests_to(transport, "/api/dostk/stkinfo")]
    assert bodies == [{"mrkt_tp": "0"}, {"mrkt_tp": "10"}]
    assert all(
        r.headers["api-id"] == "ka10099" for r in requests_to(transport, "/api/dostk/stkinfo")
    )


# -- investor flow / index -------------------------------------------------------


def test_investor_flow_mapping(tmp_path):
    transport = with_token(MockTransport())
    transport.add("POST", "/api/dostk/stkinfo", json_response(fixture("investor_ka10059.json")))
    adapter = make_adapter(tmp_path, transport)

    records = adapter.fetch_investor_flow(SAMSUNG, date(2026, 12, 10), FRI)
    assert [(r.day, r.investor_class) for r in records] == [
        (date(2026, 12, 10), "individual"),
        (date(2026, 12, 10), "foreign"),
        (date(2026, 12, 10), "institution"),
        (FRI, "individual"),
        (FRI, "foreign"),
        (FRI, "institution"),
    ]
    by_class = {r.investor_class: r for r in records if r.day == FRI}
    assert by_class["individual"].net_buy_amount == Decimal(-12345) * Decimal(1_000_000)
    assert by_class["foreign"].net_buy_amount == Decimal(23456) * Decimal(1_000_000)
    assert by_class["institution"].net_buy_amount == Decimal(-11111) * Decimal(1_000_000)
    assert all(r.net_buy_volume is None for r in records)
    assert all(r.provider == "kiwoom" and r.data_kind == "live" for r in records)
    assert by_class["foreign"].available_ts == datetime(2026, 12, 11, 6, 31, tzinfo=UTC)
    req = requests_to(transport, "/api/dostk/stkinfo")[0]
    assert req.headers["api-id"] == "ka10059"
    assert req.json_body == {
        "dt": "20261211",
        "stk_cd": "005930",
        "amt_qty_tp": "1",
        "trde_tp": "0",
        "unit_tp": "1",
    }


def test_index_bars_mapping(tmp_path):
    transport = with_token(MockTransport())
    transport.add("POST", "/api/dostk/chart", json_response(fixture("index_ka20006.json")))
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_index_bars("0001", "1d", FRI)
    assert len(bars) == 1
    bar = bars[0]
    assert bar.instrument_id == "0001"
    assert bar.market == "INDEX"
    assert bar.close == Decimal("2675.89")
    assert bar.volume == 456789000
    assert bar.amount == Decimal(12345678) * Decimal(1_000_000)
    assert bar.bar_start == datetime(2026, 12, 11, 0, 0, tzinfo=UTC)
    req = requests_to(transport, "/api/dostk/chart")[0]
    assert req.headers["api-id"] == "ka20006"
    assert req.json_body == {"inds_cd": "001", "base_dt": "20261211"}

    adapter.fetch_index_bars("1001", "1d", FRI)
    assert requests_to(transport, "/api/dostk/chart")[1].json_body["inds_cd"] == "101"

    with pytest.raises(ValueError):
        adapter.fetch_index_bars("9999", "1d", FRI)
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_index_bars("0001", "1m", FRI)


# -- errors ------------------------------------------------------------------------


def test_auth_error_retries_once_with_fresh_token(tmp_path):
    transport = with_token(MockTransport(), "token.json", "token2.json")
    transport.add(
        "POST",
        "/api/dostk/chart",
        json_response(fixture("error_auth.json")),
        json_response(fixture("daily_ka10081.json")),
    )
    adapter = make_adapter(tmp_path, transport)

    bars = adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(bars) == 1
    assert len(requests_to(transport, "/oauth2/token")) == 2
    chart_reqs = requests_to(transport, "/api/dostk/chart")
    assert chart_reqs[0].headers["authorization"] == "Bearer test-token-1"
    assert chart_reqs[1].headers["authorization"] == "Bearer test-token-2"


def test_auth_error_twice_raises(tmp_path):
    transport = with_token(MockTransport(), "token.json", "token2.json")
    transport.add(
        "POST",
        "/api/dostk/chart",
        json_response(fixture("error_auth.json")),
        json_response(fixture("error_auth.json")),
    )
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(ProviderAuthError):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(requests_to(transport, "/api/dostk/chart")) == 2


def test_rate_limit_message_retried_then_success(tmp_path):
    sleeps: list[float] = []
    transport = with_token(MockTransport())
    transport.add(
        "POST",
        "/api/dostk/chart",
        json_response(fixture("error_rate_limit.json")),
        json_response(fixture("daily_ka10081.json")),
    )
    adapter = make_adapter(tmp_path, transport, sleeps=sleeps)

    bars = adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(bars) == 1
    assert len(requests_to(transport, "/api/dostk/chart")) == 2
    assert sleeps  # retry wait went through the injectable sleep


def test_http_429_retry_after_and_exhaustion(tmp_path):
    transport = with_token(MockTransport())
    transport.add(
        "POST",
        "/api/dostk/chart",
        HttpResponse(429, {"Retry-After": "0"}, b"too many requests"),
        json_response(fixture("daily_ka10081.json")),
    )
    adapter = make_adapter(tmp_path, transport)
    assert len(adapter.fetch_bars(SAMSUNG, "1d", FRI)) == 1

    transport2 = with_token(MockTransport())
    transport2.add(
        "POST",
        "/api/dostk/chart",
        HttpResponse(429, {"Retry-After": "2"}, b"too many requests"),
    )
    adapter2 = make_adapter(tmp_path, transport2)
    with pytest.raises(ProviderRateLimitError) as excinfo:
        adapter2.fetch_bars(SAMSUNG, "1d", FRI)
    assert excinfo.value.retry_after == 2.0
    assert len(requests_to(transport2, "/api/dostk/chart")) == 4  # retry policy cap


def test_malformed_and_empty_and_generic_error(tmp_path):
    transport = with_token(MockTransport())
    transport.add(
        "POST",
        "/api/dostk/chart",
        json_response(fixture("malformed_missing_list.json")),
        HttpResponse(200, {"Content-Type": "application/json"}, b"not json"),
        json_response(fixture("empty_daily.json")),
        json_response(fixture("error_generic.json")),
    )
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(ProviderInvalidResponse):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    with pytest.raises(ProviderInvalidResponse):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert adapter.fetch_bars(SAMSUNG, "1d", FRI) == []
    with pytest.raises(ProviderError) as excinfo:
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert excinfo.value.code == "20"
    assert not isinstance(excinfo.value, ProviderAuthError)


# -- unconfigured / capabilities ---------------------------------------------------


def test_unconfigured_no_network(tmp_path):
    transport = MockTransport()  # any request would raise AssertionError
    settings = Settings(kiwoom_app_key="", kiwoom_app_secret="", data_dir=tmp_path)
    adapter = KiwoomAdapter(settings, transport, clock=FakeClock(), sleep=lambda _s: None)

    assert adapter.is_configured() is False
    assert adapter.capabilities()
    status = adapter.status()
    assert status["configured"] is False
    assert status["live_verified"] is False
    health = adapter.health_check()
    assert health.state == "not_configured"
    assert adapter.list_instruments() == []
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_index_bars("0001", "1d", FRI)
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_investor_flow(SAMSUNG, FRI, FRI)
    assert transport.requests == []


def test_capability_matrix_complete(tmp_path):
    adapter = make_adapter(tmp_path, MockTransport())
    matrix = {c.capability: c for c in adapter.capabilities()}
    assert set(matrix) == set(Capability)
    supported = {c for c, info in matrix.items() if info.supported}
    assert supported == {
        Capability.INSTRUMENT_MASTER,
        Capability.HISTORICAL_BARS,
        Capability.INTRADAY_BARS,
        Capability.INDEX_BARS,
        Capability.INVESTOR_FLOW,
    }
    assert matrix[Capability.HISTORICAL_BARS].intervals == ("1d", "1w", "1M")
    assert matrix[Capability.INTRADAY_BARS].intervals == ("1m", "5m")
    assert matrix[Capability.MARKET_SESSION].supported is False
    assert "weekday" in matrix[Capability.MARKET_SESSION].notes
    policy = adapter.rate_limit_policy()
    assert policy.requests_per_second == 5.0
    assert policy.burst == 1


def test_unsupported_capabilities_raise_without_network(tmp_path):
    transport = MockTransport()
    adapter = make_adapter(tmp_path, transport)

    with pytest.raises(UnsupportedCapability):
        adapter.instrument_history("005930")
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_financials(SAMSUNG, 2026, "11011")
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_disclosures(SAMSUNG, FRI, FRI)
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_corporate_actions(SAMSUNG, FRI, FRI)
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_bars(SAMSUNG, "15m", FRI)
    assert transport.requests == []


def test_health_check_configured_probe(tmp_path):
    transport = with_token(MockTransport())
    adapter = make_adapter(tmp_path, transport)
    health = adapter.health_check()
    assert health.state == "ok"
    assert health.configured is True
    assert len(requests_to(transport, "/oauth2/token")) == 1

    transport2 = MockTransport()
    transport2.add("POST", "/oauth2/token", HttpResponse(401, {}, b"unauthorized"))
    adapter2 = make_adapter(tmp_path, transport2)
    assert adapter2.health_check().state == "auth_failed"


def test_market_session_weekday_fallback(tmp_path):
    adapter = make_adapter(tmp_path, MockTransport())
    monday = adapter.market_session(date(2026, 12, 14))
    assert monday.is_trading_day is True
    assert (monday.open_kst, monday.close_kst) == ("09:00", "15:30")
    saturday = adapter.market_session(date(2026, 12, 12))
    assert saturday.is_trading_day is False
