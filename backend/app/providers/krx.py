"""KRX (Korea Exchange) adapter — B0.1: interface + config only.

No real calls are made in B0.1. The KRX data service requires a separate
access agreement; nothing is fetched until a B0.2 PO decision confirms
terms and access.
"""

from __future__ import annotations

from datetime import date

from ..models import MOCK_UNIVERSE, Bar, Instrument
from .base import ProviderAdapter, ProviderNotConfigured


class KrxAdapter(ProviderAdapter):
    name = "krx"
    version = "0.1.0"

    def is_configured(self) -> bool:
        return False  # No KRX access agreement exists in B0.1.

    def list_instruments(self) -> list[Instrument]:
        return list(MOCK_UNIVERSE)

    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        raise ProviderNotConfigured(
            "KRX adapter is interface + config only in B0.1: "
            "no KRX access agreement exists. Real-provider use requires a B0.2 PO decision."
        )
