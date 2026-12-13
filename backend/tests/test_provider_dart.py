"""OpenDART adapter contract tests (Stage 02).

MockTransport + spec-shaped fixtures only: no credentials, no network.
Live behaviour is UNVERIFIED until the Final API Configuration Gate.
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.models import Instrument
from app.providers.contract import (
    Capability,
    ErrorKind,
    ProviderAuthError,
    ProviderError,
    ProviderInvalidResponse,
    ProviderNetworkError,
    ProviderNotConfigured,
    ProviderRateLimitError,
    UnsupportedCapability,
)
from app.providers.dart import DartAdapter
from app.providers.transport import HttpResponse, MockTransport, json_response

FIXTURES = Path(__file__).parent / "fixtures" / "dart"
API_KEY = "t" * 40
SAMSUNG = Instrument(instrument_id="005930", isin=None, ticker="005930", name="삼성전자", market="")


def fixture_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def corp_code_zip_response() -> HttpResponse:
    """Build the corpCode ZIP in-test from the XML fixture (text-only repo)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("CORPCODE.xml", (FIXTURES / "corpcode.xml").read_bytes())
    return HttpResponse(200, {"Content-Type": "application/zip"}, buffer.getvalue())


def make_adapter(tmp_path, transport: MockTransport, *, configured: bool = True) -> DartAdapter:
    settings = Settings(dart_api_key=API_KEY if configured else "", data_dir=tmp_path)
    adapter = DartAdapter(settings, transport)
    # Keep tests fast: retry/rate-limit *logic* is exercised, real sleeping
    # is not (policy values are asserted separately).
    adapter.client.rate_limiter = None
    adapter.client._sleep = lambda _seconds: None
    return adapter


def adapter_with_corp(tmp_path, transport: MockTransport) -> DartAdapter:
    transport.add("GET", "corpCode.xml", corp_code_zip_response())
    return make_adapter(tmp_path, transport)


def status_payload(status: str, message: str = "sample") -> dict:
    return {"status": status, "message": message}


# -- capability matrix / configuration ---------------------------------------


def test_capability_matrix_complete(tmp_path):
    adapter = make_adapter(tmp_path, MockTransport())
    matrix = {c.capability: c.supported for c in adapter.capabilities()}
    assert set(matrix) == set(Capability)
    assert {c for c, ok in matrix.items() if ok} == {
        Capability.INSTRUMENT_MASTER,
        Capability.FUNDAMENTALS,
        Capability.DISCLOSURES,
        Capability.CORPORATE_ACTIONS,
    }
    notes = {c.capability: c.notes for c in adapter.capabilities()}
    assert "market=''" in notes[Capability.INSTRUMENT_MASTER]
    assert "terms (ratio/cash) not parsed" in notes[Capability.CORPORATE_ACTIONS]


def test_rate_limit_policy(tmp_path):
    policy = make_adapter(tmp_path, MockTransport()).rate_limit_policy()
    assert policy.requests_per_second == 5.0
    assert policy.daily_quota == 20000


def test_unconfigured_no_network_and_fetch_raises(tmp_path):
    transport = MockTransport()  # no routes: any call would fail the test
    adapter = make_adapter(tmp_path, transport, configured=False)
    assert adapter.is_configured() is False
    # Stage 01 F04 contract: unconfigured live providers return [].
    assert adapter.list_instruments() == []
    assert adapter.status()["configured"] is False
    assert adapter.status()["live_verified"] is False
    assert adapter.health_check().state == "not_configured"
    with pytest.raises(ProviderNotConfigured):
        adapter.corp_code_map()
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31))
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_financials(SAMSUNG, 2023, "11011")
    with pytest.raises(ProviderNotConfigured):
        adapter.fetch_corporate_actions(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31))
    assert transport.requests == []


def test_fetch_bars_unsupported_configured_and_unconfigured(tmp_path):
    for configured in (True, False):
        adapter = make_adapter(tmp_path, MockTransport(), configured=configured)
        with pytest.raises(UnsupportedCapability) as excinfo:
            adapter.fetch_bars(SAMSUNG, "1d", date(2024, 3, 12))
        assert excinfo.value.kind == ErrorKind.UNSUPPORTED


# -- corpCode master -----------------------------------------------------------


def test_corp_code_map_listed_only_and_cached(tmp_path):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    assert adapter.corp_code_map() == {"005930": "00126380", "000660": "00164779"}
    assert adapter.corp_code_map() == {"005930": "00126380", "000660": "00164779"}
    assert len(transport.requests) == 1  # cached in instance
    request = transport.requests[0]
    assert request.params["crtfc_key"] == API_KEY
    assert request.headers["User-Agent"] == "MSPilot0001/0.2"


