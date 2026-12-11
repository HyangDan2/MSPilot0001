"""KIS (Korea Investment & Securities) adapter — B0.1: interface + config only.

No real calls are made in B0.1: the adapter refuses to fetch without
credentials, and credentials are empty by default. Real use requires a
B0.2 PO decision after terms, rate limits, and cost are confirmed.
Reference facts (from the reference-project analysis): 1-minute bars up
to 1 year of history, 120 rows per call.
"""

from __future__ import annotations

from datetime import date

from ..models import MOCK_UNIVERSE, Bar, Instrument
from .base import ProviderAdapter, ProviderNotConfigured


class KisAdapter(ProviderAdapter):
    name = "kis"
    version = "0.1.0"

    def is_configured(self) -> bool:
        s = self.settings
        return bool(s.kis_app_key and s.kis_app_secret and s.kis_account)

    def list_instruments(self) -> list[Instrument]:
        # Instrument master is provider-independent; the mock universe is
        # reused so no external call is needed to list instruments.
        return list(MOCK_UNIVERSE)

    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        if not self.is_configured():
            raise ProviderNotConfigured(
                "KIS adapter is interface + config only in B0.1: "
                "KIS_APP_KEY / KIS_APP_SECRET / KIS_ACCOUNT are not set. "
                "Real-provider use requires a B0.2 PO decision."
            )
        raise NotImplementedError("KIS live fetching is out of B0.1 scope")
