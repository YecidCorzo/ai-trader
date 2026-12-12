"""Record models of the Knowledge Core (pure dataclasses, no I/O)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

EXPERIMENT_ID = re.compile(r"^NX-\d{4}$")
DATASET_ID = re.compile(r"^DS-\d{4}$")
DATASET_REF = re.compile(r"^DS-\d{4}@[1-9]\d*$")  # research datasets only; DG-* can never be cited

# Fields fixed by the pre-registration. They may change only while the design
# is still editable (PROPOSED / NEEDS_MORE_DATA); afterwards they are frozen.
PREREGISTERED_FIELDS = (
    "research_question", "hypothesis", "rationale", "variables", "equations",
    "parameters", "config", "data_sources", "dataset_versions",
    "period_start", "period_end", "holdout_start", "holdout_end",
    "expected_outcome", "seeds",
)

# Fields that record what happened. They may be added in later versions.
OUTCOME_FIELDS = ("results", "metrics", "limitations", "refutation_attempts", "decision")


@dataclass(frozen=True)
class ExperimentDesign:
    """Everything a version of an experiment records (design + outcome)."""

    research_question: str
    hypothesis: str
    rationale: str = ""                    # mathematical foundation
    variables: list = field(default_factory=list)
    equations: list = field(default_factory=list)
    parameters: dict = field(default_factory=dict)
    config: dict = field(default_factory=dict)
    data_sources: list = field(default_factory=list)      # provenance descriptions
    dataset_versions: list = field(default_factory=list)  # e.g. ["DS-0001@1"]
    period_start: str | None = None
    period_end: str | None = None
    holdout_start: str | None = None       # sealed final hold-out (dates, UTC)
    holdout_end: str | None = None
    expected_outcome: str = ""
    seeds: list = field(default_factory=list)
    results: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    limitations: list = field(default_factory=list)
    refutation_attempts: list = field(default_factory=list)
    decision: str = ""

    def __post_init__(self):
        if not self.research_question.strip():
            raise ValueError("La pregunta de investigación es obligatoria")
        if not self.hypothesis.strip():
            raise ValueError("La hipótesis es obligatoria")
        for name in ("variables", "equations", "data_sources", "dataset_versions",
                     "seeds", "limitations", "refutation_attempts"):
            if not isinstance(getattr(self, name), list):
                raise ValueError(f"{name} debe ser una lista")
        for name in ("parameters", "config", "results", "metrics"):
            if not isinstance(getattr(self, name), dict):
                raise ValueError(f"{name} debe ser un objeto")
        for ref in self.dataset_versions:
            if not isinstance(ref, str) or not DATASET_REF.match(ref):
                raise ValueError(f"Referencia de dataset no válida: {ref!r} (forma DS-0000@1; DG-* no se puede citar)")
        for seed in self.seeds:
            if not isinstance(seed, int) or isinstance(seed, bool):
                raise ValueError("Las semillas deben ser enteros")
        if (self.holdout_start is None) != (self.holdout_end is None):
            raise ValueError("El hold-out necesita fecha de inicio y de fin")

    @classmethod
    def from_dict(cls, data: dict) -> "ExperimentDesign":
        known = set(cls.__dataclass_fields__)
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Campos desconocidos: {', '.join(sorted(unknown))}")
        return cls(**data)

    def to_dict(self) -> dict:
        return asdict(self)

    def preregistered(self) -> dict:
        data = self.to_dict()
        return {key: data[key] for key in PREREGISTERED_FIELDS}
