"""OpenDART adapter — B0.1: interface + config only.

DART serves filings (disclosure documents), not quotes: it has no
intraday bars, only date-level filing data. No real calls are made in
B0.1; the adapter refuses to fetch without an API key. Real use requires
a B0.2 PO decision.
"""

from __future__ import annotations

from datetime import date

from ..models import MOCK_UNIVERSE, Bar, Instrument
from .base import ProviderAdapter, ProviderNotConfigured


class DartAdapter(ProviderAdapter):
    name = "dart"
    version = "0.1.0"

    def is_configured(self) -> bool:
        return bool(self.settings.dart_api_key)

    def list_instruments(self) -> list[Instrument]:
        return list(MOCK_UNIVERSE)

    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        if not self.is_configured():
            raise ProviderNotConfigured(
                "DART adapter is interface + config only in B0.1: "
                "DART_API_KEY is not set. Real-provider use requires a B0.2 PO decision."
            )
        raise NotImplementedError(
            "DART serves filings, not quote bars; bar fetching is out of B0.1 scope"
        )
