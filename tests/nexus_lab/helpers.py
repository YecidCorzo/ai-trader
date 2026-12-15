"""Shared fixtures for the NEXUS tests (no network, temporary files only)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"


def design_dict(**overrides) -> dict:
    data = {
        "research_question": "¿La volatilidad comprimida precede a expansiones?",
        "hypothesis": "H1: tras compresión, la volatilidad de 5 días aumenta más que la referencia.",
        "rationale": "Reversión a la media de la volatilidad.",
        "variables": ["rv20", "rv5_next"],
        "equations": ["rv5_next = a + b·rv20"],
        "parameters": {"window": 20},
        "config": {"symbols": ["BTCUSDT"]},
        "data_sources": ["binance spot 1d"],
        "dataset_versions": [],
        "period_start": "2018-01-01",
        "period_end": "2024-12-31",
        "holdout_start": "2025-01-01",
        "holdout_end": "2025-12-31",
        "expected_outcome": "b > 0 fuera de muestra",
        "seeds": [7],
    }
    data.update(overrides)
    return data


def run_app_probe(env_overrides: dict, code: str, cwd: Path = ROOT) -> dict:
    """Import backend.main in a fresh interpreter with the given environment.

    ``code`` runs after ``from backend.main import app`` and must assign a
    JSON-serialisable ``result``. A fresh process guarantees that the
    module-level mounting of NEXUS sees exactly this environment.
    """
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("NEXUS_") and key != "AI_TRADER_DB_PATH"}
    env["PYTHONPATH"] = str(BACKEND)
    env.update(env_overrides)
    script = (
        "import json, logging\n"
        "logging.disable(logging.CRITICAL)\n"
        "from fastapi.testclient import TestClient\n"
        "try:\n"
        "    from backend.main import app, nexus_mount_result\n"
        "except ImportError:\n"
        "    from main import app, nexus_mount_result\n"
        "client = TestClient(app)\n"
        f"{code}\n"
        "print('NEXUS_PROBE=' + json.dumps(result))\n"
    )
    completed = subprocess.run([sys.executable, "-c", script], cwd=cwd, env=env,
                               capture_output=True, text=True, timeout=120)
    if completed.returncode != 0:
        raise AssertionError(f"La app no arrancó:\n{completed.stderr[-4000:]}")
    line = [ln for ln in completed.stdout.splitlines() if ln.startswith("NEXUS_PROBE=")][-1]
    return json.loads(line[len("NEXUS_PROBE="):])


def temp_dir() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="nexus-test-")
