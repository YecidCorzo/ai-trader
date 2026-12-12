"""Experiment life cycle of the NEXUS scientific protocol.

PROPOSED ──► APPROVED_FOR_EXPERIMENT ──► RUNNING ──► VALIDATION_PENDING ──► VALIDATED_RESEARCH ──► PAPER_CANDIDATE
    │                 │                    │                │                       │                     │
    └► NEEDS_MORE_DATA ◄────────────────────┴────────────────┘                       └──► DEGRADED ◄────────┘
any non-terminal state ──► REJECTED (terminal; never deleted)

Approval, validation and PAPER candidacy are *human* decisions: an agent or
the system can never take them. PAPER_CANDIDATE is only a label: NEXUS has no
code path to the PAPER engine or to any exchange.
"""
from __future__ import annotations

from enum import Enum

from ..errors import InvalidTransitionError


class ExperimentStatus(str, Enum):
    PROPOSED = "PROPOSED"
    APPROVED_FOR_EXPERIMENT = "APPROVED_FOR_EXPERIMENT"
    RUNNING = "RUNNING"
    REJECTED = "REJECTED"
    NEEDS_MORE_DATA = "NEEDS_MORE_DATA"
    VALIDATION_PENDING = "VALIDATION_PENDING"
    VALIDATED_RESEARCH = "VALIDATED_RESEARCH"
    PAPER_CANDIDATE = "PAPER_CANDIDATE"
    DEGRADED = "DEGRADED"


class ActorType(str, Enum):
    HUMAN = "human"      # the Product Owner / reviewers
    SYSTEM = "system"    # deterministic NEXUS code (e.g. validation engine)
    AGENT = "agent"      # research agents (Phase 7); never decide approvals


S = ExperimentStatus

ALLOWED_TRANSITIONS: dict[ExperimentStatus, frozenset] = {
    S.PROPOSED: frozenset({S.APPROVED_FOR_EXPERIMENT, S.NEEDS_MORE_DATA, S.REJECTED}),
    S.APPROVED_FOR_EXPERIMENT: frozenset({S.RUNNING, S.REJECTED}),
    S.RUNNING: frozenset({S.VALIDATION_PENDING, S.NEEDS_MORE_DATA, S.REJECTED}),
    S.NEEDS_MORE_DATA: frozenset({S.PROPOSED, S.REJECTED}),
    S.VALIDATION_PENDING: frozenset({S.VALIDATED_RESEARCH, S.NEEDS_MORE_DATA, S.REJECTED}),
    S.VALIDATED_RESEARCH: frozenset({S.PAPER_CANDIDATE, S.DEGRADED, S.REJECTED}),
    S.PAPER_CANDIDATE: frozenset({S.DEGRADED, S.REJECTED}),
    S.DEGRADED: frozenset({S.PROPOSED, S.REJECTED}),
    S.REJECTED: frozenset(),
}

# Transitions into these states need a human actor and an approval reference.
HUMAN_ONLY_TARGETS = frozenset({S.APPROVED_FOR_EXPERIMENT, S.VALIDATED_RESEARCH, S.PAPER_CANDIDATE})

# While in these states, and only if the experiment was never approved, the
# pre-registered design may still be revised (as a new version). Once approved
# it is frozen for good: a new design is a new experiment.
DESIGN_EDITABLE_STATES = frozenset({S.PROPOSED, S.NEEDS_MORE_DATA})

TERMINAL_STATES = frozenset({S.REJECTED})

# No results or metrics may be recorded in these states: an experiment produces
# results only once it is RUNNING (and in the states that follow it).
RESULTS_FORBIDDEN_STATES = frozenset({S.PROPOSED, S.APPROVED_FOR_EXPERIMENT, S.NEEDS_MORE_DATA})


def check_transition(current: ExperimentStatus, target: ExperimentStatus,
                     actor_type: ActorType, approval_reference: str | None) -> None:
    current, target, actor_type = S(current), S(target), ActorType(actor_type)
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransitionError(f"Transición no permitida: {current.value} → {target.value}")
    if target in HUMAN_ONLY_TARGETS:
        if actor_type is not ActorType.HUMAN:
            raise InvalidTransitionError(
                f"Solo una persona puede pasar un experimento a {target.value}"
            )
        if not (approval_reference or "").strip():
            raise InvalidTransitionError(
                f"Pasar a {target.value} exige una referencia de aprobación"
            )
