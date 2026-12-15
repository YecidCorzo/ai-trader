"""Read-only contract of every NEXUS data source.

A source may only *read* public market data.

``ReadOnlyView`` is a **design-time allow-list, not a security sandbox**. It
makes the intended use explicit and turns an accidental call to anything
outside the list (for example a method named like an order, account or trade
operation) into a ``PermissionError``. It does not stop deliberate misuse:
Python code can always reach the wrapped object (e.g. through ``_target`` or
introspection). Python cannot enforce that boundary, so NEXUS relies on these
rules instead:

1. Service objects stay encapsulated inside the adapter: they are created for
   one call, used through the view and never stored, returned or exposed.
2. Adapters return data only (frozen ``Candle`` records, dicts, numbers).
   ``to_serializable`` turns a result into plain JSON-compatible data.
3. Future research agents will receive serialized data and explicitly
   authorised tools, never service objects or adapters' internals.
4. The hard guarantees (no order capability, no PAPER access, separate
   storage) come from what NEXUS imports and contains, checked by the
   isolation tests, not from this proxy.
"""
from __future__ import annotations

from dataclasses import dataclass, is_dataclass
from typing import Protocol

FORBIDDEN_NAME_PARTS = ("order", "account", "position", "withdraw", "transfer", "trade",
                        "execute", "cancel", "balance", "leverage", "margin")


class ReadOnlyView:
    """Allow-list of read-only methods of a service (design aid, not a sandbox)."""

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


_PLAIN = (str, int, float, bool, type(None))


def to_serializable(value):
    """Convert an adapter result into plain JSON-compatible data.

    Only data types are accepted. Anything else (a service, a view, a
    function...) raises ``TypeError``: such objects must never leave an adapter.
    """
    if isinstance(value, _PLAIN):
        return value
    if is_dataclass(value) and not isinstance(value, type) and hasattr(value, "to_dict"):
        return to_serializable(value.to_dict())
    if isinstance(value, dict):
        return {str(key): to_serializable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_serializable(item) for item in value]
    raise TypeError(f"Un adaptador solo puede entregar datos, no {type(value).__name__}")
