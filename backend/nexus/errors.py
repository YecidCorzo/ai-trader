"""NEXUS exception hierarchy.

Only these *expected* failures (bad configuration, unavailable storage) are
caught when NEXUS is mounted. Programming errors (TypeError, AttributeError,
KeyError...) are deliberately not wrapped, so they surface in tests and CI
instead of being hidden by a broad ``except Exception``.
"""
from __future__ import annotations


class NexusError(Exception):
    """Base class of every NEXUS error."""


class NexusConfigError(NexusError, ValueError):
    """Invalid NEXUS configuration (environment variables, paths)."""


class NexusInitError(NexusError):
    """NEXUS could not initialise (configuration or storage unavailable)."""


class NexusStorageError(NexusError):
    """The NEXUS research database is missing, unreadable or inconsistent."""


class InvalidTransitionError(NexusError, ValueError):
    """A state transition is not allowed by the research protocol."""


class ImmutableRecordError(NexusError, ValueError):
    """An attempt to change pre-registered or historical research records."""


class RecordNotFoundError(NexusError, LookupError):
    """The requested experiment or dataset does not exist."""


class DataQualityError(NexusError, ValueError):
    """Market data failed a quality check and must not be used silently."""
