"""Read-only contract of every NEXUS data source.

A source may only *read* public market data. The adapter never receives the
underlying AI Trader service object directly: it gets a ``ReadOnlyView`` that
exposes an explicit allow-list of read methods. Any other attribute (for
example something named like an order, account or trade method) raises
``PermissionError``, so a future change in an AI Trader service can never
give NEXUS a write path by accident.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

FORBIDDEN_NAME_PARTS = ("order", "account", "position", "withdraw", "transfer", "trade",
                        "execute", "cancel", "balance", "leverage", "margin")


class ReadOnlyView:
    """Proxy exposing only allow-listed, read-only methods of a service."""

    __slots__ = ("_target", "_allowed")

    def __init__(self, target, allowed: frozenset):
        for name in allowed:
            lowered = name.lower()
            if any(part in lowered for part in FORBIDDEN_NAME_PARTS):
                raise PermissionError(f"Método no permitido en un adaptador de solo lectura: {name}")
            if not name.startswith("get_"):
                raise PermissionError(f"Solo se permiten métodos de lectura get_*: {name}")
        object.__setattr__(self, "_target", target)
        object.__setattr__(self, "_allowed", frozenset(allowed))

    def __getattr__(self, name):
        if name not in self._allowed:
            raise PermissionError(f"NEXUS solo puede leer datos: '{name}' no está permitido")
        return getattr(self._target, name)

    def __setattr__(self, name, value):
        raise PermissionError("ReadOnlyView es inmutable")


@dataclass(frozen=True)
class SourceDescription:
    source_id: str
    venue: str
    instrument_type: str
    endpoint: str
    read_only: bool = True
    notes: str = ""


class ReadOnlyCandleSource(Protocol):
    description: SourceDescription

    def fetch_closed_candles(self, symbol: str, interval: str, limit: int) -> dict:
        """Return {'candles': [Candle], 'quality': report, 'retrieved_at': iso, ...}."""
