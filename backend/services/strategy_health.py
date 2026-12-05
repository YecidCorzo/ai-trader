"""Beginner-facing "strategy health" view of the trend long/short v1 forward PAPER record.

It only reads the degradation monitor that ``trend_forward_record.build_report``
already computes with the pre-declared thresholds in ``DEGRADATION_RULES``.
Nothing here changes rules, parameters, thresholds or exposure, and nothing
opens or closes trades. The result is a recommendation to read, not an action.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import threading

from services.strategy_journal import DEGRADATION_RULES

# Pre-registered minimum forward PAPER periods: v1 (#147) and the planned learned layer (#172).
FORWARD_MILESTONES = [
    {"days": 90, "label": "Evaluación de la regla v1 (mínimo pre-registrado)"},
    {"days": 180, "label": "Primera evaluación de la parte que aprende (#172)"},
]

LEVELS = {
    "EARLY": {
        "light": "grey", "label": "Aún pocos datos",
        "headline": "Todavía es pronto para juzgar la estrategia.",
        "demo": "Sigue la regla como siempre. Con tan pocos días, ni las ganancias ni las pérdidas dicen mucho.",
    },
    "OK": {
        "light": "green", "label": "Sana",
        "headline": "La estrategia se comporta dentro de lo esperado.",
        "demo": "Sigue la regla como siempre, con el tamaño normal.",
    },
    "WARN": {
        "light": "yellow", "label": "Atención",
        "headline": "Va algo peor de lo normal, pero todavía dentro de lo que puede pasar por mala suerte.",
        "demo": "Sigue la regla con el tamaño normal, pero mírala con más atención estos días. No cambies nada por tu cuenta.",
    },
    "REDUCE": {
        "light": "orange", "label": "Reducir",
        "headline": "Va bastante peor de lo que mostró en el pasado.",
        "demo": "En tu cuenta demo, la recomendación es usar la mitad del tamaño habitual hasta que vuelva a la normalidad.",
    },
    "HALT": {
        "light": "red", "label": "Parar",
        "headline": "Va mucho peor que en toda su historia. Puede que la ventaja haya desaparecido.",
        "demo": "En tu cuenta demo, la recomendación es no abrir operaciones nuevas con esta regla hasta revisarla.",
    },
}

LEARN = [
    {"title": "¿Qué es este semáforo?",
     "text": "Cada día se compara cómo le va a la estrategia ahora (en PAPER, desde el 1 de diciembre de 2026) "
             "con cómo le fue en sus seis años de historia. Si lo de ahora se aleja demasiado de lo normal, "
             "el semáforo cambia de color. Los límites se fijaron antes de empezar y no se tocan."},
    {"title": "¿Por qué una estrategia puede dejar de funcionar?",
     "text": "Cuando algo da dinero en los mercados, otros lo descubren y lo copian, y la ventaja se reparte "
             "hasta desaparecer. También cambia el propio mercado. Por eso no basta con que funcionara en el pasado: "
             "hay que vigilar que siga funcionando."},
    {"title": "¿Qué es la «caída máxima»?",
     "text": "Es lo máximo que ha bajado la cuenta desde su punto más alto. Si la caída de ahora supera la peor "
             "caída de toda la historia, el semáforo pasa a naranja; si la supera en un 50 %, a rojo."},
    {"title": "¿Qué es la «banda normal»?",
     "text": "Es el rango de resultados que sería normal después de tantos días, viendo lo que la estrategia "
             "suele ganar y cuánto se mueve. Estar por debajo de la banda durante un tiempo es una señal de alarma; "
             "un día malo, no."},
    {"title": "¿Por qué hacen falta 30 días?",
     "text": "Con pocos días, el resultado es casi todo suerte. La prueba estadística (la «puntuación z») solo se "
             "aplica a partir de 30 días; antes, el semáforo vigila únicamente la caída máxima."},
]


def _pct(value) -> str | None:
    return None if value is None else str(Decimal(value))


def health_from_report(report: dict) -> dict:
    """Turn a forward record report into the dashboard payload (pure, no I/O)."""
    base = {
        "config_id": report.get("config_id"), "mode": "paper",
        "data_through_close_of": report.get("data_through_close_of"),
        "forward_start": report.get("forward_start"),
        "record_status": report.get("status"),
        "learn": LEARN,
        "milestones": FORWARD_MILESTONES,
        "note": "Solo una recomendación para leer. No abre ni cierra operaciones y no cambia la regla.",
    }
    forward, degradation = report.get("forward"), report.get("degradation")
    if not forward or not degradation:
        level = LEVELS["EARLY"]
        return {**base, "level": "EARLY", "light": level["light"], "label": level["label"],
                "headline": "El registro PAPER todavía no tiene días cerrados.",
                "demo_advice": level["demo"], "forward": None, "band": None, "reasons": []}

    minimum = DEGRADATION_RULES["minimum_days_for_z_score"]
    days = int(degradation["live_days"])
    status = degradation["status"]
    level_key = "EARLY" if status == "OK" and degradation.get("z_score") is None else status
    level = LEVELS[level_key]

    band = None
    stats = report.get("reference_daily")
    if stats and days > 0:
        mean, std = Decimal(stats["mean"]), Decimal(stats["std"])
        center = mean * days
        spread = 2 * std * Decimal(days).sqrt()
        band = {"low": str(center - spread), "expected": str(center), "high": str(center + spread),
                "sigmas": 2,
                "note": "Rango aproximado de resultados normales tras estos días (±2 desviaciones)."}

    reference_dd = Decimal(degradation["reference_max_drawdown"])
    return {
        **base,
        "level": level_key, "status": status, "light": level["light"], "label": level["label"],
        "headline": level["headline"], "demo_advice": level["demo"],
        "recommended_exposure": degradation["recommended_exposure"],
        "reasons": degradation["reasons"],
        "forward": {
            "days": days, "net_return": _pct(forward["net_return"]),
            "max_drawdown": _pct(degradation["live_max_drawdown"]),
            "reference_max_drawdown": str(reference_dd),
            "reduce_drawdown": str(reference_dd * DEGRADATION_RULES["reduce_drawdown_multiple"]),
            "halt_drawdown": str(reference_dd * DEGRADATION_RULES["halt_drawdown_multiple"]),
            "trades": forward.get("trades"),
        },
        "z_score": degradation.get("z_score"),
        "z_minimum_days": minimum, "days_until_z": max(0, minimum - days),
        "band": band,
    }


class DailyCache:
    """Builds the forward report at most once per UTC day; concurrent callers wait for one build."""


    def __init__(self, builder, clock=None, keep=lambda value: True):
        self._builder = builder
        self._keep = keep
        self._clock = clock or (lambda: datetime.now(timezone.utc).date())
        self._lock = threading.Lock()
        self._day: date | None = None
        self._value = None

    def get(self):
        today = self._clock()
        with self._lock:
            if self._day == today:
                return self._value
            value = self._builder(today)
            if self._keep(value):  # a BLOCKED record is retried on the next call
                self._day, self._value = today, value
            return value
