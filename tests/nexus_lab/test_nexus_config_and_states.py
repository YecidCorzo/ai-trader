import os
import unittest
from pathlib import Path

from nexus.config import DEFAULT_DB_PATH, NexusConfig, ai_trader_db_path, parse_enabled
from nexus.domain.models import ExperimentDesign
from nexus.domain.states import (
    ALLOWED_TRANSITIONS, HUMAN_ONLY_TARGETS, ActorType, ExperimentStatus as S, check_transition,
)
from nexus.errors import InvalidTransitionError, NexusConfigError
from tests.nexus_lab.helpers import design_dict


class ConfigTests(unittest.TestCase):
    def test_disabled_by_default(self):
        config = NexusConfig.from_env({})
        self.assertFalse(config.enabled)
        self.assertEqual(config.db_path, DEFAULT_DB_PATH)

    def test_strict_boolean_parsing(self):
        for raw in ("true", "TRUE", "1", "yes", "on"):
            self.assertTrue(parse_enabled(raw))
        for raw in (None, "", "false", "0", "no", "off"):
            self.assertFalse(parse_enabled(raw))
        for raw in ("ture", "enabled", "2"):
            with self.assertRaises(NexusConfigError):
                parse_enabled(raw)

    def test_refuses_the_ai_trader_database(self):
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env({"NEXUS_DB_PATH": str(ai_trader_db_path({}))})
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env({"AI_TRADER_DB_PATH": "/tmp/x/shared.sqlite3",
                                  "NEXUS_DB_PATH": "/tmp/x/../x/shared.sqlite3"})
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env({"NEXUS_DB_PATH": "/tmp/other/ai_trader.sqlite3"})
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env({"NEXUS_DB_PATH": ":memory:"})

    def test_mirror_of_ai_trader_path_matches_the_real_resolver(self):
        from infrastructure.database import resolve_database_path
        saved = os.environ.pop("AI_TRADER_DB_PATH", None)
        try:
            self.assertEqual(ai_trader_db_path({}).resolve(), resolve_database_path().resolve())
            os.environ["AI_TRADER_DB_PATH"] = "/tmp/elsewhere/trader.sqlite3"
            self.assertEqual(ai_trader_db_path(os.environ), resolve_database_path())
        finally:
            os.environ.pop("AI_TRADER_DB_PATH", None)
            if saved is not None:
                os.environ["AI_TRADER_DB_PATH"] = saved

    def test_default_path_is_separate_and_gitignored(self):
        self.assertNotEqual(DEFAULT_DB_PATH.resolve(), ai_trader_db_path({}).resolve())
        gitignore = (Path(__file__).resolve().parents[2] / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("data/", gitignore)
        self.assertIn("*.sqlite3", gitignore)


class StateMachineTests(unittest.TestCase):
    def test_every_state_has_rules_and_rejected_is_terminal(self):
        self.assertEqual(set(ALLOWED_TRANSITIONS), set(S))
        self.assertEqual(ALLOWED_TRANSITIONS[S.REJECTED], frozenset())

    def test_cannot_skip_the_protocol(self):
        for target in (S.RUNNING, S.VALIDATED_RESEARCH, S.PAPER_CANDIDATE):
            with self.assertRaises(InvalidTransitionError):
                check_transition(S.PROPOSED, target, ActorType.HUMAN, "ok")
        with self.assertRaises(InvalidTransitionError):
            check_transition(S.RUNNING, S.VALIDATED_RESEARCH, ActorType.HUMAN, "ok")

    def test_approvals_are_human_only_and_need_a_reference(self):
        sources = {S.APPROVED_FOR_EXPERIMENT: S.PROPOSED, S.VALIDATED_RESEARCH: S.VALIDATION_PENDING,
                   S.PAPER_CANDIDATE: S.VALIDATED_RESEARCH}
        self.assertEqual(set(sources), set(HUMAN_ONLY_TARGETS))
        for target, source in sources.items():
            for actor in (ActorType.AGENT, ActorType.SYSTEM):
                with self.assertRaises(InvalidTransitionError):
                    check_transition(source, target, actor, "ref")
            with self.assertRaises(InvalidTransitionError):
                check_transition(source, target, ActorType.HUMAN, "  ")
            check_transition(source, target, ActorType.HUMAN, "acta 2026-12-12")

    def test_system_may_reject(self):
        check_transition(S.RUNNING, S.REJECTED, ActorType.SYSTEM, None)


class DesignModelTests(unittest.TestCase):
    def test_requires_question_and_hypothesis(self):
        with self.assertRaises(ValueError):
            ExperimentDesign.from_dict(design_dict(hypothesis=" "))
        with self.assertRaises(ValueError):
            ExperimentDesign.from_dict(design_dict(research_question=""))

    def test_rejects_unknown_fields_and_bad_types(self):
        with self.assertRaises(ValueError):
            ExperimentDesign.from_dict(design_dict(surprise=1))
        with self.assertRaises(ValueError):
            ExperimentDesign.from_dict(design_dict(seeds=[1.5]))
        with self.assertRaises(ValueError):
            ExperimentDesign.from_dict(design_dict(holdout_end=None))

    def test_nx_0001_specification_is_valid(self):
        import json
        spec = json.loads((Path(__file__).resolve().parents[2] / "docs" / "nexus" / "experiments"
                           / "NX-0001.json").read_text(encoding="utf-8"))
        design = ExperimentDesign.from_dict(spec["design"])
        self.assertEqual(spec["experiment_id"], "NX-0001")
        self.assertEqual((design.holdout_start, design.holdout_end), ("2025-06-01", "2026-11-30"))
        self.assertGreaterEqual(len(design.seeds), 10)
        self.assertEqual(design.parameters["n_states_grid"], [2, 3, 4])
        self.assertIn("Brier score", design.config["metrics"])
        self.assertFalse(design.results)


if __name__ == "__main__":
    unittest.main()