def test_list_instruments_mapping(tmp_path):
    adapter = adapter_with_corp(tmp_path, MockTransport())
    instruments = adapter.list_instruments()
    assert [(i.instrument_id, i.name) for i in instruments] == [
        ("005930", "삼성전자"),
        ("000660", "SK하이닉스"),
    ]
    assert all(i.isin is None and i.market == "" for i in instruments)


def test_corp_code_error_xml_maps_to_auth(tmp_path):
    transport = MockTransport()
    transport.add(
        "GET",
        "corpCode.xml",
        HttpResponse(200, {}, (FIXTURES / "corpcode_error_010.xml").read_bytes()),
    )
    adapter = make_adapter(tmp_path, transport)
    with pytest.raises(ProviderAuthError) as excinfo:
        adapter.corp_code_map()
    assert excinfo.value.code == "010"


# -- disclosures ---------------------------------------------------------------


def test_disclosures_pagination_and_mapping(tmp_path):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add(
        "GET",
        "list.json",
        json_response(fixture_json("disclosures_page1.json")),
        json_response(fixture_json("disclosures_page2.json")),
    )
    records = adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31))
    assert [r.receipt_no for r in records] == [
        "20240312000123",
        "20240131000456",
        "20240201000789",
    ]
    first = records[0]
    assert first.instrument_id == "005930"
    assert first.corp_code == "00126380"
    assert first.report_name == "사업보고서 (2023.12)"
    assert first.receipt_date == date(2024, 3, 12)
    assert first.filer == "삼성전자"
    assert first.provider == "dart"
    # Receipt date 18:00 KST == 09:00 UTC, conservative end-of-day PIT bound.
    assert first.available_ts == datetime(2024, 3, 12, 9, 0, tzinfo=UTC)
    list_requests = [r for r in transport.requests if r.path.endswith("list.json")]
    assert [r.params["page_no"] for r in list_requests] == [1, 2]
    assert list_requests[0].params["corp_code"] == "00126380"
    assert list_requests[0].params["bgn_de"] == "20240101"
    assert list_requests[0].params["end_de"] == "20241231"
    assert list_requests[0].params["page_count"] == 100
    assert "pblntf_ty" not in list_requests[0].params


def test_disclosures_no_data_013_is_empty_not_error(tmp_path):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add("GET", "list.json", json_response(fixture_json("status_013.json")))
    assert adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 1, 31)) == []


def test_unknown_stock_code_raises_value_error(tmp_path):
    adapter = adapter_with_corp(tmp_path, MockTransport())
    unknown = Instrument(instrument_id="999999", isin=None, ticker="999999", name="?")
    with pytest.raises(ValueError, match="corpCode master"):
        adapter.fetch_disclosures(unknown, date(2024, 1, 1), date(2024, 12, 31))


# -- body-status error mapping ---------------------------------------------------


@pytest.mark.parametrize("status", ["010", "011", "012"])
def test_auth_statuses(tmp_path, status):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add("GET", "list.json", json_response(status_payload(status)))
    with pytest.raises(ProviderAuthError) as excinfo:
        adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31))
    assert excinfo.value.code == status
    assert API_KEY not in str(excinfo.value)


def test_rate_limit_020_retried_then_succeeds(tmp_path):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add(
        "GET",
        "list.json",
        json_response(status_payload("020", "요청 제한을 초과하였습니다.")),
        json_response(fixture_json("status_013.json")),
    )
    assert adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31)) == []
    list_requests = [r for r in transport.requests if r.path.endswith("list.json")]
    assert len(list_requests) == 2  # one retry after the 020


def test_rate_limit_020_persistent_raises(tmp_path):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add("GET", "list.json", json_response(status_payload("020")))
    with pytest.raises(ProviderRateLimitError) as excinfo:
        adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31))
    assert excinfo.value.retryable is True
    list_requests = [r for r in transport.requests if r.path.endswith("list.json")]
    assert len(list_requests) == adapter.client.retry.max_attempts


def test_system_error_800_retried_then_succeeds(tmp_path):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add(
        "GET",
        "list.json",
        json_response(status_payload("800")),
        json_response(fixture_json("status_013.json")),
    )
    assert adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31)) == []


