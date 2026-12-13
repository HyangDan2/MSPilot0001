"""Provider adapters — one common contract; engines never call a provider directly."""

from .base import ProviderAdapter
from .contract import (
    Capability,
    ProviderAuthError,
    ProviderError,
    ProviderNotConfigured,
    ProviderPaginationError,
    ProviderRateLimitError,
    UnsupportedCapability,
)
from .dart import DartAdapter
from .kis import KisAdapter
from .kiwoom import KiwoomAdapter
from .krx import KrxAdapter
from .mock import MockProvider
from .transport import MockTransport

__all__ = [
    "Capability",
    "DartAdapter",
    "KisAdapter",
    "KiwoomAdapter",
    "KrxAdapter",
    "MockProvider",
    "MockTransport",
    "ProviderAdapter",
    "ProviderAuthError",
    "ProviderError",
    "ProviderNotConfigured",
    "ProviderPaginationError",
    "ProviderRateLimitError",
    "UnsupportedCapability",
]

PROVIDER_NAMES = ("mock", "kis", "kiwoom", "krx", "dart")


def build_provider(name: str, settings, transport=None) -> ProviderAdapter:
    """Factory. Live adapters refuse calls without credentials; the
    transport is injectable so contract tests run on MockTransport."""
    mapping = {
        "mock": MockProvider,
        "kis": KisAdapter,
        "kiwoom": KiwoomAdapter,
        "krx": KrxAdapter,
        "dart": DartAdapter,
    }
    cls = mapping.get(name)
    if cls is None:
        raise ValueError(f"unknown provider: {name}")
    return cls(settings, transport=transport)
