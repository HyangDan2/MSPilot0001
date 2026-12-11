"""Shared pytest fixtures: isolated data dir per test, seeded Mock data."""

from __future__ import annotations

from datetime import date

import pytest

from app.config import Settings
from app.providers import MockProvider
from app.services import AppServices


@pytest.fixture()
def tmp_services(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("MSP_DATA_DIR", str(data_dir))
    services = AppServices(Settings(data_dir=data_dir))
    yield services
    services.store.close()


@pytest.fixture()
def mock_provider(tmp_services):
    return MockProvider(tmp_services.settings)


@pytest.fixture(scope="module")
def seeded_services(tmp_path_factory):
    """Services with 70 trading days of Mock 1m/5m/1d data ingested (module-scoped)."""
    import pathlib
    from datetime import timedelta

    data_dir = tmp_path_factory.mktemp("data")
    services = AppServices(Settings(data_dir=pathlib.Path(data_dir)))
    base = date(2026, 9, 1)
    # 70 weekdays starting 2026-09-01 (a Tuesday).
    days = []
    d = base
    while len(days) < 70:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    for day in days:
        services.collect_day(day, "mock")
    services._seeded_days = days
    yield services
    services.store.close()
