"""Mock provider scenarios (WO-MSP-0002 §3.3): determinism + defining
properties of every scenario, asserted numerically. All data is
synthetic mock data; nothing here is a performance claim."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.config import Settings
from app.providers.contract import (
    Capability,
    ProviderAuthError,
    ProviderPaginationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    UnsupportedCapability,
)
from app.providers.mock import MOCK_INSTRUMENTS, SCENARIOS, MockProvider

INST = MOCK_INSTRUMENTS[0]
DAY = date(2026, 9, 1)  # Tuesday, trading day
DAYS = [date(2026, 9, d) for d in (1, 2, 3, 4, 7, 8, 9, 10, 11, 14)]  # 10 trading days
HOLIDAY = date(2026, 12, 25)  # Friday, mock holiday


def make(scenario: str = "normal", seed: int = 42) -> MockProvider:
    return MockProvider(Settings(mock_scenario=scenario, mock_seed=seed))


def hashes(bars) -> list[str]:
    return [b.content_hash() for b in bars]


def daily_returns(scenario: str) -> list[float]:
    provider = make(scenario)
    return [
        float(bar.close / bar.open - 1)
        for inst in MOCK_INSTRUMENTS
        for day in DAYS
        for bar in provider.fetch_bars(inst, "1d", day)
    ]


def daily_ranges(scenario: str) -> list[float]:
    provider = make(scenario)
    return [
        float((bar.high - bar.low) / bar.open)
        for inst in MOCK_INSTRUMENTS
        for day in DAYS
        for bar in provider.fetch_bars(inst, "1d", day)
    ]


# -- configuration / determinism -------------------------------------------


def test_scenario_and_seed_default_from_settings():
    provider = MockProvider(Settings(mock_scenario="bull", mock_seed=7))
    assert provider.scenario == "bull"
    assert provider.seed == 7
    overridden = MockProvider(Settings(mock_scenario="bull", mock_seed=7), scenario="bear", seed=9)
    assert (overridden.scenario, overridden.seed) == ("bear", 9)


def test_unknown_scenario_raises_value_error_listing_valid():
    with pytest.raises(ValueError) as excinfo:
        make("moon")
    for scenario in SCENARIOS:
        assert scenario in str(excinfo.value)


def test_determinism_same_seed_identical_different_seed_differs():
    for scenario in ("normal", "bull", "halt", "revision"):
        first = hashes(make(scenario, seed=42).fetch_bars(INST, "1m", DAY))
        again = hashes(make(scenario, seed=42).fetch_bars(INST, "1m", DAY))
        other_seed = hashes(make(scenario, seed=43).fetch_bars(INST, "1m", DAY))
        assert first == again
        assert first != other_seed


def test_normal_default_seed_is_bit_identical_to_legacy():
    # Aggregate hashes captured from the pre-Stage-02 B0.1 provider for
    # 005930 on 2026-09-01; normal at the default seed must not drift.
    for interval, expected in (
        ("1m", "11208206c530f78d169809b5e917e0029be74585cd5814fea3e968c192fdae73"),
        ("1d", "38d4f91840edade307a044e8b1ad9b6061921c8f95b623894351c42710acf4c3"),
    ):
        bars = make().fetch_bars(INST, interval, DAY)
        payload = json.dumps(
            [(b.content_hash(), str(b.amount), b.available_ts.isoformat(), b.volume) for b in bars]
        )
        assert hashlib.sha256(payload.encode()).hexdigest() == expected


def test_all_bars_labelled_mock():
    for scenario in SCENARIOS:
        if scenario in ("timeout", "auth_failure", "rate_limit", "pagination_failure"):
            continue
        bars = make(scenario).fetch_bars(INST, "1d", DAY)
        assert bars and all(b.data_kind == "mock" and b.provider == "mock" for b in bars)


# -- regime scenarios ---------------------------------------------------------


def test_bull_positive_drift_bear_negative_drift():
    bull, bear, normal = daily_returns("bull"), daily_returns("bear"), daily_returns("normal")
    assert sum(bull) / len(bull) > 0.01  # clearly positive (+2%/day drift)
    assert sum(bear) / len(bear) < -0.01  # clearly negative (-2%/day drift)
    # Same underlying draws: bull/bear shift normal by ~2% either way.
    bull_shift = sum(b - n for b, n in zip(bull, normal, strict=True)) / len(bull)
    bear_shift = sum(n - b for b, n in zip(bear, normal, strict=True)) / len(bear)
    assert 0.015 < bull_shift < 0.025
    assert 0.015 < bear_shift < 0.025


def test_sideways_near_zero_return_and_low_range():
    returns, ranges, normal_ranges = (
        daily_returns("sideways"),
        daily_ranges("sideways"),
        daily_ranges("normal"),
    )
    assert max(abs(r) for r in returns) < 0.005
    assert sum(ranges) / len(ranges) < sum(normal_ranges) / len(normal_ranges) / 3


def test_high_volatility_range_far_above_normal():
    high, normal = daily_ranges("high_volatility"), daily_ranges("normal")
    assert sum(high) / len(high) > 2 * sum(normal) / len(normal)


def test_gap_open_shifted_five_percent_from_base():
    ratios = set()
    for inst in MOCK_INSTRUMENTS:
        for day in DAYS[:5]:
            gap_open = make("gap").fetch_bars(inst, "1m", day)[0].open
            normal_open = make().fetch_bars(inst, "1m", day)[0].open  # == base price
            ratios.add(round(float(gap_open / normal_open), 4))
    assert ratios == {0.95, 1.05}  # both signs occur, magnitude exactly 5%


def test_volume_surge_window_ten_times_baseline():
    surge = make("volume_surge").fetch_bars(INST, "1m", DAY)
    normal = make().fetch_bars(INST, "1m", DAY)
    for i, (s_bar, n_bar) in enumerate(zip(surge, normal, strict=True)):
        if 60 <= i < 90:  # 10:00–10:30 KST starts
            assert s_bar.volume == 10 * n_bar.volume
        else:
            assert s_bar.volume == n_bar.volume
    window = sum(b.volume for b in surge[60:90])
    baseline = sum(b.volume for b in surge[90:120])
    assert window > 5 * baseline


def test_halt_flat_zero_volume_flagged_and_resumes():
    bars = make("halt").fetch_bars(INST, "1m", DAY)
    halted = bars[120:180]  # 11:00–12:00 KST
    assert len(bars) == 390 and len(halted) == 60
    frozen = bars[119].close
    for bar in halted:
        assert bar.open == bar.high == bar.low == bar.close == frozen
        assert bar.volume == 0 and bar.amount == 0
        assert bar.quality_flags == ("halt",)
    assert bars[180].open == frozen  # resumes from the frozen price
    assert all(b.quality_flags == () for b in bars[:120] + bars[180:])
    fives = make("halt").fetch_bars(INST, "5m", DAY)
    assert all(b.volume == 0 and b.quality_flags == ("halt",) for b in fives[24:36])
    daily = make("halt").fetch_bars(INST, "1d", DAY)[0]
    normal_daily = make().fetch_bars(INST, "1d", DAY)[0]
    normal_halt_volume = sum(b.volume for b in make().fetch_bars(INST, "1m", DAY)[120:180])
    assert daily.volume == normal_daily.volume - normal_halt_volume
    assert daily.quality_flags == ("halt",)


# -- listing / delisting --------------------------------------------------------


def test_listing_delisting_universe_window_and_history():
    provider = make("listing_delisting")
    universe = provider.list_instruments()
    assert len(universe) == 12
    assert len(make().list_instruments()) == 10  # normal universe unchanged
    listed = next(i for i in universe if i.instrument_id == "900001")
    delisted = next(i for i in universe if i.instrument_id == "900002")
    assert listed.listed_date == date(2026, 6, 1)
    assert delisted.delisted_date == date(2026, 6, 30)
    assert provider.fetch_bars(listed, "1m", date(2026, 5, 29)) == []  # before listing
    assert len(provider.fetch_bars(listed, "1m", date(2026, 6, 1))) == 390
    assert len(provider.fetch_bars(delisted, "1m", date(2026, 6, 30))) == 390
    assert provider.fetch_bars(delisted, "1m", date(2026, 7, 1)) == []  # after delisting
    listed_history = provider.instrument_history("900001")
    assert [(r.event_type, r.effective_date) for r in listed_history] == [
        ("listed", date(2026, 6, 1))
    ]
    delisted_history = provider.instrument_history("900002")
    assert [(r.event_type, r.effective_date) for r in delisted_history] == [
        ("delisted", date(2026, 6, 30))
    ]
    assert provider.instrument_history(INST.instrument_id) == []
    assert provider.instrument_history("000000") == []


# -- missing/duplicate and revision ----------------------------------------------


def test_missing_duplicate_counts_and_duplicates():
    bars = make("missing_duplicate").fetch_bars(INST, "1m", DAY)
    normal = make().fetch_bars(INST, "1m", DAY)
    assert len(bars) == 384  # 390 - 10 dropped + 4 duplicates appended
    assert len(bars) < 390
    starts = Counter(b.bar_start for b in bars)
    assert len(starts) == 380  # unique minutes
    assert sorted(c for c in starts.values() if c > 1) == [2, 2, 2, 2]
    missing = {b.bar_start for b in normal} - set(starts)
    assert len(missing) == 10  # every 37th minute dropped
    assert hashes(bars[-4:]) == hashes([bars[0], bars[97], bars[194], bars[291]])
    fives = make("missing_duplicate").fetch_bars(INST, "5m", DAY)
    assert len(fives) == 77  # 78 - 2 dropped + 1 duplicate
    daily = make("missing_duplicate").fetch_bars(INST, "1d", DAY)
    assert len(daily) == 2 and daily[0].content_hash() == daily[1].content_hash()


def test_revision_corrected_close_late_availability():
    revised = make("revision").fetch_bars(INST, "1m", DAY)
    normal = make().fetch_bars(INST, "1m", DAY)
    assert len(revised) == 390
    for rev, orig in zip(revised, normal, strict=True):
        assert rev.revision == 2 and rev.quality_flags == ("revised",)
        assert rev.close != orig.close
        assert abs(float(rev.close / orig.close) - 1.001) < 0.0001
        assert rev.high >= rev.close
        assert rev.available_ts == rev.bar_start + timedelta(minutes=1, days=1)
    daily = make("revision").fetch_bars(INST, "1d", DAY)[0]
    assert daily.revision == 2
    assert daily.available_ts == daily.bar_start + timedelta(minutes=390, days=1)


# -- failure scenarios --------------------------------------------------------------


@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ("timeout", ProviderTimeoutError),
        ("auth_failure", ProviderAuthError),
        ("rate_limit", ProviderRateLimitError),
        ("pagination_failure", ProviderPaginationError),
    ],
)
def test_failure_scenarios_raise_on_all_fetches_but_metadata_works(scenario, error):
    provider = make(scenario)
    fetches = [
        lambda: provider.fetch_bars(INST, "1m", DAY),
        lambda: provider.fetch_bars(INST, "1w", DAY),
        lambda: provider.fetch_bars_range(INST, "1d", DAY, DAY),
        lambda: provider.fetch_index_bars("0001", "1d", DAY),
        lambda: provider.fetch_investor_flow(INST, DAY, DAY),
        lambda: provider.fetch_financials(INST, 2026, "11011"),
        lambda: provider.fetch_disclosures(INST, DAY, DAY),
        lambda: provider.fetch_corporate_actions(INST, DAY, DAY),
        # Failure raises even on a mock holiday (checked before calendar).
        lambda: provider.fetch_bars(INST, "1m", HOLIDAY),
    ]
    for fetch in fetches:
        with pytest.raises(error):
            fetch()
    if scenario == "rate_limit":
        with pytest.raises(ProviderRateLimitError) as excinfo:
            provider.fetch_bars(INST, "1m", DAY)
        assert excinfo.value.retry_after == 1.0
    # Metadata surfaces still work; health reports degraded.
    assert len(provider.capabilities()) == len(Capability)
    assert provider.status()["data_kind"] == "mock"
    health = provider.health_check()
    assert health.state == "degraded" and scenario in health.detail
    assert len(provider.list_instruments()) == 10
    assert provider.market_session(DAY).is_trading_day
    assert provider.instrument_history("900001")


# -- calendar / weekly -----------------------------------------------------------------


def test_market_session_and_holiday_empty():
    provider = make()
    session = provider.market_session(DAY)
    assert session.is_trading_day and session.open_kst == "09:00"
    assert session.close_kst == "15:30" and "synthetic" in session.note
    for day in (HOLIDAY, date(2027, 1, 1), date(2026, 12, 31), date(2026, 9, 5)):
        assert not provider.market_session(day).is_trading_day
        for scenario in ("normal", "bull", "halt", "revision", "missing_duplicate"):
            for interval in ("1m", "5m", "1d", "1w"):
                assert make(scenario).fetch_bars(INST, interval, day) == []


def test_weekly_aggregation_matches_daily_bars():
    provider = make()
    week_days = [date(2026, 8, 31) + timedelta(days=i) for i in range(5)]  # Mon–Fri
    dailies = [provider.fetch_bars(INST, "1d", d)[0] for d in week_days]
    weekly = provider.fetch_bars(INST, "1w", date(2026, 9, 2))  # Wednesday
    assert len(weekly) == 1
    bar = weekly[0]
    assert bar.interval == "1w"
    assert bar.bar_start == datetime(2026, 8, 31, 0, 0, tzinfo=UTC)  # Mon 09:00 KST
    assert bar.open == dailies[0].open
    assert bar.close == dailies[-1].close
    assert bar.high == max(b.high for b in dailies)
    assert bar.low == min(b.low for b in dailies)
    assert bar.volume == sum(b.volume for b in dailies)
    assert bar.amount == sum(b.amount for b in dailies)
    # Same weekly bar from any trading day of the week; weekend is empty.
    assert hashes(provider.fetch_bars(INST, "1w", week_days[0])) == hashes(weekly)
    assert provider.fetch_bars(INST, "1w", date(2026, 9, 5)) == []
    # Range fetch yields one weekly bar per week, not one per day.
    ranged = provider.fetch_bars_range(INST, "1w", date(2026, 8, 31), date(2026, 9, 11))
    assert len(ranged) == 2
    assert ranged[0].bar_start < ranged[1].bar_start


def test_weekly_skips_mock_holiday_in_week():
    provider = make()
    # Week of Mon 2026-12-21 .. Fri 2026-12-25 (mock holiday).
    dailies = [provider.fetch_bars(INST, "1d", date(2026, 12, d))[0] for d in (21, 22, 23, 24)]
    assert provider.fetch_bars(INST, "1d", HOLIDAY) == []
    weekly = provider.fetch_bars(INST, "1w", date(2026, 12, 23))[0]
    assert weekly.volume == sum(b.volume for b in dailies)
    assert weekly.close == dailies[-1].close


def test_unknown_interval_raises_value_error():
    with pytest.raises(ValueError, match="does not serve interval"):
        make().fetch_bars(INST, "15m", DAY)


# -- capabilities / status / health -------------------------------------------------------


def test_capabilities_matrix_complete_and_synthetic():
    provider = make()
    caps = {c.capability: c for c in provider.capabilities()}
    assert set(caps) == set(Capability)
    assert all(c.supported for c in caps.values())
    assert caps[Capability.HISTORICAL_BARS].intervals == ("1d", "1w")
    assert caps[Capability.INTRADAY_BARS].intervals == ("1m", "5m")
    assert caps[Capability.INDEX_BARS].intervals == ("1d",)
    assert all("synthetic" in c.notes for c in caps.values())
    policy = provider.rate_limit_policy()
    assert policy.requests_per_second == 1000.0 and "synthetic" in policy.notes
    status = provider.status()
    assert status["provider"] == "mock" and status["data_kind"] == "mock"
    assert status["configured"] is True and status["live_verified"] is False
    assert len(status["capabilities"]) == len(Capability)
    health = provider.health_check()
    assert health.state == "ok" and health.data_kind == "mock"


# -- ancillary surfaces ---------------------------------------------------------------------


def test_index_bars_levels_determinism_and_unsupported():
    provider = make()
    kospi = provider.fetch_index_bars("0001", "1d", DAY)
    kosdaq = provider.fetch_index_bars("1001", "1d", DAY)
    assert len(kospi) == len(kosdaq) == 1
    assert 2000 < float(kospi[0].close) < 3200  # synthetic level ~2600
    assert 650 < float(kosdaq[0].close) < 1050  # synthetic level ~850
    for bar, code in ((kospi[0], "0001"), (kosdaq[0], "1001")):
        assert bar.market == "INDEX" and bar.instrument_id == code
        assert bar.data_kind == "mock" and bar.volume > 0 and bar.amount > 0
        assert bar.high >= max(bar.open, bar.close) >= min(bar.open, bar.close) >= bar.low
    assert hashes(make().fetch_index_bars("0001", "1d", DAY)) == hashes(kospi)
    assert hashes(make(seed=43).fetch_index_bars("0001", "1d", DAY)) != hashes(kospi)
    assert provider.fetch_index_bars("0001", "1d", HOLIDAY) == []
    with pytest.raises(UnsupportedCapability):
        provider.fetch_index_bars("0001", "1m", DAY)
    with pytest.raises(ValueError, match="index_code"):
        provider.fetch_index_bars("9999", "1d", DAY)


def test_investor_flow_zero_sum_and_availability():
    provider = make()
    records = provider.fetch_investor_flow(INST, date(2026, 9, 1), date(2026, 9, 7))
    assert len(records) == 15  # 5 trading days x 3 investor classes
    by_day: dict[date, list] = {}
    for record in records:
        by_day.setdefault(record.day, []).append(record)
        assert record.data_kind == "mock"
        # Available 16:00 KST == 07:00 UTC on the day.
        assert record.available_ts == datetime(
            record.day.year, record.day.month, record.day.day, 7, 0, tzinfo=UTC
        )
    for day_records in by_day.values():
        assert {r.investor_class for r in day_records} == {
            "individual",
            "foreign",
            "institution",
        }
        assert sum(r.net_buy_amount for r in day_records) == Decimal(0)  # zero-sum
    again = make().fetch_investor_flow(INST, date(2026, 9, 1), date(2026, 9, 7))
    assert [r.net_buy_amount for r in records] == [r.net_buy_amount for r in again]
    other = make(seed=43).fetch_investor_flow(INST, date(2026, 9, 1), date(2026, 9, 7))
    assert [r.net_buy_amount for r in records] != [r.net_buy_amount for r in other]
    # Mock holiday + weekend skipped: Thu 24th and Mon 28th only.
    holiday_week = provider.fetch_investor_flow(INST, date(2026, 12, 24), date(2026, 12, 28))
    assert {r.day for r in holiday_week} == {date(2026, 12, 24), date(2026, 12, 28)}
    with pytest.raises(ValueError, match="after end"):
        provider.fetch_investor_flow(INST, date(2026, 9, 7), date(2026, 9, 1))


def test_financials_pit_availability_identity_and_determinism():
    provider = make()
    annual = provider.fetch_financials(INST, 2025, "11011")
    assert {r.account_name for r in annual} == {
        "Revenue",
        "Operating income",
        "Net income",
        "Total assets",
        "Total equity",
        "Total liabilities",
    }
    by_name = {r.account_name: r for r in annual}
    assert by_name["Revenue"].amount > 0
    assert by_name["Total assets"].amount == (
        by_name["Total equity"].amount + by_name["Total liabilities"].amount
    )
    for record in annual:
        assert record.period_end == date(2025, 12, 31)
        # Annual filing lag 90 days, available 18:00 KST == 09:00 UTC.
        assert record.available_ts == datetime(2026, 3, 31, 9, 0, tzinfo=UTC)
        assert record.available_ts.date() > record.period_end  # point-in-time
        assert record.fs_div == "CFS" and record.currency == "KRW"
        assert len(record.corp_code) == 8 and record.corp_code.isdigit()
        assert record.data_kind == "mock"
    q1 = provider.fetch_financials(INST, 2026, "11013")
    assert q1[0].period_end == date(2026, 3, 31)
    assert q1[0].available_ts == datetime(2026, 5, 15, 9, 0, tzinfo=UTC)  # +45 days
    again = make().fetch_financials(INST, 2025, "11011")
    assert [r.amount for r in annual] == [r.amount for r in again]
    other = make(seed=43).fetch_financials(INST, 2025, "11011")
    assert [r.amount for r in annual] != [r.amount for r in other]
    assert other[0].corp_code == annual[0].corp_code  # identity, seed-independent
    with pytest.raises(ValueError, match="report_code"):
        provider.fetch_financials(INST, 2025, "99999")


def test_disclosures_determinism_bounds_and_subrange_consistency():
    provider = make()
    full = provider.fetch_disclosures(INST, date(2026, 1, 1), date(2026, 12, 31))
    assert full
    assert [r.receipt_no for r in full] == [
        r.receipt_no for r in make().fetch_disclosures(INST, date(2026, 1, 1), date(2026, 12, 31))
    ]
    assert len({r.receipt_no for r in full}) == len(full)
    per_month = Counter((r.receipt_date.year, r.receipt_date.month) for r in full)
    assert all(count <= 3 for count in per_month.values())
    for record in full:
        assert record.data_kind == "mock" and "(mock)" in record.filer
        assert record.available_ts == datetime(
            record.receipt_date.year,
            record.receipt_date.month,
            record.receipt_date.day,
            9,
            0,
            tzinfo=UTC,
        )  # 18:00 KST
    subrange = provider.fetch_disclosures(INST, date(2026, 3, 1), date(2026, 5, 31))
    assert {r.receipt_no for r in subrange} <= {r.receipt_no for r in full}
    assert all(date(2026, 3, 1) <= r.receipt_date <= date(2026, 5, 31) for r in subrange)
    with pytest.raises(ValueError, match="after end"):
        provider.fetch_disclosures(INST, date(2026, 5, 31), date(2026, 3, 1))


def test_corporate_actions_annual_dividend_and_determinism():
    provider = make()
    for inst in MOCK_INSTRUMENTS:
        actions = provider.fetch_corporate_actions(inst, date(2026, 1, 1), date(2026, 12, 31))
        dividends = [a for a in actions if a.action_type == "dividend"]
        assert len(dividends) >= 1  # full-year range always yields a dividend
        assert all(a.effective_date.month == 4 and a.cash_amount > 0 for a in dividends)
        assert all(a.data_kind == "mock" and "synthetic" in a.detail for a in actions)
        assert all(a.available_ts.date() < a.effective_date for a in actions)
    first = provider.fetch_corporate_actions(INST, date(2026, 1, 1), date(2026, 12, 31))
    again = make().fetch_corporate_actions(INST, date(2026, 1, 1), date(2026, 12, 31))
    assert [(a.action_type, a.effective_date, a.cash_amount) for a in first] == [
        (a.action_type, a.effective_date, a.cash_amount) for a in again
    ]
    # Occasional splits exist over a wide deterministic scan, ratio 2.0.
    splits = [
        action
        for inst in MOCK_INSTRUMENTS
        for year in range(2015, 2036)
        for action in provider.fetch_corporate_actions(inst, date(year, 1, 1), date(year, 12, 31))
        if action.action_type == "split"
    ]
    assert splits and all(a.ratio == 2.0 for a in splits)
    with pytest.raises(ValueError, match="after end"):
        provider.fetch_corporate_actions(INST, date(2026, 12, 31), date(2026, 1, 1))
