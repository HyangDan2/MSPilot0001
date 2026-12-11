"""Provider adapters — one common interface; engines never call a provider directly."""

from .base import ProviderAdapter, ProviderNotConfigured
from .dart import DartAdapter
from .kis import KisAdapter
from .kiwoom import KiwoomAdapter
from .krx import KrxAdapter
from .mock import MockProvider

__all__ = [
    "DartAdapter",
    "KisAdapter",
    "KiwoomAdapter",
    "KrxAdapter",
    "MockProvider",
    "ProviderAdapter",
    "ProviderNotConfigured",
]


def build_provider(name: str, settings) -> ProviderAdapter:
    """Factory: ``mock`` is the only real provider in B0.1."""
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
    return cls(settings)
