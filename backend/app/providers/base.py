"""Common provider interface (ARCHITECTURE.md §2, DATA_CONTRACT.md §1).

Every adapter — real or stub — implements this interface and returns
bars in the common quote record. Engines never read provider-native
formats. Adapters for external realtime APIs are interface + connection
config only in B0.1 and must never be called without credentials.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from ..models import Bar, Instrument


class ProviderNotConfigured(Exception):
    """Raised when an adapter is asked to fetch without credentials/config."""


class ProviderAdapter(ABC):
    name: str = "base"
    version: str = "0.1.0"

    def __init__(self, settings) -> None:
        self.settings = settings

    @abstractmethod
    def list_instruments(self) -> list[Instrument]:
        """Instruments this provider can serve."""

    @abstractmethod
    def fetch_bars(self, instrument: Instrument, interval: str, day: date) -> list[Bar]:
        """Fetch one trading day of bars for one instrument.

        Returned bars must already carry event/received/available
        timestamps in UTC and conform to the common quote record.
        """

    def status(self) -> dict:
        return {"provider": self.name, "version": self.version, "configured": self.is_configured()}

    def is_configured(self) -> bool:
        return True
