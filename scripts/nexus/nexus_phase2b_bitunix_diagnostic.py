"""NEXUS Fase 2b — DIAGNÓSTICO técnico de Bitunix (solo lectura).

Objetivo: averiguar por qué el servicio EXISTENTE BitunixMarketService rechaza
con "Bitunix returned malformed candle data" cinco de las seis combinaciones
evaluadas por la sonda v3 (BTCUSDT 1d es el control positivo).

Cómo obtiene los datos originales sin modificar el servicio ni crear un cliente
HTTP propio:
* llama al método público get_candles(interval, 1000, closed_only=True,
  include_metadata=True) del servicio existente, igual que la sonda;
* mientras dura esa llamada, envuelve la función requests.get que el propio
  servicio usa con un registrador que delega en la función original sin
  alterarla y guarda cada respuesta tal como llega (URL, parámetros, estado
  HTTP y cuerpo literal);
* después reproduce, fila a fila y página a página, las comprobaciones del
  servicio en su mismo orden, para señalar la causa exacta del rechazo y
  clasificar TODAS las anomalías de las páginas recibidas (el servicio se
  detiene en la primera);
* reproduce también el filtro closed_only=True y el control de antigüedad
  ("datos desactualizados"). El servicio recibe un reloj de referencia fijo a
  través de su propio parámetro público clock_ms, y la reproducción usa ese
  mismo instante. Se registran expected_latest_open_ms, la última vela recibida,
  la última vela cerrada y la diferencia entre ambas;
* la reproducción predice el mensaje EXACTO del servicio (o éxito). Si el
  servicio falla por algo que no se puede reproducir desde los cuerpos
  recibidos (rechazo HTTP, límite de peticiones…), el resultado es
  "reproduccion_no_coincide": un error desconocido nunca cuenta como acierto.

El servicio solo descarga páginas hasta el primer error, de modo que las
páginas capturadas son exactamente las que provocaron el rechazo.

Salida: JSON completo (--output) con los cuerpos literales, un resumen por
stdout y una anotación "::notice" corta por combinación (muy por debajo del
límite de 4096 caracteres de GitHub). Código de salida: 0 solo si en las seis
combinaciones se capturaron datos, se clasificaron y la reproducción coincide
con el resultado real del servicio; en cualquier otro caso, 1. El código de
salida no juzga la calidad de los datos de Bitunix, sino si el diagnóstico es
completo y fiable.

No forma parte de NEXUS, no escribe nada fuera de --output, no usa
credenciales y no envía órdenes.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from services import bitunix_market_service as bitunix_module  # noqa: E402
from services.bitunix_market_service import BitunixMarketService  # noqa: E402

LIMIT = 1000
TARGETS = (
    ("BTCUSDT", "1d", "control"),
    ("BTCUSDT", "6h", "investigar"),
    ("ETHUSDT", "1d", "investigar"),
    ("ETHUSDT", "6h", "investigar"),
    ("SOLUSDT", "1d", "investigar"),
    ("SOLUSDT", "6h", "investigar"),
)
FIELDS = ("time", "open", "high", "low", "close", "baseVol")
EXAMPLES = 5
# Exact messages the existing service raises, reproduced by the diagnostic.
MALFORMED = "Bitunix returned malformed candle data"
GAP = "Bitunix candle series has a gap or interval mismatch"
STALE = "Bitunix devolvió datos desactualizados"
UNSUCCESSFUL = "Bitunix returned an unsuccessful market-data response"
INVALID_CANDLE_PAYLOAD = "Bitunix returned an invalid candle payload"
INVALID_JSON = "Bitunix returned invalid public market-data JSON"
OK = "ok"

# Anomaly codes -> the categories requested by the audit.
CATEGORY = {
    "row_not_object": "campos_ausentes_o_incorrectos",
    "missing_field": "campos_ausentes_o_incorrectos",
    "time_not_integer": "campos_ausentes_o_incorrectos",
    "value_not_numeric": "valores_no_numericos_o_no_finitos",
    "value_not_finite": "valores_no_numericos_o_no_finitos",
    "timestamp_not_positive": "campos_ausentes_o_incorrectos",
    "price_not_positive": "precios_cero_o_negativos",
    "volume_negative": "volumen_invalido",
    "high_below_open_close_low": "inconsistencias_ohlc",
    "low_above_open_close_high": "inconsistencias_ohlc",
    "duplicate_timestamp": "timestamps_duplicados",          # service check name (first failure)
    "duplicate_timestamp_within_page": "timestamps_duplicados",
    "duplicate_timestamp_across_pages": "timestamps_duplicados",
    "page_overlaps_previous": "solapamiento_entre_paginas",
    "page_out_of_order": "orden_entre_paginas",
    "interval_gap": "separacion_temporal_incorrecta",
    "interval_irregular": "separacion_temporal_incorrecta",
    "timestamp_not_aligned": "timestamps_no_alineados",
    "page_payload_invalid": "respuesta_de_pagina_invalida",
}
# The order of the rows inside a page is NOT an anomaly: the service sorts every page
# (normalized.sort(key=candle[0])). It is reported per page as descriptive data only.


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def utc(ms: int | None) -> str | None:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except (OverflowError, OSError, ValueError):
        return None


class Recorder:
    """Transparent wrapper around the requests.get the service already uses.

    It delegates every call unchanged and only records what Bitunix returned.
    """

    def __init__(self, original):
        self.original = original
        self.calls: list[dict] = []

    def __call__(self, url, *args, **kwargs):
        entry = {"url": url, "params": dict(kwargs.get("params") or {}), "started_at": now_iso()}
        t0 = time.monotonic()
        try:
            response = self.original(url, *args, **kwargs)
        except Exception as error:
            entry.update({"exception": f"{type(error).__name__}: {error}",
                          "seconds": round(time.monotonic() - t0, 3)})
            self.calls.append(entry)
            raise
        # Reading .content/.text only reads the body requests already cached: the same Response
        # object is returned to the service unchanged.
        content = getattr(response, "content", None)
        raw = bytes(content) if isinstance(content, (bytes, bytearray)) else None
        body = getattr(response, "text", None)
        entry.update({
            "http_status": getattr(response, "status_code", None),
            "content_type": (getattr(response, "headers", None) or {}).get("Content-Type"),
            "encoding": getattr(response, "encoding", None),
            # Forensic evidence: the exact bytes received, and their SHA-256 over those bytes.
            "body_content_base64": base64.b64encode(raw).decode("ascii") if raw is not None else None,
            "body_content_sha256": hashlib.sha256(raw).hexdigest() if raw is not None else None,
            "body_content_bytes": len(raw) if raw is not None else None,
            # Decoded text, for reading only.
            "body_text": body,
            "body_text_sha256_utf8": hashlib.sha256(body.encode("utf-8")).hexdigest() if isinstance(body, str) else None,
            "seconds": round(time.monotonic() - t0, 3),
        })
        self.calls.append(entry)
        return response


def capture(symbol: str, interval: str, reference_now_ms: int) -> tuple[dict, list[dict]]:
    """Run the existing public get_candles while recording the raw responses.

    The service receives a fixed reference clock through its own public constructor parameter
    `clock_ms`, so the service and the replay judge freshness at exactly the same instant.
    """
    recorder = Recorder(bitunix_module.requests.get)
    clock_reads: list[int] = []

    def reference_clock() -> int:
        clock_reads.append(reference_now_ms)
        return reference_now_ms

    outcome: dict = {"started_at": now_iso(), "closed_only": True, "limit": LIMIT,
                     "reference_now_ms": reference_now_ms, "reference_now_utc": utc(reference_now_ms),
                     "service_clock_reads": clock_reads}
    with mock.patch.object(bitunix_module.requests, "get", recorder):
        try:
            meta = BitunixMarketService(symbol, clock_ms=reference_clock).get_candles(
                interval=interval, limit=LIMIT, closed_only=True, include_metadata=True)
            outcome.update({"ok": True, "returned": meta.get("returned"), "complete": meta.get("complete")})
        except Exception as error:
            outcome.update({"ok": False, "error_type": type(error).__name__, "error": str(error),
                            "status_code": getattr(error, "status_code", None),
                            "traceback_tail": traceback.format_exc()[-600:]})
    outcome["finished_at"] = now_iso()
    return outcome, recorder.calls


def row_findings(item) -> tuple[list[str], dict]:
    """Every anomaly of one raw row, using the same conversions as the service."""
    if not isinstance(item, dict):
        return ["row_not_object"], {}
    found: list[str] = []
    details: dict = {}
    missing = [f for f in FIELDS if f not in item]
    if missing:
        found.append("missing_field")
        details["missing_fields"] = missing
    values: dict = {}
    if "time" in item:
        try:
            values["time"] = int(item["time"])  # the service uses int(item["time"])
        except (TypeError, ValueError, OverflowError):
            found.append("time_not_integer")
            details["time_raw"] = item["time"]
    bad_numeric, bad_finite = [], []
    for field in FIELDS[1:]:
        if field not in item:
            continue
        try:
            number = float(item[field])  # the service uses float(...)
        except (TypeError, ValueError, OverflowError):
            bad_numeric.append(field)
            continue
        if not math.isfinite(number):
            bad_finite.append(field)
        values[field] = number
    if bad_numeric:
        found.append("value_not_numeric")
        details["not_numeric_fields"] = {f: item[f] for f in bad_numeric}
    if bad_finite:
        found.append("value_not_finite")
        details["not_finite_fields"] = {f: item[f] for f in bad_finite}
    if "time" in values and values["time"] <= 0:
        found.append("timestamp_not_positive")
    prices = [values[f] for f in ("open", "high", "low", "close") if f in values and math.isfinite(values[f])]
    if prices and min(prices) <= 0:
        found.append("price_not_positive")
    if "baseVol" in values and math.isfinite(values["baseVol"]) and values["baseVol"] < 0:
        found.append("volume_negative")
    if all(f in values and math.isfinite(values[f]) for f in ("open", "high", "low", "close")):
        o, h, low, c = values["open"], values["high"], values["low"], values["close"]
        if h < max(o, c, low):
            found.append("high_below_open_close_low")
        if low > min(o, c, h):
            found.append("low_above_open_close_high")
    details["parsed_time"] = values.get("time")
    return found, details


# Checks the service applies inside its per-row try block (any of them -> "malformed").
ROW_CHECKS = ("row_not_object", "missing_field", "time_not_integer", "value_not_numeric",
              "timestamp_not_positive", "value_not_finite", "price_not_positive", "volume_negative",
              "high_below_open_close_low", "low_above_open_close_high", "duplicate_timestamp")
# Order of the validity condition after conversion (an `or` chain in the service).
VALIDITY_ORDER = ("timestamp_not_positive", "value_not_finite", "price_not_positive", "volume_negative",
                  "high_below_open_close_low", "low_above_open_close_high")


def service_first_check(item, found: list[str]) -> str:
    """The exact check on which the service raises for this row, following its code order:
    conversion of time, open, high, low, close, baseVol (in that order), then the validity
    condition, then the duplicate check."""
    if not isinstance(item, dict):
        return "row_not_object"
    for field in FIELDS:
        if field not in item:
            return "missing_field"
        try:
            int(item[field]) if field == "time" else float(item[field])
        except (TypeError, ValueError, OverflowError):
            return "time_not_integer" if field == "time" else "value_not_numeric"
    for check in VALIDITY_ORDER:
        if check in found:
            return check
    return "duplicate_timestamp"


def _is_int_like(value) -> bool:
    try:
        int(value)
        return True
    except (TypeError, ValueError, OverflowError):
        return False


def classify(calls: list[dict], interval: str, reference_now_ms: int) -> dict:
    """Replay the service's per-page parsing on the recorded pages and classify every anomaly."""
    step = BitunixMarketService.INTERVAL_MS[interval]
    anomalies: Counter = Counter()
    examples: dict[str, list] = {}
    seen: set[int] = set()
    accumulated: list[int] = []  # timestamps already accepted, oldest first (like `candles`)
    first_failure = None  # first check the service would fail on, in its own order
    pages = []
    field_types: Counter = Counter()

    def note(code, page_index, row_index, raw, extra=None):
        anomalies[code] += 1
        bucket = examples.setdefault(code, [])
        if len(bucket) < EXAMPLES:
            bucket.append({"page": page_index, "row": row_index, "raw_row": raw, **(extra or {})})

    for page_index, call in enumerate(c for c in calls if c["url"].endswith("/kline")):
        page = {"page": page_index, "params": call["params"], "http_status": call.get("http_status"),
                "body_content_sha256": call.get("body_content_sha256"), "rows": None}
        pages.append(page)
        try:
            raw = base64.b64decode(call["body_content_base64"]) if call.get("body_content_base64") else None
            payload = json.loads(raw if raw is not None else (call.get("body_text") or ""))
        except (TypeError, ValueError):
            note("page_payload_invalid", page_index, None, (call.get("body_text") or "")[:300])
            first_failure = first_failure or {"page": page_index, "check": "page_payload_invalid",
                                              "category": CATEGORY["page_payload_invalid"], "service_error": INVALID_JSON}
            continue
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(payload, dict) or payload.get("code") != 0 or not isinstance(data, list):
            # Same order as the service: _request_data checks dict/code, get_candles then checks the list.
            reason = UNSUCCESSFUL if not isinstance(payload, dict) or payload.get("code") != 0 else INVALID_CANDLE_PAYLOAD
            note("page_payload_invalid", page_index, None, {k: payload.get(k) for k in ("code", "msg")}
                 if isinstance(payload, dict) else str(payload)[:300])
            first_failure = first_failure or {"page": page_index, "check": "page_payload_invalid",
                                              "category": CATEGORY["page_payload_invalid"], "service_error": reason}
            continue
        page["rows"] = len(data)
        page_ok = first_failure is None
        page_times: list[int] = []
        page_seen: set[int] = set()
        raw_times = [int(i["time"]) for i in data if isinstance(i, dict) and _is_int_like(i.get("time"))]
        # Descriptive only: the service sorts each page, so the original order never causes a rejection.
        page["raw_order"] = ("vacía" if not raw_times else
                             "un_solo_timestamp" if len(set(raw_times)) == 1 else
                             "ascendente" if raw_times == sorted(raw_times) else
                             "descendente" if raw_times == sorted(raw_times, reverse=True) else "mixto")
        for row_index, item in enumerate(data):
            if isinstance(item, dict):
                for k, v in item.items():
                    field_types[f"{k}:{type(v).__name__}"] += 1
            found, details = row_findings(item)
            t = details.get("parsed_time")
            if t is not None:
                if t in seen:  # the service keeps one `seen` set across all pages
                    found.append("duplicate_timestamp")
                    note("duplicate_timestamp_within_page" if t in page_seen else "duplicate_timestamp_across_pages",
                         page_index, row_index, item, {"time_utc": utc(t)})
                else:
                    seen.add(t)
                page_seen.add(t)
                page_times.append(t)
                if t % step != 0:
                    note("timestamp_not_aligned", page_index, row_index, item, {"time_utc": utc(t)})
            for code in (c for c in found if c != "duplicate_timestamp"):
                note(code, page_index, row_index, item,
                     {k: v for k, v in details.items() if k != "parsed_time"} | {"time_utc": utc(t)})
            if found and page_ok and first_failure is None:
                check = service_first_check(item, found)
                first_failure = {"page": page_index, "row": row_index, "check": check,
                                 "category": CATEGORY[check], "raw_row": item, "time_utc": utc(t)}
                if check == "duplicate_timestamp":
                    first_failure["scope"] = "misma_pagina" if t in page_times[:-1] else "entre_paginas"
        ordered = sorted(set(page_times))
        # Relation with the pages already accepted. Pagination goes backwards in time (endTime), so a
        # correct page is entirely older than everything accepted. The service rejects the series when
        # the newest row of the page is >= the oldest accepted row (normalized[-1][0] >= candles[0][0]).
        if not accumulated or not ordered:
            relation = "primera" if not accumulated else "vacía"
        elif ordered[-1] < accumulated[0]:
            relation = "anterior_sin_solape"
        elif ordered[0] > accumulated[-1]:
            relation = "posterior_orden_incorrecto"
        else:
            relation = "solapa"
        page["relation_to_previous_pages"] = relation
        if relation in ("solapa", "posterior_orden_incorrecto"):
            code = "page_overlaps_previous" if relation == "solapa" else "page_out_of_order"
            note(code, page_index, None, None, {"page_range_utc": [utc(ordered[0]), utc(ordered[-1])],
                                                "accepted_range_utc": [utc(accumulated[0]), utc(accumulated[-1])]})
            if first_failure is None:
                first_failure = {"page": page_index, "check": code, "category": CATEGORY[code],
                                 "page_range_utc": [utc(ordered[0]), utc(ordered[-1])],
                                 "oldest_accepted_utc": utc(accumulated[0])}
        accumulated = sorted(set(ordered) | set(accumulated))
        page["first_time_utc"] = utc(ordered[0]) if ordered else None
        page["last_time_utc"] = utc(ordered[-1]) if ordered else None
    series = sorted(set(accumulated))
    steps = Counter(series[i + 1] - series[i] for i in range(len(series) - 1))
    for i in range(len(series) - 1):
        delta = series[i + 1] - series[i]
        if delta != step:
            # A multiple of the interval means whole windows are missing; anything else is irregular spacing.
            code = "interval_gap" if delta % step == 0 else "interval_irregular"
            note(code, None, None, None, {"from_utc": utc(series[i]), "to_utc": utc(series[i + 1]), "delta_ms": delta,
                                          "missing_windows": delta // step - 1 if code == "interval_gap" else None})
    by_category: Counter = Counter()
    for code, n in anomalies.items():
        by_category[CATEGORY[code]] += n
    # --- Full replay of the service's outcome, in its own order, at the same reference instant ---
    expected_latest = (reference_now_ms // step) * step - step  # last window that must already be closed
    closed = [t for t in series if t + step <= reference_now_ms]  # closed_only=True filter
    freshness = {
        "reference_now_ms": reference_now_ms, "reference_now_utc": utc(reference_now_ms),
        "expected_latest_open_ms": expected_latest, "expected_latest_open_utc": utc(expected_latest),
        "last_received_utc": utc(series[-1]) if series else None,
        "open_rows_excluded": len(series) - len(closed),
        "closed_rows": len(closed),
        "last_closed_received_ms": closed[-1] if closed else None,
        "last_closed_received_utc": utc(closed[-1]) if closed else None,
        "difference_ms": (expected_latest - closed[-1]) if closed else None,  # > 0: behind; < 0: ahead
        "difference_windows": ((expected_latest - closed[-1]) / step) if closed else None,
        "is_stale": (not closed) or closed[-1] != expected_latest,
    }
    request_problems = [c for c in calls if c["url"].endswith("/kline")
                        and (c.get("exception") or c.get("http_status") != 200)]
    if request_problems:
        # HTTP refusals, rate limits, retries, network errors: not reproduced from the body -> no prediction.
        predicted_label, predicted_error = "no_reproducible", None
    elif first_failure is not None:
        predicted_error = first_failure.get("service_error", MALFORMED)
        predicted_label = "payload" if first_failure["check"] == "page_payload_invalid" else "malformed"
    elif anomalies.get("interval_gap") or anomalies.get("interval_irregular"):
        # The service checks spacing on all rows (open one included) BEFORE filtering closed candles.
        predicted_label, predicted_error = "gap", GAP
    elif freshness["is_stale"]:
        predicted_label, predicted_error = "stale", STALE
    else:
        predicted_label, predicted_error = "ok", OK
    return {
        "pages_captured": len(pages), "pages": pages,
        "rows_captured": sum(p["rows"] or 0 for p in pages),
        "first_service_failure": first_failure,
        "predicted_service_outcome": predicted_label,
        "predicted_service_error": predicted_error,
        "freshness": freshness,
        "anomaly_counts": dict(sorted(anomalies.items())),
        "anomaly_counts_by_category": dict(sorted(by_category.items())),
        "anomaly_examples": examples,
        "observed_field_types": dict(sorted(field_types.items())),
        "raw_order_per_page": [p.get("raw_order") for p in pages],
        "relation_to_previous_pages": [p.get("relation_to_previous_pages") for p in pages],
        "step_histogram_ms": {str(k): v for k, v in sorted(steps.items())},
        "series_first_utc": utc(series[0]) if series else None,
        "series_last_utc": utc(series[-1]) if series else None,
    }


def consistent(outcome: dict, classification: dict) -> bool:
    """The replay must predict EXACTLY what the real service did: success, or the same error message.

    No category is accepted by default; an error the replay cannot reproduce is never a match.
    """
    predicted = classification.get("predicted_service_error")
    if predicted is None:
        return False
    if outcome.get("ok") is True:
        return predicted == OK
    return predicted != OK and outcome.get("error") == predicted


def diagnose(symbol: str, interval: str, role: str, reference_now_ms: int | None = None) -> tuple[dict, bool]:
    entry = {"symbol": symbol, "interval": interval, "role": role}
    reference = int(time.time() * 1000) if reference_now_ms is None else int(reference_now_ms)
    entry["reference_now_ms"] = reference
    try:
        outcome, calls = capture(symbol, interval, reference)
        entry["service_outcome"] = outcome
        entry["raw_calls"] = calls
        kline_calls = [c for c in calls if c["url"].endswith("/kline")]
        if not kline_calls or not all(isinstance(c.get("body_content_base64"), str) for c in kline_calls):
            entry["diagnostic_status"] = "sin_datos_originales"
            return entry, False
        classification = classify(calls, interval, reference)
        entry["classification"] = classification
        entry["replay_matches_service"] = consistent(outcome, classification)
        entry["diagnostic_status"] = "completo" if entry["replay_matches_service"] else "reproduccion_no_coincide"
        return entry, entry["replay_matches_service"]
    except Exception as error:  # a defect in one combination must not stop the others
        entry["diagnostic_status"] = "error_del_diagnostico"
        entry["diagnostic_error"] = f"{type(error).__name__}: {error}"
        entry["diagnostic_traceback_tail"] = traceback.format_exc()[-800:]
        return entry, False


def short_summary(entry: dict) -> dict:
    c = entry.get("classification") or {}
    out = entry.get("service_outcome") or {}
    first = c.get("first_service_failure") or {}
    return {
        "symbol": entry["symbol"], "interval": entry["interval"], "role": entry["role"],
        "diagnostic_status": entry.get("diagnostic_status"),
        "service": "ok" if out.get("ok") else out.get("error"),
        "pages": c.get("pages_captured"), "rows": c.get("rows_captured"),
        "raw_order_per_page": c.get("raw_order_per_page"),
        "first_failure": {k: first.get(k) for k in ("page", "row", "check", "category", "time_utc")} if first else None,
        "by_category": c.get("anomaly_counts_by_category"),
        "predicted": c.get("predicted_service_error"),
        "freshness": {k: (c.get("freshness") or {}).get(k) for k in (
            "expected_latest_open_utc", "last_closed_received_utc", "difference_ms", "open_rows_excluded")},
        "replay_matches_service": entry.get("replay_matches_service"),
    }


def notice(title: str, payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)[:3500]
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::notice title={title}::{text}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--reference-now-ms", type=int, default=None,
                        help="Instante de referencia fijo (solo pruebas). Por defecto: el instante actual, "
                             "tomado una vez por combinación y compartido por servicio y reproducción.")
    args = parser.parse_args(argv)
    report = {"diagnostic": "nexus-phase2b-bitunix-diagnostic-v1", "started_at": now_iso(),
              "python": sys.version.split()[0], "limit": LIMIT, "closed_only": True, "results": []}
    incomplete = []
    for symbol, interval, role in TARGETS:
        print(f"{now_iso()} diagnóstico bitunix {symbol} {interval} ({role})", flush=True)
        entry, ok = diagnose(symbol, interval, role, args.reference_now_ms)
        report["results"].append(entry)
        if not ok:
            incomplete.append(f"{symbol} {interval}")
        summary = short_summary(entry)
        print(f"{now_iso()}   {json.dumps(summary, ensure_ascii=False)}", flush=True)
        notice(f"diagnóstico bitunix {symbol} {interval}", summary)
    report["finished_at"] = now_iso()
    report["summary"] = {
        "combinations": len(TARGETS),
        "diagnostic_incomplete": incomplete,
        "results": [short_summary(e) for e in report["results"]],
        "exit_code_rule": "0 solo si las 6 combinaciones tienen datos originales capturados, clasificados y "
                          "una reproducción que coincide con el resultado real del servicio",
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True, default=str), encoding="utf-8")
    print(f"{now_iso()} diagnóstico incompleto en {len(incomplete)} de {len(TARGETS)} {incomplete}", flush=True)
    return 0 if not incomplete else 1


if __name__ == "__main__":
    sys.exit(main())
