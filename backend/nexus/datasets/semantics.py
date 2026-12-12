"""Semantic validation: a manifest and its object must describe the same data.

Structural checks (hashes, sizes, field presence) are not enough: an edited
manifest could otherwise attach a false identity, period or quality report
to real data. These checks bind the manifest to the object itself:

* the dataset identity is stored *inside* the hashed content (header line),
  so it cannot be changed without changing ``content_sha256``;
* every record must have the exact structure of its kind (kline or funding)
  and fall inside the declared period, with ``period_start <= period_end``;
* for research datasets the quality report is **recomputed from the records**
  and must be identical to the one in the manifest;
* for diagnostics the quality report must be structurally valid;
* provenance must have the expected structure (endpoint, read time and, for
  archives, URL + verified SHA-256 of each archive).

Provenance of an *unregistered* orphan remains a claim that is only validated
structurally: nothing outside the manifest anchors it. Once registered, the
manifest is anchored by ``manifest_sha256`` in the database.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from ..normalization.candles import check_period, interval_ms, quality_report
from .records import DAY_MS, KLINE_FIELDS, funding_quality_report, record_to_candle

HEADER_KEY = "nexus_header"
CONTENT_FORMAT = "nexus-snapshot-content-v1"
FUNDING_FIELDS = ("funding_time_ms", "rate")
_INT_FIELDS = ("open_time_ms", "close_time_ms", "trades")
_HEX = frozenset("0123456789abcdef")


def header_record(kind: str, dataset: dict) -> dict:
    return {HEADER_KEY: {"format": CONTENT_FORMAT, "kind": kind, "dataset": dataset}}


def _day_ms(text: str) -> int:
    day = date.fromisoformat(text)
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)


def expected_quality(dataset: dict, records: list) -> dict:
    """The quality report NEXUS computes for these records and this dataset."""
    start_ms, end_ms = _day_ms(dataset["period_start"]), _day_ms(dataset["period_end"]) + DAY_MS
    if dataset["interval"] == "funding":
        return funding_quality_report(records, period_start_ms=start_ms, period_end_ms=end_ms)
    candles = [record_to_candle(r, venue=dataset["venue"], instrument_type=dataset["instrument_type"],
                                symbol=dataset["symbol"], interval=dataset["interval"]) for r in records]
    # A research dataset only contains closed candles; "now" is the end of the period.
    report = quality_report(candles, interval=dataset["interval"], now_ms=end_ms)
    return check_period(report, period_start_ms=start_ms, period_end_ms=end_ms, interval=dataset["interval"])


def _record_problems(dataset: dict, records: list) -> list[str]:
    funding = dataset.get("interval") == "funding"
    fields = FUNDING_FIELDS if funding else KLINE_FIELDS
    time_key = "funding_time_ms" if funding else "open_time_ms"
    try:
        start_ms, end_ms = _day_ms(dataset["period_start"]), _day_ms(dataset["period_end"]) + DAY_MS
    except (KeyError, TypeError, ValueError):
        return ["el dataset no declara un periodo ISO válido"]
    if start_ms >= end_ms:
        return ["periodo inválido: period_start es posterior a period_end"]
    if not funding:
        try:
            interval_ms(dataset.get("interval"))
        except ValueError:
            return ["intervalo no soportado en el dataset"]
    for index, record in enumerate(records):
        if not isinstance(record, dict) or set(record) != set(fields):
            return [f"registro {index}: estructura distinta de la esperada ({'funding' if funding else 'vela'})"]
        for key in fields:
            value = record[key]
            expected_int = key in _INT_FIELDS or key == "funding_time_ms"
            if expected_int and (not isinstance(value, int) or isinstance(value, bool)):
                return [f"registro {index}: {key} no es entero"]
            if not expected_int and not isinstance(value, str):
                return [f"registro {index}: {key} no es texto decimal"]
        if not start_ms <= record[time_key] < end_ms:
            return [f"registro {index}: fuera del periodo declarado"]
    return []


def _quality_structure_problems(quality, row_count) -> list[str]:
    if not isinstance(quality, dict) or not isinstance(quality.get("ok"), bool):
        return ["quality ausente o sin campo ok booleano"]
    problems = []
    if quality.get("rows") != row_count:
        problems.append("quality.rows distinto de row_count")
    issues = quality.get("issues", [])
    if not isinstance(issues, list) or not all(isinstance(i, dict) and isinstance(i.get("issue"), str)
                                               for i in issues):
        problems.append("quality.issues con estructura inválida")
    for key, value in quality.items():
        if key in {"ok", "empty", "repaired", "period_complete"}:
            if not isinstance(value, bool):
                problems.append(f"quality.{key} no es booleano")
        elif key in {"rows", "duplicates", "gaps", "missing_candles", "out_of_order", "misaligned", "forming",
                     "invalid_values", "interval_mismatch", "missing_days", "outside_period", "expected_rows"}:
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                problems.append(f"quality.{key} no es un entero no negativo")
    return problems


def _provenance_problems(provenance) -> list[str]:
    if not isinstance(provenance, dict) or not provenance:
        return ["provenance ausente o con estructura inválida"]
    problems = []
    if not isinstance(provenance.get("endpoint"), str) or not provenance["endpoint"].startswith("https://"):
        problems.append("provenance.endpoint ausente o no https")
    try:
        datetime.fromisoformat(str(provenance.get("retrieved_at", "")).replace("Z", "+00:00"))
    except ValueError:
        problems.append("provenance.retrieved_at no es una fecha ISO")
    if "archives" in provenance:
        archives = provenance["archives"]
        if not isinstance(archives, list) or not archives:
            problems.append("provenance.archives vacío o inválido")
        else:
            for archive in archives:
                if not (isinstance(archive, dict) and isinstance(archive.get("url"), str)
                        and archive["url"].startswith("https://")
                        and isinstance(archive.get("archive_sha256"), str)
                        and len(archive["archive_sha256"]) == 64 and set(archive["archive_sha256"]) <= _HEX
                        and archive.get("checksum_verified") is True):
                    problems.append("provenance.archives con una entrada inválida")
                    break
    return problems


def semantic_problems(kind: str, manifest: dict, header: dict | None, records: list) -> list[str]:
    """Problems that make the manifest disagree with the object it describes."""
    if not isinstance(header, dict) or set(header) != {"format", "kind", "dataset"} \
            or header.get("format") != CONTENT_FORMAT:
        return ["el contenido no tiene una cabecera NEXUS válida"]
    problems = []
    if header.get("kind") != kind:
        problems.append("la cabecera del contenido es de otro tipo de almacén")
    dataset = manifest.get("dataset")
    if header.get("dataset") != dataset:
        problems.append("la identidad del dataset en el manifiesto no coincide con la del contenido")
    if not isinstance(dataset, dict):
        return problems + ["dataset ausente"]
    problems += _record_problems(dataset, records)
    problems += _provenance_problems(manifest.get("provenance"))
    quality = manifest.get("quality")
    problems += _quality_structure_problems(quality, len(records))
    if kind == "dataset" and not problems:
        try:
            recomputed = expected_quality(dataset, records)
        except (KeyError, TypeError, ValueError) as error:
            problems.append(f"no se pudo recalcular la calidad: {error}")
        else:
            if recomputed != quality:
                problems.append("quality del manifiesto distinto del recalculado a partir de los registros")
            if recomputed.get("ok") is not True:
                problems.append("los registros no superan la calidad exigida a un dataset")
    return problems
