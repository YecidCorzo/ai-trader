"""NEXUS — Laboratorio de Trading (research-only module of AI Trader).

NEXUS is an independent, read-only research laboratory. It never places,
changes or cancels orders, never touches the PAPER ledger and never writes to
the AI Trader database. It is disabled unless ``NEXUS_ENABLED=true``.

Importing this package has no side effects: no network, no files, no database.
"""
from __future__ import annotations

NEXUS_VERSION = "0.1.0"
RESEARCH_MODE = "RESEARCH_ONLY"

__all__ = ["NEXUS_VERSION", "RESEARCH_MODE"]