@pytest.mark.parametrize("status", ["014", "021", "100"])
def test_other_statuses_are_provider_errors(tmp_path, status):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add("GET", "list.json", json_response(status_payload(status)))
    with pytest.raises(ProviderError) as excinfo:
        adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31))
    assert excinfo.value.code == status
    assert excinfo.value.retryable is False
    assert not isinstance(
        excinfo.value, (ProviderAuthError, ProviderRateLimitError, ProviderNetworkError)
    )


def test_redirect_302_is_invalid_response(tmp_path):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add(
        "GET", "list.json", HttpResponse(302, {"Location": "https://opendart.fss.or.kr/"}, b"")
    )
    with pytest.raises(ProviderInvalidResponse) as excinfo:
        adapter.fetch_disclosures(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31))
    assert excinfo.value.code == "302"


# -- financials ------------------------------------------------------------------


def financials_adapter(tmp_path, transport: MockTransport, *, disclosure_payloads: list[dict]):
    adapter = adapter_with_corp(tmp_path, transport)
    # One route with a response queue: MockTransport matches in
    # registration order, so paginated replies must share one route.
    transport.add("GET", "list.json", *[json_response(p) for p in disclosure_payloads])
    return adapter


def test_financials_parse_and_available_ts_from_receipt(tmp_path):
    transport = MockTransport()
    # The receipt lookup paginates (page 1 declares total_page=2).
    adapter = financials_adapter(
        tmp_path,
        transport,
        disclosure_payloads=[
            fixture_json("disclosures_page1.json"),
            fixture_json("disclosures_page2.json"),
        ],
    )
    transport.add(
        "GET", "fnlttSinglAcntAll.json", json_response(fixture_json("financials_cfs.json"))
    )
    records = adapter.fetch_financials(SAMSUNG, 2023, "11011")
    assert len(records) == 5
    by_statement = {r.statement: r for r in records}
    assert by_statement["BS"].amount == Decimal(455905980000000)  # commas stripped
    assert by_statement["IS"].amount == Decimal(-1234567)  # period amount, not cumulative
    assert by_statement["CF"].amount == Decimal(-2500)  # parenthesised negative
    assert by_statement["SCE"].amount is None  # "-" means no amount
    assert by_statement["CIS"].amount is None  # empty means no amount
    for record in records:
        assert record.instrument_id == "005930"
        assert record.corp_code == "00126380"
        assert record.fiscal_year == 2023
        assert record.report_code == "11011"
        assert record.fs_div == "CFS"
        assert record.currency == "KRW"
        assert record.period_end == date(2023, 12, 31)
        # rcept_no 20240312000123 filed 2024-03-12 -> 18:00 KST == 09:00 UTC.
        assert record.available_ts == datetime(2024, 3, 12, 9, 0, tzinfo=UTC)
    fin_request = next(r for r in transport.requests if "fnlttSinglAcntAll" in r.path)
    assert fin_request.params["fs_div"] == "CFS"
    assert fin_request.params["bsns_year"] == "2023"
    assert fin_request.params["reprt_code"] == "11011"
    lookup = next(r for r in transport.requests if r.path.endswith("list.json"))
    assert lookup.params["pblntf_ty"] == "A"
    assert lookup.params["bgn_de"] == "20230101"
    assert lookup.params["end_de"] == "20241231"


def test_financials_available_ts_none_when_receipt_not_found(tmp_path):
    transport = MockTransport()
    adapter = financials_adapter(
        tmp_path, transport, disclosure_payloads=[fixture_json("status_013.json")]
    )
    transport.add(
        "GET", "fnlttSinglAcntAll.json", json_response(fixture_json("financials_cfs.json"))
    )
    records = adapter.fetch_financials(SAMSUNG, 2023, "11011")
    assert records
    assert all(r.available_ts is None for r in records)  # never fabricated


def test_financials_cfs_no_data_falls_back_to_ofs(tmp_path):
    transport = MockTransport()
    adapter = financials_adapter(
        tmp_path,
        transport,
        disclosure_payloads=[
            fixture_json("disclosures_page1.json"),
            fixture_json("disclosures_page2.json"),
        ],
    )
    transport.add(
        "GET",
        "fnlttSinglAcntAll.json",
        json_response(fixture_json("status_013.json")),
        json_response(fixture_json("financials_ofs.json")),
    )
    records = adapter.fetch_financials(SAMSUNG, 2023, "11011")
    assert len(records) == 1
    assert records[0].fs_div == "OFS"
    assert records[0].amount == Decimal(400000000000000)
    fin_requests = [r for r in transport.requests if "fnlttSinglAcntAll" in r.path]
    assert [r.params["fs_div"] for r in fin_requests] == ["CFS", "OFS"]


