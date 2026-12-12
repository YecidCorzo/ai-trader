"""NEXUS Fase 2 etapa 2 — SONDA técnica de Coinbase y Bitunix (solo lectura).

No forma parte de NEXUS ni modifica nada: llama únicamente al método público
get_candles(...) de los servicios EXISTENTES de AI Trader y mide, para cada una
de las 8 combinaciones (Coinbase SOL-USDC; Bitunix BTCUSDT, ETHUSDT, SOLUSDT;
intervalos 1d y 6h), si los datos son aptos para investigación en NEXUS.

Cada combinación se lee dos veces:
* "nexus_path": closed_only=True, como lo haría el adaptador de NEXUS;
* "measurement": closed_only=False, para poder medir la alineación aunque el
  servicio rechace la lectura cerrada. Las velas aún abiertas se descartan.

Cada lectura informa dos estados separados:
* technical: el servicio respondió, la llamada terminó y la respuesta pudo
  analizarse (sin excepciones);
* research: elegibilidad para investigación. Exige metadata completa y coherente
  según el contrato real de cada servicio (METADATA_CONTRACT), alineación UTC
  exacta en milisegundos, cero duplicados, cero velas sintéticas, cero ventanas
  ausentes y cero tramos de huecos en toda la serie devuelta, y cobertura real
  completa de la ventana evaluada (2025 completo en 1d; en 6h, los 30 días UTC
  que terminan 2 días antes de la ejecución).

Resultado global (código de salida): 0 solo si las 8 combinaciones son
elegibles para investigación en sus dos lecturas; en cualquier otro caso, 1.
Conectividad correcta NO implica resultado verde. El JSON (--output) y una
anotación "::notice" por combinación se escriben siempre, también si falla.
Un fallo nunca se convierte en resultado positivo, y cada combinación es
independiente: un error de llamada o de análisis no detiene las demás.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from services.bitunix_market_service import BitunixMarketService  # noqa: E402
from services.coinbase_market_service import CoinbaseMarketService  # noqa: E402

INTERVAL_MS = {"1d": 86_400_000, "6h": 21_600_000}
LIMIT = 1000
TARGETS = (
    ("coinbase", "SOL-USDC", "1d"), ("coinbase", "SOL-USDC", "6h"),
    ("bitunix", "BTCUSDT", "1d"), ("bitunix", "BTCUSDT", "6h"),
    ("bitunix", "ETHUSDT", "1d"), ("bitunix", "ETHUSDT", "6h"),
    ("bitunix", "SOLUSDT", "1d"), ("bitunix", "SOLUSDT", "6h"),
)
EXAMPLES = 10

# Metadata each existing service returns with include_metadata=True (read from
# its get_candles). A field the contract includes is mandatory; nothing is
# demanded from a service that does not provide it.
# * Coinbase fills missing candles and reports them (synthetic_count and
#   synthetic_timestamps); provider_page_short is always present (False).
# * Bitunix never fills candles (it raises on any gap), so it has no synthetic
#   fields: its synthetic count is 0 by contract, and synthetic fields appearing
#   in a Bitunix response contradict the contract and fail the read.
BASE_FIELDS = ("complete", "history_exhausted", "provider_page_short", "requested", "returned",
               "interval", "closed_only")
SYNTHETIC_FIELDS = ("synthetic_count", "synthetic_timestamps")
METADATA_CONTRACT = {
    "coinbase": {"required": BASE_FIELDS + SYNTHETIC_FIELDS, "synthetic_fields": True},
    "bitunix": {"required": BASE_FIELDS, "synthetic_fields": False},
}


def utc(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def day_ms(year: int, month: int, day: int) -> int:
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp() * 1000)


def is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def service_for(venue: str, symbol: str):
    return CoinbaseMarketService(symbol) if venue == "coinbase" else BitunixMarketService(symbol)


def call(venue: str, symbol: str, interval: str, closed_only: bool) -> dict:
    started, t0 = now_iso(), time.monotonic()
    out = {"closed_only": closed_only, "started_at": started}
    try:
        out["meta"] = service_for(venue, symbol).get_candles(
            interval=interval, limit=LIMIT, closed_only=closed_only, include_metadata=True)
        out["ok"] = True
    except Exception as error:  # every provider failure is recorded verbatim, never hidden
        out["ok"] = False
        out["error_type"] = type(error).__name__
        out["error"] = str(error)
        out["status_code"] = getattr(error, "status_code", None)
        out["traceback_tail"] = traceback.format_exc()[-1500:]
    out["finished_at"] = now_iso()
    out["seconds"] = round(time.monotonic() - t0, 3)
    return out


def metadata_check(venue: str, meta: dict, row_timestamps: list[int], interval: str, closed_only: bool) -> dict:
    """Explicit, contract-based evaluation of the service metadata.

    Every applicable check must be True. A partial, missing, invalid or
    contradictory field is a failure, never silently accepted.
    """
    contract = METADATA_CONTRACT[venue]
    missing_fields = [f for f in contract["required"] if f not in meta]
    checks = {
        "contract_fields_present": not missing_fields,
        "complete_is_true": meta.get("complete") is True,
        "requested_equals_limit": is_int(meta.get("requested")) and meta.get("requested") == LIMIT,
        "returned_equals_requested": is_int(meta.get("returned")) and meta.get("returned") == meta.get("requested"),
        "returned_equals_rows_received": is_int(meta.get("returned")) and meta.get("returned") == len(row_timestamps),
        "history_not_exhausted": meta.get("history_exhausted") is False,
        # Present in both contracts: must be exactly False. True, a non-boolean or absence fail.
        "provider_page_short_is_false": meta.get("provider_page_short") is False,
        "interval_matches_request": meta.get("interval") == interval,
        "closed_only_matches_request": meta.get("closed_only") is closed_only,
    }
    synthetic: dict = {"contract": "provided" if contract["synthetic_fields"] else "not provided (0 by contract)"}
    if contract["synthetic_fields"]:
        count, stamps = meta.get("synthetic_count"), meta.get("synthetic_timestamps")
        stamps_valid = isinstance(stamps, list) and all(is_int(t) for t in stamps) and len(set(stamps)) == len(stamps)
        rows = set(row_timestamps)
        not_in_rows = [t for t in stamps if t not in rows] if stamps_valid else []
        checks.update({
            "synthetic_count_valid": is_int(count) and count >= 0,
            "synthetic_timestamps_valid": stamps_valid,
            "synthetic_count_matches_timestamps": stamps_valid and is_int(count) and count == len(stamps),
            "synthetic_timestamps_in_rows": stamps_valid and not not_in_rows,
        })
        synthetic.update({"synthetic_count": count,
                          "timestamps_listed": len(stamps) if isinstance(stamps, list) else None,
                          "timestamps_not_in_rows": [utc(t) for t in not_in_rows[:EXAMPLES]]})
    else:
        unexpected = [f for f in SYNTHETIC_FIELDS if f in meta]
        checks["no_synthetic_fields_outside_contract"] = not unexpected
        synthetic["unexpected_fields"] = unexpected
    failed = [name for name, passed in checks.items() if not passed]
    return {
        "values": {k: meta.get(k) for k in BASE_FIELDS + SYNTHETIC_FIELDS if k != "synthetic_timestamps"},
        "missing_contract_fields": missing_fields, "synthetic": synthetic,
        "checks": checks, "failed": failed, "ok": not failed,
    }


def declared_synthetic(meta: dict) -> set[int]:
    """Timestamps the metadata declares synthetic. They can never count as real candles."""
    stamps = meta.get("synthetic_timestamps")
    if not isinstance(stamps, list):
        return set()
    return {t for t in stamps if is_int(t)}


def segments(missing: list[int], step: int) -> list[list[int]]:
    """Group consecutive missing windows into gap segments [first, last]."""
    out: list[list[int]] = []
    for t in missing:
        if out and t - out[-1][1] == step:
            out[-1][1] = t
        else:
            out.append([t, t])
    return out


def window_stats(real: list[int], synthetic: set[int], start_ms: int, end_ms: int, step: int) -> dict:
    expected = list(range(start_ms, end_ms, step))
    real_set = set(real)
    real_in = [t for t in expected if t in real_set]
    synthetic_in = [t for t in expected if t in synthetic]
    missing = [t for t in expected if t not in real_set]          # every window without a real candle
    missing_unfilled = [t for t in missing if t not in synthetic]  # ...not even a synthetic one
    gap_segments = segments(missing, step)
    return {
        "from": utc(start_ms), "to_exclusive": utc(end_ms), "expected_windows": len(expected),
        "real_candles": len(real_in),
        "synthetic_candles_excluded": len(synthetic_in),
        "missing_windows": len(missing),
        "missing_windows_without_synthetic": len(missing_unfilled),
        "gap_segments": len(gap_segments),
        "gap_segment_examples": [[utc(a), utc(b)] for a, b in gap_segments[:EXAMPLES]],
        "synthetic_examples": [utc(t) for t in synthetic_in[:EXAMPLES]],
        "real_coverage": round(len(real_in) / len(expected), 6) if expected else 0.0,
        "full_real_coverage": bool(expected) and len(real_in) == len(expected),
    }


def analyse(venue: str, interval: str, read: dict, now_ms: int, run_day: datetime) -> dict:
    step = INTERVAL_MS[interval]
    meta = read["meta"]
    rows = meta["candles"]
    times = [int(r[0]) for r in rows]
    md = metadata_check(venue, meta, times, interval, read["closed_only"])
    synthetic_all = declared_synthetic(meta)
    closed = sorted(t for t in set(times) if t + step <= now_ms)
    synthetic = {t for t in synthetic_all if t + step <= now_ms}
    real = [t for t in closed if t not in synthetic_all]  # declared synthetic is never real
    offsets_ms = Counter(t % step for t in real)  # exact offset in ms from the UTC-anchored window
    misaligned = [t for t in real if t % step != 0]
    aligned = bool(real) and not misaligned
    series_missing: list[int] = []
    if aligned:
        real_set = set(real)
        series_missing = [t for t in range(real[0], real[-1] + step, step) if t not in real_set]
    series_segments = segments(series_missing, step)
    if interval == "1d":
        window_key, start_ms, end_ms = "window_2025", day_ms(2025, 1, 1), day_ms(2026, 1, 1)
    else:
        settled_end = datetime(run_day.year, run_day.month, run_day.day, tzinfo=timezone.utc) - timedelta(days=2)
        end_ms = int(settled_end.timestamp() * 1000)
        window_key, start_ms = "window_recent_settled_6h", end_ms - 30 * 86_400_000
    window = window_stats(real, synthetic, start_ms, end_ms, step)
    duplicates = len(times) - len(set(times))
    return {
        "metadata": md,
        "rows_received": len(rows), "duplicates": duplicates,
        "closed_rows": len(closed), "real_closed_candles": len(real),
        "synthetic_declared": len(synthetic_all), "synthetic_closed_candles": len(synthetic),
        "first_real": utc(real[0]) if real else None, "last_real": utc(real[-1]) if real else None,
        "alignment": {
            "utc_aligned": aligned,
            "offset_ms_histogram": {str(k): v for k, v in sorted(offsets_ms.items())},
            "misaligned_candles": len(misaligned),
            "misaligned_examples": [utc(t) for t in misaligned[:EXAMPLES]],
            "rule": f"open_time_ms % {step} == 0 en todas las velas reales",
        },
        "series_gaps": ({"missing_windows": len(series_missing), "gap_segments": len(series_segments),
                         "gap_segment_examples": [[utc(a), utc(b)] for a, b in series_segments[:EXAMPLES]]}
                        if aligned else {"not_computed": "serie no alineada a la ventana UTC"}),
        window_key: window,
        "window_key": window_key,
    }


def research_status(technical_ok: bool, analysis: dict | None) -> dict:
    """Research eligibility of one read. Every criterion must hold; absence of evidence is a failure."""
    a = analysis or {}
    md = a.get("metadata", {})
    gaps = a.get("series_gaps", {})
    window = a.get(a.get("window_key", ""), {})
    criteria = {
        "technical_ok": technical_ok,
        "metadata_complete_and_consistent": md.get("ok") is True,
        "no_partial_read": all(md.get("checks", {}).get(k) is True for k in (
            "complete_is_true", "returned_equals_requested", "returned_equals_rows_received",
            "history_not_exhausted", "provider_page_short_is_false")),
        "utc_aligned_exact_ms": a.get("alignment", {}).get("utc_aligned") is True,
        "no_duplicates": a.get("duplicates") == 0,
        "zero_synthetic_candles": a.get("synthetic_declared") == 0,
        "zero_missing_windows_in_series": gaps.get("missing_windows") == 0,
        "zero_gap_segments_in_series": gaps.get("gap_segments") == 0,
        "window_full_real_coverage": window.get("full_real_coverage") is True,
        "window_zero_missing": window.get("missing_windows") == 0,
        "window_zero_synthetic": window.get("synthetic_candles_excluded") == 0,
    }
    failed = [name for name, passed in criteria.items() if not passed]
    return {"eligible": not failed, "criteria": criteria, "failed_criteria": failed}


def probe_read(venue: str, symbol: str, interval: str, closed_only: bool, run_started: datetime) -> dict:
    read = call(venue, symbol, interval, closed_only)
    summary = {k: read[k] for k in ("closed_only", "started_at", "finished_at", "seconds")}
    technical = {"call_ok": read["ok"], "analysis_ok": False}
    analysis = None
    if read["ok"]:
        try:
            analysis = analyse(venue, interval, read, int(time.time() * 1000), run_started)
            technical["analysis_ok"] = True
        except Exception as error:  # a defective read must not stop the other reads or combinations
            technical["analysis_error"] = f"{type(error).__name__}: {error}"
            technical["analysis_traceback_tail"] = traceback.format_exc()[-800:]
            analysis = None
    else:
        technical.update({k: read.get(k) for k in ("error_type", "error", "status_code", "traceback_tail")})
    technical["ok"] = technical["call_ok"] and technical["analysis_ok"]
    research = research_status(technical["ok"], analysis)
    if analysis is not None:
        analysis[analysis.pop("window_key")]["would_be_research_dataset"] = research["eligible"]
        summary["analysis"] = analysis
    summary["technical"] = technical
    summary["research"] = research
    return summary


def probe_one(venue: str, symbol: str, interval: str, run_started: datetime) -> dict:
    entry = {"venue": venue, "symbol": symbol, "interval": interval}
    for closed_only, key in ((True, "nexus_path"), (False, "measurement")):
        summary = probe_read(venue, symbol, interval, closed_only, run_started)
        entry[key] = summary
        t, r = summary["technical"], summary["research"]
        detail = t.get("error") or t.get("analysis_error") or ", ".join(r["failed_criteria"])
        print(f"{now_iso()}   {key}: técnico={'ok' if t['ok'] else 'FALLO'} "
              f"investigación={'elegible' if r['eligible'] else 'NO elegible'} {detail}", flush=True)
    entry["technical_ok"] = all(entry[k]["technical"]["ok"] for k in ("nexus_path", "measurement"))
    entry["research_eligible"] = all(entry[k]["research"]["eligible"] for k in ("nexus_path", "measurement"))
    return entry


def notice(title: str, payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::notice title={title}::{text}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    run_started = datetime.now(timezone.utc)
    report = {"probe": "nexus-phase2b-probe-v3", "started_at": now_iso(), "limit_per_call": LIMIT,
              "python": sys.version.split()[0], "metadata_contract": METADATA_CONTRACT, "results": []}
    for venue, symbol, interval in TARGETS:
        print(f"{now_iso()} sonda {venue} {symbol} {interval}", flush=True)
        try:
            entry = probe_one(venue, symbol, interval, run_started)
        except Exception as error:  # last-resort isolation between combinations
            entry = {"venue": venue, "symbol": symbol, "interval": interval, "technical_ok": False,
                     "research_eligible": False, "probe_error": f"{type(error).__name__}: {error}"}
        report["results"].append(entry)
        full = json.loads(json.dumps(entry, default=str))
        for key in ("nexus_path", "measurement"):
            tech = full.get(key, {}).get("technical", {}) if isinstance(full.get(key), dict) else {}
            if tech.get("traceback_tail"):
                tech["traceback_tail"] = tech["traceback_tail"][-300:]
        notice(f"sonda {venue} {symbol} {interval}", full)
    label = lambda e: f"{e['venue']} {e['symbol']} {e['interval']}"  # noqa: E731
    technical_failures = [label(e) for e in report["results"] if not e["technical_ok"]]
    not_eligible = [label(e) for e in report["results"] if not e["research_eligible"]]
    report["finished_at"] = now_iso()
    report["summary"] = {
        "combinations": len(TARGETS),
        "technical_failures": technical_failures,
        "research_not_eligible": not_eligible,
        "all_research_eligible": not not_eligible,
        "exit_code_rule": "0 solo si las 8 combinaciones son elegibles para investigación en sus dos lecturas",
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True, default=str), encoding="utf-8")
    print(f"{now_iso()} fallos técnicos: {len(technical_failures)} de {len(TARGETS)} {technical_failures}", flush=True)
    print(f"{now_iso()} no elegibles para investigación: {len(not_eligible)} de {len(TARGETS)} {not_eligible}",
          flush=True)
    return 0 if not not_eligible else 1


if __name__ == "__main__":
    sys.exit(main())
