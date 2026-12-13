"""Pruebas locales sin red del diagnóstico Bitunix de la fase 2b.

Datos SIMULADOS: se sustituye requests.get por un servidor kline falso con la
forma de la API pública de Bitunix. El servicio BitunixMarketService que se
ejecuta es el REAL (sin modificar), así que su validación y su paginación son
las de producción. Validan el comportamiento del diagnóstico; NO son evidencia
sobre los datos reales de Bitunix.

Fuera de testpaths (tests/) a propósito: no entra en la suite de regresión.
Ejecución: PYTHONPATH=backend python -m unittest -v scripts/nexus/test_nexus_phase2b_bitunix_diagnostic.py
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("bitunix_diag", HERE / "nexus_phase2b_bitunix_diagnostic.py")
diag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diag)

import requests  # noqa: E402

STEP = diag.BitunixMarketService.INTERVAL_MS


class FakeResponse:
    """Like requests.Response: `content` holds the original bytes, `text` their decoding."""

    def __init__(self, payload, status=200, raw_text=None, encoding="utf-8"):
        self.status_code = status
        self.headers = {"Content-Type": "application/json"}
        self.encoding = encoding
        text = raw_text if raw_text is not None else json.dumps(payload)
        self.content = text.encode(encoding)
        self.text = self.content.decode(encoding)

    def json(self):
        return json.loads(self.content)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)


class FakeBitunix:
    """Kline endpoint: newest rows first, `limit` rows strictly before endTime."""

    def __init__(self, order="desc", encoding="utf-8", now_ms=None, lag_windows=0, include_forming=True,
                 status=200):
        self.mutations = {}   # (symbol, interval) -> fn(rows, params) -> rows
        self.raise_for = set()
        self.order = order    # row order inside each page: desc, asc or mixed
        self.encoding = encoding
        # Fixed reference instant shared with the diagnostic (deterministic tests).
        self.now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        self.lag_windows = lag_windows          # newest returned row is this many windows behind
        self.include_forming = include_forming  # whether the still-open candle is returned
        self.status = status

    def series(self, interval, end_time):
        step = STEP[interval]
        newest = (self.now_ms // step) * step  # forming candle
        if not self.include_forming:
            newest -= step
        newest -= self.lag_windows * step
        if end_time is not None:
            newest = min(newest, end_time - step)
        return newest, step

    def __call__(self, url, params=None, timeout=None):
        if not url.endswith("/kline"):
            raise AssertionError(f"unexpected endpoint {url}")
        symbol, interval = params["symbol"], params["interval"]
        if (symbol, interval) in self.raise_for:
            raise requests.ConnectionError("simulado: sin red")
        if self.status != 200:
            return FakeResponse({"code": 0, "data": []}, status=self.status)
        newest, step = self.series(interval, params.get("endTime"))
        rows = [{"time": newest - i * step, "open": "100.5", "high": "102.0", "low": "99.0",
                 "close": "101.0", "baseVol": "12.5"} for i in range(int(params["limit"]))]
        if self.order == "asc":
            rows = rows[::-1]
        elif self.order == "mixed":
            rows = rows[1::2] + rows[0::2]
        fn = self.mutations.get((symbol, interval))
        if fn:
            rows = fn(rows, params)
        return FakeResponse({"code": 0, "data": rows}, encoding=self.encoding)


def first_page_only(mutate):
    """Apply a mutation only to the first page (no endTime)."""
    def fn(rows, params):
        return mutate(rows) if "endTime" not in params else rows
    return fn


def set_row(index, **fields):
    def mutate(rows):
        rows[index] = dict(rows[index], **fields)
        return rows
    return first_page_only(mutate)


def del_field(index, field):
    def mutate(rows):
        rows[index] = {k: v for k, v in rows[index].items() if k != field}
        return rows
    return first_page_only(mutate)


def run_main(fake):
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "diag.json")
        buf = io.StringIO()
        with mock.patch.object(diag.bitunix_module.requests, "get", fake), contextlib.redirect_stdout(buf):
            code = diag.main(["--output", out, "--reference-now-ms", str(fake.now_ms)])
        with open(out, encoding="utf-8") as fh:
            report = json.load(fh)
    return code, report, buf.getvalue()


def result(report, symbol, interval):
    return next(e for e in report["results"] if (e["symbol"], e["interval"]) == (symbol, interval))


def diagnose_one(fake, symbol="ETHUSDT", interval="1d"):
    with mock.patch.object(diag.bitunix_module.requests, "get", fake):
        entry, ok = diag.diagnose(symbol, interval, "investigar", getattr(fake, "now_ms", None))
    return entry, ok


class EndToEnd(unittest.TestCase):

    def test_all_clean_exit_0_and_control_ok(self):
        code, report, out = run_main(FakeBitunix())
        self.assertEqual(code, 0)
        self.assertEqual(len(report["results"]), 6)
        self.assertEqual(out.count("::notice title=diagnóstico bitunix "), 6)
        for line in out.splitlines():
            if line.startswith("::notice"):
                self.assertLess(len(line), 4096)
        for e in report["results"]:
            self.assertTrue(e["service_outcome"]["ok"], e["symbol"])
            self.assertEqual(e["classification"]["predicted_service_outcome"], "ok")
            self.assertEqual(e["classification"]["anomaly_counts"], {})
            self.assertTrue(e["replay_matches_service"])
            self.assertEqual(e["classification"]["pages_captured"], 6)  # 1001 rows / 200 per page
            self.assertEqual(e["classification"]["pages"][0]["raw_order"], "descendente")

    def test_raw_bodies_are_recorded_verbatim(self):
        fake = FakeBitunix()
        code, report, _ = run_main(fake)
        call = result(report, "BTCUSDT", "1d")["raw_calls"][0]
        raw = base64.b64decode(call["body_content_base64"])
        self.assertEqual(call["body_content_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(call["body_content_bytes"], len(raw))
        self.assertEqual(raw.decode("utf-8"), call["body_text"])
        self.assertEqual(json.loads(raw)["code"], 0)
        self.assertEqual(call["params"]["symbol"], "BTCUSDT")
        self.assertEqual(call["params"]["limit"], 200)

    def test_one_combination_malformed_others_complete(self):
        fake = FakeBitunix()
        fake.mutations[("ETHUSDT", "6h")] = set_row(7, high="98.0")  # high below open/close/low
        code, report, _ = run_main(fake)
        self.assertEqual(code, 0)  # diagnosis complete and explained, data problem identified
        e = result(report, "ETHUSDT", "6h")
        self.assertEqual(e["service_outcome"]["error"], diag.MALFORMED)
        first = e["classification"]["first_service_failure"]
        self.assertEqual((first["page"], first["row"], first["check"], first["category"]),
                         (0, 7, "high_below_open_close_low", "inconsistencias_ohlc"))
        self.assertTrue(e["replay_matches_service"])
        control = result(report, "BTCUSDT", "1d")
        self.assertTrue(control["service_outcome"]["ok"])

    def test_network_error_no_raw_data_exit_1(self):
        fake = FakeBitunix()
        fake.raise_for.add(("SOLUSDT", "6h"))
        code, report, _ = run_main(fake)
        self.assertEqual(code, 1)
        e = result(report, "SOLUSDT", "6h")
        self.assertEqual(e["diagnostic_status"], "sin_datos_originales")
        self.assertIn("exception", e["raw_calls"][0])
        self.assertEqual(report["summary"]["diagnostic_incomplete"], ["SOLUSDT 6h"])

    def test_replay_mismatch_exit_1(self):
        fake = FakeBitunix()
        real_classify = diag.classify

        def wrong(calls, interval, reference_now_ms):
            c = real_classify(calls, interval, reference_now_ms)
            if interval == "6h":
                c["predicted_service_error"] = diag.MALFORMED
            return c
        with mock.patch.object(diag, "classify", wrong):
            code, report, _ = run_main(fake)
        self.assertEqual(code, 1)
        self.assertEqual(result(report, "BTCUSDT", "6h")["diagnostic_status"], "reproduccion_no_coincide")

    def test_diagnostic_exception_isolated(self):
        fake = FakeBitunix()
        real_classify = diag.classify

        def boom(calls, interval, reference_now_ms):
            if interval == "1d":
                raise KeyError("fallo simulado del diagnóstico")
            return real_classify(calls, interval, reference_now_ms)
        with mock.patch.object(diag, "classify", boom):
            code, report, _ = run_main(fake)
        self.assertEqual(code, 1)
        self.assertEqual(len(report["results"]), 6)
        self.assertEqual(result(report, "SOLUSDT", "1d")["diagnostic_status"], "error_del_diagnostico")
        self.assertEqual(result(report, "SOLUSDT", "6h")["diagnostic_status"], "completo")


class Classification(unittest.TestCase):
    """Each audit category, with the real service deciding the outcome."""

    def check(self, mutation, check, category, row=3, interval="1d", service_error=diag.MALFORMED):
        fake = FakeBitunix()
        fake.mutations[("ETHUSDT", interval)] = mutation
        entry, ok = diagnose_one(fake, interval=interval)
        self.assertTrue(ok, entry.get("diagnostic_status"))
        self.assertEqual(entry["service_outcome"].get("error"), service_error)
        first = entry["classification"]["first_service_failure"]
        self.assertEqual(first["check"], check)
        self.assertEqual(first["category"], category)
        if row is not None:
            self.assertEqual(first["row"], row)
        self.assertIn(category, entry["classification"]["anomaly_counts_by_category"])
        return entry

    def test_missing_field(self):
        e = self.check(del_field(3, "baseVol"), "missing_field", "campos_ausentes_o_incorrectos")
        ex = e["classification"]["anomaly_examples"]["missing_field"][0]
        self.assertEqual(ex["missing_fields"], ["baseVol"])
        self.assertNotIn("baseVol", ex["raw_row"])

    def test_time_not_integer(self):
        self.check(set_row(3, time="1765584000000.0"), "time_not_integer", "campos_ausentes_o_incorrectos")

    def test_value_not_numeric(self):
        e = self.check(set_row(3, open="abc"), "value_not_numeric", "valores_no_numericos_o_no_finitos")
        self.assertEqual(e["classification"]["anomaly_examples"]["value_not_numeric"][0]["not_numeric_fields"],
                         {"open": "abc"})

    def test_value_not_finite(self):
        self.check(set_row(3, close="NaN"), "value_not_finite", "valores_no_numericos_o_no_finitos")

    def test_price_zero(self):
        self.check(set_row(3, low="0"), "price_not_positive", "precios_cero_o_negativos")

    def test_volume_negative(self):
        self.check(set_row(3, baseVol="-1"), "volume_negative", "volumen_invalido")

    def test_high_below(self):
        self.check(set_row(3, high="100.0"), "high_below_open_close_low", "inconsistencias_ohlc")

    def test_low_above(self):
        self.check(set_row(3, low="101.0"), "low_above_open_close_high", "inconsistencias_ohlc")

    def test_duplicate_timestamp_in_page(self):
        def mutate(rows):
            rows[4] = dict(rows[4], time=rows[3]["time"])
            return rows
        e = self.check(first_page_only(mutate), "duplicate_timestamp", "timestamps_duplicados", row=4)
        c = e["classification"]
        self.assertEqual(c["first_service_failure"]["scope"], "misma_pagina")
        self.assertEqual(c["anomaly_counts"]["duplicate_timestamp_within_page"], 1)
        self.assertNotIn("duplicate_timestamp_across_pages", c["anomaly_counts"])

    def test_duplicate_timestamp_across_pages(self):
        # Second page repeats the oldest row already accepted (an inclusive endTime would do this).
        def fn(rows, params):
            if "endTime" in params and int(params["endTime"]) == fn.first_end:
                rows.insert(0, dict(rows[0], time=int(params["endTime"])))
                rows.pop()
            elif "endTime" in params and fn.first_end is None:
                fn.first_end = int(params["endTime"])
                return fn(rows, params)
            return rows
        fn.first_end = None
        e = self.check(fn, "duplicate_timestamp", "timestamps_duplicados", row=0)
        c = e["classification"]
        self.assertEqual(c["first_service_failure"]["page"], 1)
        self.assertEqual(c["first_service_failure"]["scope"], "entre_paginas")
        self.assertEqual(c["anomaly_counts"]["duplicate_timestamp_across_pages"], 1)
        self.assertNotIn("duplicate_timestamp_within_page", c["anomaly_counts"])

    def test_page_overlap(self):
        # Second page includes a row newer than the oldest already accepted (not an exact duplicate).
        def fn(rows, params):
            if "endTime" in params:
                rows.insert(0, dict(rows[0], time=int(params["endTime"]) + STEP["1d"] // 2))
                rows.pop()
            return rows
        e = self.check(fn, "page_overlaps_previous", "solapamiento_entre_paginas", row=None)
        self.assertEqual(e["classification"]["first_service_failure"]["page"], 1)
        self.assertEqual(e["classification"]["relation_to_previous_pages"], ["primera", "solapa"])
        self.assertIn("timestamp_not_aligned", e["classification"]["anomaly_counts"])

    def test_gap_reports_gap_error_not_malformed(self):
        def mutate(rows):
            del rows[10]
            rows.append(dict(rows[-1], time=rows[-1]["time"] - STEP["1d"]))
            return rows
        fake = FakeBitunix()
        fake.mutations[("ETHUSDT", "1d")] = first_page_only(mutate)
        entry, ok = diagnose_one(fake)
        self.assertTrue(ok)
        self.assertEqual(entry["service_outcome"]["error"], diag.GAP)
        c = entry["classification"]
        self.assertIsNone(c["first_service_failure"])
        self.assertEqual(c["predicted_service_outcome"], "gap")
        self.assertEqual(c["anomaly_counts"]["interval_gap"], 1)
        self.assertEqual(c["anomaly_examples"]["interval_gap"][0]["missing_windows"], 1)
        self.assertNotIn("interval_irregular", c["anomaly_counts"])
        self.assertIn("separacion_temporal_incorrecta", c["anomaly_counts_by_category"])

    def test_page_out_of_order_newer_than_accepted(self):
        # Second page is entirely NEWER than what was already accepted (wrong direction, no overlap).
        def fn(rows, params):
            if "endTime" in params:
                newest_accepted = int(params["endTime"]) + 199 * STEP["1d"]
                rows = [dict(r, time=newest_accepted + (i + 1) * STEP["1d"]) for i, r in enumerate(rows)][::-1]
            return rows
        e = self.check(fn, "page_out_of_order", "orden_entre_paginas", row=None)
        c = e["classification"]
        self.assertEqual(c["relation_to_previous_pages"], ["primera", "posterior_orden_incorrecto"])
        self.assertNotIn("page_overlaps_previous", c["anomaly_counts"])

    def test_irregular_spacing_vs_gap(self):
        # One row moved 1 ms: not a whole missing window -> irregular spacing (and misaligned).
        def mutate(rows):
            rows[10] = dict(rows[10], time=rows[10]["time"] + 1)
            return rows
        fake = FakeBitunix()
        fake.mutations[("ETHUSDT", "6h")] = first_page_only(mutate)
        entry, ok = diagnose_one(fake, interval="6h")
        self.assertTrue(ok)
        self.assertEqual(entry["service_outcome"]["error"], diag.GAP)
        c = entry["classification"]
        self.assertEqual(c["predicted_service_outcome"], "gap")
        self.assertEqual(c["anomaly_counts"]["interval_irregular"], 2)  # before and after the moved row
        self.assertNotIn("interval_gap", c["anomaly_counts"])
        self.assertEqual(c["anomaly_counts"]["timestamp_not_aligned"], 1)

    def test_precedence_follows_service_order(self):
        # Same row: missing open AND negative volume -> the service raises on the missing field first.
        def mutate(rows):
            rows[2] = {k: v for k, v in rows[2].items() if k != "open"} | {"baseVol": "-5"}
            return rows
        e = self.check(first_page_only(mutate), "missing_field", "campos_ausentes_o_incorrectos", row=2)
        self.assertIn("volume_negative", e["classification"]["anomaly_counts"])

    def test_time_checked_before_prices(self):
        def mutate(rows):
            rows[5] = dict(rows[5], time="x", open="abc")
            return rows
        self.check(first_page_only(mutate), "time_not_integer", "campos_ausentes_o_incorrectos", row=5)

    def test_all_anomalies_counted_not_only_first(self):
        def mutate(rows):
            rows[1] = dict(rows[1], high="1.0")
            rows[6] = dict(rows[6], low="200.0")
            rows[9] = dict(rows[9], baseVol="-2")
            return rows
        e = self.check(first_page_only(mutate), "high_below_open_close_low", "inconsistencias_ohlc", row=1)
        counts = e["classification"]["anomaly_counts_by_category"]
        # high=1.0 also leaves low above high, and low=200 also leaves high below low: 2 + 2.
        self.assertEqual(e["classification"]["anomaly_counts"]["high_below_open_close_low"], 2)
        self.assertEqual(e["classification"]["anomaly_counts"]["low_above_open_close_high"], 2)
        self.assertEqual(counts["inconsistencias_ohlc"], 4)
        self.assertEqual(counts["volumen_invalido"], 1)

    def test_unsuccessful_payload(self):
        def fake(url, params=None, timeout=None):
            return FakeResponse({"code": 10001, "msg": "error simulado", "data": None})
        entry, ok = diagnose_one(fake)
        self.assertTrue(ok)
        self.assertEqual(entry["classification"]["first_service_failure"]["check"], "page_payload_invalid")
        self.assertEqual(entry["classification"]["predicted_service_error"], diag.UNSUCCESSFUL)
        self.assertEqual(entry["service_outcome"]["error"], diag.UNSUCCESSFUL)

    def test_data_not_a_list(self):
        def fake(url, params=None, timeout=None):
            return FakeResponse({"code": 0, "data": {"rows": []}})
        entry, ok = diagnose_one(fake)
        self.assertTrue(ok)
        self.assertEqual(entry["service_outcome"]["error"], diag.INVALID_CANDLE_PAYLOAD)
        self.assertEqual(entry["classification"]["predicted_service_error"], diag.INVALID_CANDLE_PAYLOAD)


class RowOrderIsDescriptive(unittest.TestCase):
    """The service sorts each page: the original row order alone never causes a rejection."""

    def run_order(self, order):
        entry, ok = diagnose_one(FakeBitunix(order=order), symbol="BTCUSDT", interval="6h")
        self.assertTrue(ok)
        self.assertTrue(entry["service_outcome"]["ok"])
        c = entry["classification"]
        self.assertEqual(c["anomaly_counts"], {})
        self.assertIsNone(c["first_service_failure"])
        self.assertEqual(c["predicted_service_outcome"], "ok")
        return c

    def test_ascending_page(self):
        c = self.run_order("asc")
        # 1001 rows = 5 pages of 200 + a last page with a single row.
        self.assertEqual(c["raw_order_per_page"], ["ascendente"] * 5 + ["un_solo_timestamp"])

    def test_descending_page(self):
        c = self.run_order("desc")
        # 1001 rows = 5 pages of 200 + a last page with a single row.
        self.assertEqual(c["raw_order_per_page"], ["descendente"] * 5 + ["un_solo_timestamp"])

    def test_mixed_page(self):
        c = self.run_order("mixed")
        # 1001 rows = 5 pages of 200 + a last page with a single row.
        self.assertEqual(c["raw_order_per_page"], ["mixto"] * 5 + ["un_solo_timestamp"])

    def test_consecutive_pages_without_overlap(self):
        c = self.run_order("desc")
        self.assertEqual(c["relation_to_previous_pages"], ["primera"] + ["anterior_sin_solape"] * 5)
        self.assertEqual(c["step_histogram_ms"], {str(STEP["6h"]): 1000})


# A fixed historical instant exactly on a daily (and 6h) UTC boundary: 2026-01-10T00:00:00Z.
BOUNDARY = 1768003200000


class FreshnessAndReplay(unittest.TestCase):
    """closed_only=True filter and the service's staleness control, at a shared reference instant."""

    def run_fake(self, fake, interval="1d", symbol="BTCUSDT"):
        entry, ok = diagnose_one(fake, symbol=symbol, interval=interval)
        return entry, ok, entry.get("classification", {}).get("freshness")

    def test_valid_complete_and_fresh(self):
        fake = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000)  # 05:00 UTC
        entry, ok, f = self.run_fake(fake)
        self.assertTrue(ok)
        self.assertTrue(entry["service_outcome"]["ok"])
        self.assertEqual(entry["classification"]["predicted_service_error"], diag.OK)
        self.assertEqual(f["expected_latest_open_ms"], BOUNDARY - STEP["1d"])
        self.assertEqual(f["last_closed_received_ms"], BOUNDARY - STEP["1d"])
        self.assertEqual(f["difference_ms"], 0)
        self.assertFalse(f["is_stale"])

    def test_valid_complete_but_stale(self):
        # Newest row 3 windows behind the forming candle = 2 windows behind the last one that must be closed.
        fake = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000, lag_windows=3)
        entry, ok, f = self.run_fake(fake)
        self.assertTrue(ok)  # the replay reproduces the rejection exactly
        self.assertEqual(entry["service_outcome"]["error"], diag.STALE)
        self.assertEqual(entry["classification"]["predicted_service_error"], diag.STALE)
        self.assertEqual(entry["classification"]["predicted_service_outcome"], "stale")
        self.assertEqual(f["difference_ms"], 2 * STEP["1d"])
        self.assertEqual(f["difference_windows"], 2)
        self.assertTrue(f["is_stale"])
        self.assertEqual(entry["classification"]["anomaly_counts"], {})  # stale is not a gap

    def test_last_candle_still_open_is_filtered(self):
        fake = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000, include_forming=True)
        entry, ok, f = self.run_fake(fake)
        self.assertTrue(ok)
        self.assertTrue(entry["service_outcome"]["ok"])
        self.assertEqual(f["last_received_utc"], diag.utc(BOUNDARY))           # forming candle received...
        self.assertEqual(f["open_rows_excluded"], 1)                          # ...and filtered out
        self.assertEqual(f["last_closed_received_utc"], diag.utc(BOUNDARY - STEP["1d"]))
        self.assertEqual(entry["service_outcome"]["returned"], 1000)

    def test_no_open_candle_returned(self):
        fake = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000, include_forming=False)
        entry, ok, f = self.run_fake(fake)
        self.assertTrue(ok)
        self.assertTrue(entry["service_outcome"]["ok"])
        self.assertEqual(f["open_rows_excluded"], 0)
        self.assertEqual(f["difference_ms"], 0)

    def test_no_closed_candles(self):
        # Bitunix answers with only the still-open candle: nothing is closed.
        fake = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000)

        def only_forming(rows, params):
            return rows[:1]
        fake.mutations[("BTCUSDT", "1d")] = only_forming
        entry, ok, f = self.run_fake(fake)
        self.assertTrue(ok)
        self.assertEqual(entry["service_outcome"]["error"], diag.STALE)
        self.assertEqual(entry["classification"]["predicted_service_error"], diag.STALE)
        self.assertEqual(f["closed_rows"], 0)
        self.assertIsNone(f["last_closed_received_ms"])
        self.assertIsNone(f["difference_ms"])
        self.assertTrue(f["is_stale"])

    def test_stale_differs_from_gap(self):
        # lag_windows=1 would still be fresh (newest = last window that must be closed); 2 is one behind.
        stale = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000, lag_windows=2)
        gap = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000)

        def hole(rows, params):
            if "endTime" not in params:
                del rows[10]
                rows.append(dict(rows[-1], time=rows[-1]["time"] - STEP["1d"]))
            return rows
        gap.mutations[("BTCUSDT", "1d")] = hole
        e_stale, ok1, f_stale = self.run_fake(stale)
        e_gap, ok2, f_gap = self.run_fake(gap)
        self.assertTrue(ok1 and ok2)
        self.assertEqual(e_stale["service_outcome"]["error"], diag.STALE)
        self.assertEqual(e_gap["service_outcome"]["error"], diag.GAP)
        self.assertNotIn("interval_gap", e_stale["classification"]["anomaly_counts"])
        self.assertEqual(e_gap["classification"]["anomaly_counts"]["interval_gap"], 1)
        self.assertTrue(f_stale["is_stale"])
        self.assertFalse(f_gap["is_stale"])  # the gap series is fresh: the service fails on the gap first

    def test_gap_and_stale_together_gap_wins(self):
        # The service checks spacing (on every row) BEFORE the closed-candle freshness control.
        fake = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000, lag_windows=4)

        def hole(rows, params):
            if "endTime" not in params:
                del rows[10]
                rows.append(dict(rows[-1], time=rows[-1]["time"] - STEP["1d"]))
            return rows
        fake.mutations[("BTCUSDT", "1d")] = hole
        entry, ok, f = self.run_fake(fake)
        self.assertTrue(ok)
        self.assertTrue(f["is_stale"])                                      # stale too...
        self.assertEqual(entry["service_outcome"]["error"], diag.GAP)       # ...but the service fails on the gap
        self.assertEqual(entry["classification"]["predicted_service_error"], diag.GAP)

    def test_unreproducible_service_exception_is_mismatch(self):
        # HTTP 500 -> the service raises "Bitunix rejected or failed ...": not reproducible from a body.
        fake = FakeBitunix(now_ms=BOUNDARY + 5 * 3_600_000, status=500)
        entry, ok, _ = self.run_fake(fake)
        self.assertFalse(ok)
        self.assertEqual(entry["diagnostic_status"], "reproduccion_no_coincide")
        self.assertIn("rejected or failed", entry["service_outcome"]["error"])
        self.assertIsNone(entry["classification"]["predicted_service_error"])
        self.assertEqual(entry["classification"]["predicted_service_outcome"], "no_reproducible")

    def test_unknown_error_never_counts_as_match(self):
        outcome = {"ok": False, "error": "algo inesperado"}
        for predicted in (diag.OK, diag.GAP, diag.STALE, diag.MALFORMED, None):
            self.assertFalse(diag.consistent(outcome, {"predicted_service_error": predicted}), predicted)
        self.assertFalse(diag.consistent({"ok": True}, {"predicted_service_error": diag.STALE}))
        self.assertTrue(diag.consistent({"ok": False, "error": diag.STALE}, {"predicted_service_error": diag.STALE}))

    def test_same_reference_clock_for_service_and_replay(self):
        # Exactly on the boundary: the candle opened one day earlier closes at this very instant.
        fake = FakeBitunix(now_ms=BOUNDARY)
        entry, ok, f = self.run_fake(fake)
        self.assertTrue(ok)
        self.assertTrue(entry["service_outcome"]["ok"])
        reads = entry["service_outcome"]["service_clock_reads"]
        self.assertGreaterEqual(len(reads), 1)
        self.assertEqual(set(reads), {BOUNDARY})                       # the service read the reference...
        self.assertEqual(f["reference_now_ms"], BOUNDARY)               # ...and the replay used the same one
        self.assertEqual(entry["reference_now_ms"], BOUNDARY)
        self.assertEqual(f["last_closed_received_ms"], BOUNDARY - STEP["1d"])
        # A different clock in the replay changes the verdict: the comparison is instant-sensitive.
        # +1 day: the candle that was forming at BOUNDARY is now exactly the last one that must be closed -> ok.
        one_day = diag.classify(entry["raw_calls"], "1d", BOUNDARY + STEP["1d"])
        self.assertEqual(one_day["predicted_service_error"], diag.OK)
        # +2 days: that candle is one window behind -> stale.
        two_days = diag.classify(entry["raw_calls"], "1d", BOUNDARY + 2 * STEP["1d"])
        self.assertEqual(two_days["predicted_service_error"], diag.STALE)
        self.assertEqual(two_days["freshness"]["difference_ms"], STEP["1d"])


