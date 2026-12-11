"""Kiwoom adapter — B0.1: interface + config only.

No real calls are made in B0.1: the adapter refuses to fetch without
credentials. Reference facts: Kiwoom REST ``ka11080`` serves 1/5-minute
bars. Real use requires a B0.2 PO decision after terms, rate limits,
and cost are confirmed.
"""

from __future__ import annotations

from datetime import date

from ..models import MOCK_UNIVERSE, Bar, Instrument
from .base import ProviderAdapter, ProviderNotConfigured


class KiwoomAdapter(ProviderAdapter):
    name = "kiwoom"
    version = "0.1.0"

    def is_configured(self) -> bool:
        s = self.settings
        return bool(s.kiwoom_app_key and s.kiwoom_app_secret)

    def list_instruments(self) -> list[Instrument]:
        return list(MOCK_UNIVERSE)

    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        if not self.is_configured():
            raise ProviderNotConfigured(
                "Kiwoom adapter is interface + config only in B0.1: "
                "KIWOOM_APP_KEY / KIWOOM_APP_SECRET are not set. "
                "Real-provider use requires a B0.2 PO decision."
            )
        raise NotImplementedError("Kiwoom live fetching is out of B0.1 scope")