def test_financials_both_no_data_is_empty(tmp_path):
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add("GET", "fnlttSinglAcntAll.json", json_response(fixture_json("status_013.json")))
    assert adapter.fetch_financials(SAMSUNG, 2023, "11011") == []
    # No rows -> no receipt lookup call.
    assert not any(r.path.endswith("list.json") for r in transport.requests)


@pytest.mark.parametrize(
    ("report_code", "period_end"),
    [
        ("11013", date(2024, 3, 31)),
        ("11012", date(2024, 6, 30)),
        ("11014", date(2024, 9, 30)),
        ("11011", date(2024, 12, 31)),
    ],
)
def test_financials_period_end_mapping(tmp_path, report_code, period_end):
    transport = MockTransport()
    adapter = financials_adapter(
        tmp_path, transport, disclosure_payloads=[fixture_json("status_013.json")]
    )

    def financials(request):
        row = dict(fixture_json("financials_ofs.json")["list"][0])
        row["reprt_code"] = report_code
        row["bsns_year"] = "2024"
        return json_response({"status": "000", "message": "정상", "list": [row]})

    transport.add_handler(lambda r: "fnlttSinglAcntAll" in r.path, financials)
    records = adapter.fetch_financials(SAMSUNG, 2024, report_code)
    assert records[0].period_end == period_end
    assert records[0].report_code == report_code


def test_financials_invalid_report_code(tmp_path):
    adapter = adapter_with_corp(tmp_path, MockTransport())
    with pytest.raises(ValueError, match="report_code"):
        adapter.fetch_financials(SAMSUNG, 2023, "99999")


# -- corporate actions -----------------------------------------------------------


def test_corporate_actions_keyword_mapping(tmp_path):
    report_names = [
        "주식분할결정",
        "주식병합결정",
        "유상증자결정",
        "무상증자결정",
        "현금ㆍ현물배당결정",
        "회사합병결정",
        "사업보고서 (2023.12)",  # not an action: excluded
        "최대주주등소유주식변동신고서",  # not an action: excluded
    ]
    rows = [
        {
            "corp_code": "00126380",
            "corp_name": "삼성전자",
            "stock_code": "005930",
            "corp_cls": "Y",
            "report_nm": name,
            "rcept_no": f"202402{index + 1:02d}000001",
            "flr_nm": "삼성전자",
            "rcept_dt": f"202402{index + 1:02d}",
            "rm": "",
        }
        for index, name in enumerate(report_names)
    ]
    transport = MockTransport()
    adapter = adapter_with_corp(tmp_path, transport)
    transport.add(
        "GET",
        "list.json",
        json_response(
            {
                "status": "000",
                "message": "정상",
                "page_no": 1,
                "page_count": 100,
                "total_count": len(rows),
                "total_page": 1,
                "list": rows,
            }
        ),
    )
    records = adapter.fetch_corporate_actions(SAMSUNG, date(2024, 1, 1), date(2024, 12, 31))
    assert [r.action_type for r in records] == [
        "split",
        "reverse_split",
        "rights_issue",
        "bonus_issue",
        "dividend",
        "merger",
    ]
    assert records[0].effective_date == date(2024, 2, 1)
    assert records[0].detail == "주식분할결정"
    assert records[0].available_ts == datetime(2024, 2, 1, 9, 0, tzinfo=UTC)
    # Terms are not parsed from filings (documented limitation).
    assert all(r.ratio is None and r.cash_amount is None for r in records)


# -- health ----------------------------------------------------------------------


def test_health_check_configured_ok_on_no_data(tmp_path):
    transport = MockTransport()
    transport.add("GET", "list.json", json_response(fixture_json("status_013.json")))
    adapter = make_adapter(tmp_path, transport)
    health = adapter.health_check()
    assert health.state == "ok"
    assert health.configured is True
    probe = transport.requests[0]
    assert probe.params["page_count"] == 1
    assert "corp_code" not in probe.params
    assert probe.params["bgn_de"] == probe.params["end_de"]


def test_health_check_auth_failed(tmp_path):
    transport = MockTransport()
    transport.add("GET", "list.json", json_response(status_payload("010")))
    adapter = make_adapter(tmp_path, transport)
    health = adapter.health_check()
    assert health.state == "auth_failed"
    assert API_KEY not in health.detail