class RecorderTransparency(unittest.TestCase):

    def test_recorder_returns_original_response_unchanged(self):
        sentinel = FakeResponse({"code": 0, "data": []})
        rec = diag.Recorder(lambda url, **kw: sentinel)
        self.assertIs(rec("https://x/kline", params={"a": 1}, timeout=1), sentinel)
        self.assertEqual(rec.calls[0]["body_text"], sentinel.text)

    def test_service_result_identical_with_and_without_recorder(self):
        fake = FakeBitunix()
        with mock.patch.object(diag.bitunix_module.requests, "get", fake):
            plain = diag.BitunixMarketService("BTCUSDT").get_candles("6h", 1000, closed_only=True, include_metadata=True)
            rec = diag.Recorder(diag.bitunix_module.requests.get)
            with mock.patch.object(diag.bitunix_module.requests, "get", rec):
                recorded = diag.BitunixMarketService("BTCUSDT").get_candles("6h", 1000, closed_only=True,
                                                                           include_metadata=True)
        self.assertEqual(plain["candles"], recorded["candles"])
        self.assertEqual(len(rec.calls), 6)

    def test_sha256_over_original_bytes_not_reencoded_text(self):
        # UTF-16 body: the original bytes differ from the UTF-8 re-encoding of the decoded text.
        fake = FakeBitunix(encoding="utf-16")
        entry, ok = diagnose_one(fake, symbol="BTCUSDT", interval="1d")
        self.assertTrue(ok)
        self.assertTrue(entry["service_outcome"]["ok"])
        call = entry["raw_calls"][0]
        raw = base64.b64decode(call["body_content_base64"])
        self.assertTrue(raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"))
        self.assertEqual(call["body_content_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(call["body_content_sha256"], call["body_text_sha256_utf8"])
        self.assertEqual(call["encoding"], "utf-16")
        self.assertEqual(entry["classification"]["predicted_service_outcome"], "ok")

    def test_recorder_preserves_response_content(self):
        sentinel = FakeResponse({"code": 0, "data": [1, 2]})
        before = (sentinel.content, sentinel.text)
        rec = diag.Recorder(lambda url, **kw: sentinel)
        got = rec("https://x/kline", params={}, timeout=1)
        self.assertIs(got, sentinel)
        self.assertEqual((got.content, got.text), before)
        self.assertEqual(got.json(), {"code": 0, "data": [1, 2]})

    def test_requests_get_restored_after_capture(self):
        fake = FakeBitunix()
        with mock.patch.object(diag.bitunix_module.requests, "get", fake):
            diag.capture("BTCUSDT", "1d", fake.now_ms)
            self.assertIs(diag.bitunix_module.requests.get, fake)


if __name__ == "__main__":
    unittest.main()
