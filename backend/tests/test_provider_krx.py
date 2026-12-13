"""KRX Open API adapter contract tests (WO-MSP-0002 Stage 02).

All payloads are spec-shaped fixtures with invented values — no real
KRX key exists and live behaviour is UNVERIFIED. MockTransport exercises
the real request construction, caching, retry, and error normalization.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.models import Instrument
from app.providers import build_provider
from app.providers.contract import (
    Capability,
    ProviderAuthError,
    ProviderInvalidResponse,
    ProviderNetworkError,
    ProviderNotConfigured,
    ProviderRateLimitError,
    UnsupportedCapability,
)
from app.providers.krx import KrxAdapter
from app.providers.transport import (
    HttpResponse,
    MockTransport,
    TransportNetworkError,
    json_response,
)

FIXTURES = Path(__file__).parent / "fixtures" / "krx"
FRI = date(2026, 12, 11)  # Friday
# Fri 2026-12-11 10:00 KST.
CLOCK = datetime(2026, 12, 11, 1, 0, tzinfo=UTC)

SAMSUNG = Instrument("005930", "KR7005930003", "005930", "삼성전자", market="KOSPI")
HYNIX = Instrument("000660", "KR7000660001", "000660", "SK하이닉스", market="KOSPI")
NAVER = Instrument("035420", "KR7035420009", "035420", "NAVER", market="KOSPI")


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_adapter(tmp_path, transport, *, clock=CLOCK, key="t") -> KrxAdapter:
    settings = Settings(krx_api_key=key, data_dir=tmp_path)
    return KrxAdapter(settings, transport, clock=lambda: clock, sleep=lambda _: None)


def base_info_transport() -> MockTransport:
    transport = MockTransport()
    transport.add("GET", "sto/stk_isu_base_info", json_response(fixture("base_info_kospi.json")))
    transport.add("GET", "sto/ksq_isu_base_info", json_response(fixture("base_info_kosdaq.json")))
    transport.add("GET", "sto/knx_isu_base_info", json_response(fixture("base_info_konex.json")))
    return transport


def daily_transport() -> MockTransport:
    transport = MockTransport()
    transport.add("GET", "sto/stk_bydd_trd", json_response(fixture("daily_kospi.json")))
    return transport


# -- request shape ---------------------------------------------------------


def test_request_shape_auth_header_and_basdd(tmp_path):
    transport = daily_transport()
    adapter = make_adapter(tmp_path, transport)
    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    (request,) = transport.requests
    assert request.method == "GET"
    assert request.url == "https://data-dbg.krx.co.kr/svc/apis/sto/stk_bydd_trd"
    assert request.headers["AUTH_KEY"] == "t"
    assert request.params == {"basDd": "20261211"}


def test_daily_endpoint_selected_by_market(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/ksq_bydd_trd", json_response(fixture("empty.json")))
    adapter = make_adapter(tmp_path, transport)
    kosdaq = Instrument("247540", None, "247540", "에코프로비엠", market="KOSDAQ")
    assert adapter.fetch_bars(kosdaq, "1d", FRI) == []
    assert transport.requests[0].path.endswith("sto/ksq_bydd_trd")


# -- instrument master -------------------------------------------------------


def test_list_instruments_merges_three_markets(tmp_path):
    transport = base_info_transport()
    adapter = make_adapter(tmp_path, transport)
    instruments = adapter.list_instruments()
    assert [i.instrument_id for i in instruments] == ["005930", "000660", "247540", "123450"]
    assert [i.market for i in instruments] == ["KOSPI", "KOSPI", "KOSDAQ", "KONEX"]
    assert len(transport.requests) == 3
    assert {r.params["basDd"] for r in transport.requests} == {"20261211"}


def test_base_info_field_mapping(tmp_path):
    adapter = make_adapter(tmp_path, base_info_transport())
    samsung = adapter.list_instruments()[0]
    assert samsung.isin == "KR7005930003"
    assert samsung.name == "삼성전자"  # ISU_ABBRV preferred over ISU_NM
    assert samsung.sector == "전기전자"
    assert samsung.listed_date == date(1975, 6, 11)
    assert samsung.par_value == Decimal(100)
    assert samsung.listed_shares == 5_919_637_922
    hynix = adapter.list_instruments()[1]
    assert hynix.par_value == Decimal(5000)  # comma number parsed


def test_list_instruments_steps_back_when_today_empty(tmp_path):
    transport = MockTransport()
    empty = json_response(fixture("empty.json"))
    transport.add(
        "GET", "sto/stk_isu_base_info", empty, json_response(fixture("base_info_kospi.json"))
    )
    transport.add(
        "GET", "sto/ksq_isu_base_info", empty, json_response(fixture("base_info_kosdaq.json"))
    )
    transport.add(
        "GET", "sto/knx_isu_base_info", empty, json_response(fixture("base_info_konex.json"))
    )
    saturday = datetime(2026, 12, 12, 1, 0, tzinfo=UTC)  # Sat 10:00 KST
    adapter = make_adapter(tmp_path, transport, clock=saturday)
    instruments = adapter.list_instruments()
    assert len(instruments) == 4
    bas_dds = [r.params["basDd"] for r in transport.requests]
    assert bas_dds == ["20261212"] * 3 + ["20261211"] * 3


def test_instrument_snapshot_cached_per_day(tmp_path):
    transport = base_info_transport()
    adapter = make_adapter(tmp_path, transport)
    first = adapter.instrument_snapshot(FRI)
    second = adapter.instrument_snapshot(FRI)
    assert first == second
    assert len(transport.requests) == 3  # second call served from cache


# -- daily bars ---------------------------------------------------------------


def test_daily_bar_exact_parse(tmp_path):
    adapter = make_adapter(tmp_path, daily_transport())
    (bar,) = adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert bar.instrument_id == "005930"
    assert bar.isin == "KR7005930003"
    assert bar.market == "KOSPI"
    assert bar.open == Decimal(70200)
    assert bar.high == Decimal(72000)
    assert bar.low == Decimal(69800)
    assert bar.close == Decimal(71500)
    assert bar.volume == 12_345_678
    assert bar.amount == Decimal(876543210000)
    assert bar.interval == "1d"
    assert bar.provider == "krx"
    assert bar.data_kind == "live"
    assert bar.price_basis == "raw"
    assert bar.quality_flags == ()


def test_daily_bar_timestamps_pit_delay(tmp_path):
    adapter = make_adapter(tmp_path, daily_transport())
    (bar,) = adapter.fetch_bars(SAMSUNG, "1d", FRI)
    # bar_start: Fri 09:00 KST = Fri 00:00 UTC.
    assert bar.bar_start == datetime(2026, 12, 11, 0, 0, tzinfo=UTC)
    assert bar.event_ts == bar.bar_start
    assert bar.received_ts == CLOCK
    # available_ts: next day 08:00 KST = Fri 23:00 UTC (publication delay),
    # strictly after received_ts in this scenario.
    assert bar.available_ts == datetime(2026, 12, 11, 23, 0, tzinfo=UTC)
    assert bar.available_ts > bar.received_ts


def test_missing_instrument_row_is_valid_empty(tmp_path):
    adapter = make_adapter(tmp_path, daily_transport())
    missing = Instrument("999999", None, "999999", "없음", market="KOSPI")
    assert adapter.fetch_bars(missing, "1d", FRI) == []


def test_zero_ohlc_row_flagged(tmp_path):
    adapter = make_adapter(tmp_path, daily_transport())
    (bar,) = adapter.fetch_bars(NAVER, "1d", FRI)
    assert bar.close == Decimal(0)
    assert bar.quality_flags == ("zero_ohlc",)


def test_market_day_cache_one_request_for_two_instruments(tmp_path):
    transport = daily_transport()
    adapter = make_adapter(tmp_path, transport)
    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    adapter.fetch_bars(HYNIX, "1d", FRI)
    adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(transport.requests) == 1


# -- range + weekly -------------------------------------------------------------

WEEK_ROWS = {  # basDd -> (open, high, low, close, volume, amount)
    "20261207": (70000, 70500, 69800, 70200, 100, 7_000_000),
    "20261208": (70200, 71000, 70100, 70800, 200, 14_100_000),
    "20261209": (70800, 70900, 70000, 70100, 300, 21_100_000),
    "20261210": (70100, 70600, 69900, 70500, 400, 28_100_000),
    "20261211": (70500, 71500, 70400, 71400, 500, 35_500_000),
    "20261214": (71400, 72000, 71300, 71900, 600, 43_000_000),
    "20261215": (71900, 72100, 71500, 71600, 700, 50_200_000),
}


def week_transport() -> MockTransport:
    def handler(request):
        bas_dd = request.params["basDd"]
        if bas_dd not in WEEK_ROWS:
            return json_response({"OutBlock_1": []})
        o, h, low, c, v, a = WEEK_ROWS[bas_dd]
        return json_response(
            {
                "OutBlock_1": [
                    {
                        "BAS_DD": bas_dd,
                        "ISU_CD": "005930",
                        "ISU_NM": "삼성전자",
                        "TDD_OPNPRC": f"{o:,}",
                        "TDD_HGPRC": f"{h:,}",
                        "TDD_LWPRC": f"{low:,}",
                        "TDD_CLSPRC": f"{c:,}",
                        "ACC_TRDVOL": f"{v:,}",
                        "ACC_TRDVAL": f"{a:,}",
                    }
                ]
            }
        )

    transport = MockTransport()
    transport.add_handler(lambda req: req.path.endswith("sto/stk_bydd_trd"), handler)
    return transport


def test_fetch_bars_range_weekdays_only(tmp_path):
    transport = week_transport()
    adapter = make_adapter(tmp_path, transport)
    bars = adapter.fetch_bars_range(SAMSUNG, "1d", FRI, date(2026, 12, 15))
    assert [b.close for b in bars] == [Decimal(71400), Decimal(71900), Decimal(71600)]
    requested = [r.params["basDd"] for r in transport.requests]
    assert requested == ["20261211", "20261214", "20261215"]  # Sat/Sun skipped


def test_weekly_aggregation(tmp_path):
    transport = week_transport()
    adapter = make_adapter(tmp_path, transport)
    (bar,) = adapter.fetch_bars(SAMSUNG, "1w", date(2026, 12, 9))  # Wednesday
    assert bar.interval == "1w"
    # bar_start: Monday 2026-12-07 09:00 KST = 00:00 UTC.
    assert bar.bar_start == datetime(2026, 12, 7, 0, 0, tzinfo=UTC)
    assert bar.open == Decimal(70000)  # Monday open
    assert bar.high == Decimal(71500)
    assert bar.low == Decimal(69800)
    assert bar.close == Decimal(71400)  # Friday close
    assert bar.volume == 1500
    assert bar.amount == Decimal(105800000)
    # Available once Friday's bar is published: Sat 08:00 KST = Fri 23:00 UTC.
    assert bar.available_ts == datetime(2026, 12, 11, 23, 0, tzinfo=UTC)
    requested = [r.params["basDd"] for r in transport.requests]
    assert requested == ["20261207", "20261208", "20261209", "20261210", "20261211"]


def test_weekly_range_one_bar_per_week(tmp_path):
    adapter = make_adapter(tmp_path, week_transport())
    bars = adapter.fetch_bars_range(SAMSUNG, "1w", date(2026, 12, 7), date(2026, 12, 15))
    assert len(bars) == 2
    assert bars[1].close == Decimal(71600)  # Tue of second week is last day present


# -- index bars ------------------------------------------------------------------


def test_index_bar_parse_and_exact_name_filter(tmp_path):
    transport = MockTransport()
    transport.add("GET", "idx/kospi_dd_trd", json_response(fixture("index_kospi.json")))
    adapter = make_adapter(tmp_path, transport)
    (bar,) = adapter.fetch_index_bars("0001", "1d", FRI)
    # 코스피 selected, not 코스피 200 (which appears first in the fixture).
    assert bar.close == Decimal("2650.12")
    assert bar.open == Decimal("2640.00")
    assert bar.high == Decimal("2655.50")
    assert bar.low == Decimal("2638.20")
    assert bar.volume == 450_123_456
    assert bar.amount == Decimal(9876543210000)
    assert bar.market == "INDEX"
    assert bar.instrument_id == "0001"
    assert bar.available_ts == datetime(2026, 12, 11, 23, 0, tzinfo=UTC)
    assert transport.requests[0].path.endswith("idx/kospi_dd_trd")


def test_index_kosdaq_and_unknown_code(tmp_path):
    transport = MockTransport()
    transport.add("GET", "idx/kosdaq_dd_trd", json_response(fixture("index_kosdaq.json")))
    adapter = make_adapter(tmp_path, transport)
    (bar,) = adapter.fetch_index_bars("1001", "1d", FRI)
    assert bar.close == Decimal("870.45")
    with pytest.raises(ValueError, match="unknown index_code"):
        adapter.fetch_index_bars("1028", "1d", FRI)


def test_index_empty_is_valid_empty(tmp_path):
    transport = MockTransport()
    transport.add("GET", "idx/kospi_dd_trd", json_response(fixture("empty.json")))
    adapter = make_adapter(tmp_path, transport)
    assert adapter.fetch_index_bars("0001", "1d", FRI) == []


def test_index_weekly_aggregation(tmp_path):
    transport = MockTransport()
    transport.add("GET", "idx/kospi_dd_trd", json_response(fixture("index_kospi.json")))
    adapter = make_adapter(tmp_path, transport)
    (bar,) = adapter.fetch_index_bars("0001", "1w", FRI)
    assert bar.interval == "1w"
    assert bar.close == Decimal("2650.12")
    assert bar.volume == 450_123_456 * 5  # same fixture row each weekday
    assert len(transport.requests) == 5


# -- errors ------------------------------------------------------------------------


def test_401_auth_error_no_retry(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_bydd_trd", json_response({"error": "unauthorized"}, status=401))
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderAuthError):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(transport.requests) == 1


def test_429_then_success_retries(tmp_path):
    transport = MockTransport()
    transport.add(
        "GET",
        "sto/stk_bydd_trd",
        json_response({}, status=429, headers={"Retry-After": "0"}),
        json_response(fixture("daily_kospi.json")),
    )
    adapter = make_adapter(tmp_path, transport)
    (bar,) = adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert bar.close == Decimal(71500)
    assert len(transport.requests) == 2


def test_429_exhausted_raises_rate_limit_with_retry_after(tmp_path):
    transport = MockTransport()
    transport.add(
        "GET", "sto/stk_bydd_trd", json_response({}, status=429, headers={"Retry-After": "2"})
    )
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderRateLimitError) as excinfo:
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert excinfo.value.retry_after == 2.0
    assert excinfo.value.retryable is True
    assert len(transport.requests) == 4  # RetryPolicy.max_attempts


def test_5xx_then_success_retries(tmp_path):
    transport = MockTransport()
    transport.add(
        "GET",
        "sto/stk_bydd_trd",
        json_response({}, status=503),
        json_response(fixture("daily_kospi.json")),
    )
    adapter = make_adapter(tmp_path, transport)
    (bar,) = adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert bar.close == Decimal(71500)
    assert len(transport.requests) == 2


def test_5xx_exhausted_raises_network_error(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_bydd_trd", json_response({}, status=500))
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderNetworkError):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(transport.requests) == 4


def test_malformed_json_invalid_response(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_bydd_trd", HttpResponse(200, {}, b"not json"))
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderInvalidResponse):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    assert len(transport.requests) == 1


def test_missing_outblock_invalid_response(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_bydd_trd", json_response({"OutBlock_2": []}))
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderInvalidResponse):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)


def test_empty_outblock_is_valid_empty(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_bydd_trd", json_response(fixture("empty.json")))
    adapter = make_adapter(tmp_path, transport)
    assert adapter.fetch_bars(SAMSUNG, "1d", FRI) == []


def test_non_numeric_price_invalid_response(tmp_path):
    payload = fixture("daily_kospi.json")
    payload["OutBlock_1"][0]["TDD_CLSPRC"] = "abc"
    transport = MockTransport()
    transport.add("GET", "sto/stk_bydd_trd", json_response(payload))
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderInvalidResponse):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)


# -- unconfigured / capabilities ------------------------------------------------------


def test_unconfigured_list_instruments_empty_no_network(tmp_path):
    transport = MockTransport()  # no routes: any call would raise
    adapter = make_adapter(tmp_path, transport, key="")
    assert adapter.is_configured() is False
    assert adapter.list_instruments() == []
    assert transport.requests == []
    # Stage 01 compatibility: factory-built live provider lists [].
    provider = build_provider("krx", Settings(krx_api_key="", data_dir=tmp_path))
    assert provider.list_instruments() == []


def test_unconfigured_fetch_raises(tmp_path):
    adapter = make_adapter(tmp_path, MockTransport(), key="")
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_bars(SAMSUNG, "1d", FRI)
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_bars_range(SAMSUNG, "1d", FRI, FRI)
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_index_bars("0001", "1d", FRI)
    with pytest.raises(ProviderNotConfigured):
        adapter.instrument_snapshot(FRI)


def test_unconfigured_status_capabilities_health_no_network(tmp_path):
    transport = MockTransport()
    adapter = make_adapter(tmp_path, transport, key="")
    status = adapter.status()
    assert status["configured"] is False
    assert status["live_verified"] is False
    assert status["data_kind"] == "live"
    health = adapter.health_check()
    assert health.state == "not_configured"
    assert transport.requests == []


def test_capability_matrix_complete(tmp_path):
    adapter = make_adapter(tmp_path, MockTransport())
    matrix = {c.capability: c for c in adapter.capabilities()}
    assert set(matrix) == set(Capability)
    supported = {cap for cap, info in matrix.items() if info.supported}
    assert supported == {
        Capability.INSTRUMENT_MASTER,
        Capability.HISTORICAL_BARS,
        Capability.INDEX_BARS,
    }
    assert matrix[Capability.HISTORICAL_BARS].intervals == ("1d", "1w")
    assert matrix[Capability.INDEX_BARS].intervals == ("1d", "1w")
    assert matrix[Capability.INTRADAY_BARS].supported is False
    # Per-service approval caveat is declared, not hidden.
    assert "per-service" in matrix[Capability.INSTRUMENT_MASTER].notes


def test_rate_limit_policy_declared(tmp_path):
    adapter = make_adapter(tmp_path, MockTransport())
    policy = adapter.rate_limit_policy()
    assert policy.requests_per_second == 5.0
    assert policy.daily_quota == 10_000


def test_unsupported_capabilities_raise(tmp_path):
    adapter = make_adapter(tmp_path, MockTransport())
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_bars(SAMSUNG, "1m", FRI)
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_bars(SAMSUNG, "5m", FRI)
    with pytest.raises(UnsupportedCapability):
        adapter.instrument_history("005930")
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_investor_flow(SAMSUNG, FRI, FRI)
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_financials(SAMSUNG, 2026, "11011")
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_disclosures(SAMSUNG, FRI, FRI)
    with pytest.raises(UnsupportedCapability):
        adapter.fetch_corporate_actions(SAMSUNG, FRI, FRI)


def test_market_session_weekday_fallback(tmp_path):
    adapter = make_adapter(tmp_path, MockTransport())
    monday = adapter.market_session(date(2026, 12, 7))
    assert monday.is_trading_day is True
    assert monday.open_kst == "09:00"
    saturday = adapter.market_session(date(2026, 12, 12))
    assert saturday.is_trading_day is False


# -- health -----------------------------------------------------------------------------


def test_health_ok_probe(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_isu_base_info", json_response(fixture("base_info_kospi.json")))
    adapter = make_adapter(tmp_path, transport)
    health = adapter.health_check()
    assert health.state == "ok"
    assert health.configured is True
    assert "20261211" in health.detail


def test_health_auth_failed(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_isu_base_info", json_response({}, status=401))
    adapter = make_adapter(tmp_path, transport)
    assert adapter.health_check().state == "auth_failed"


def test_health_unreachable_on_network_error(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_isu_base_info", TransportNetworkError("boom"))
    adapter = make_adapter(tmp_path, transport)
    assert adapter.health_check().state == "unreachable"
    assert len(transport.requests) == 4  # retryable, exhausted


def test_health_degraded_when_no_rows_in_step_back_window(tmp_path):
    transport = MockTransport()
    transport.add("GET", "sto/stk_isu_base_info", json_response(fixture("empty.json")))
    adapter = make_adapter(tmp_path, transport)
    assert adapter.health_check().state == "degraded"
    assert len(transport.requests) == 8  # today + 7 step-back days
