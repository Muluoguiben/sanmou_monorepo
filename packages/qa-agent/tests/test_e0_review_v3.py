from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


PACKAGE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("verify_e0_review_v3", PACKAGE / "scripts/verify_e0_review_v3.py")
verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verifier)


class E0ReviewV3Tests(unittest.TestCase):
    def test_current_explicit_freeze_is_offline_without_quality_promotion(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network forbidden")), patch(
                "socket.create_connection", side_effect=AssertionError("network forbidden")), patch(
                "qa_agent.chat.llm_client.build_llm_client", side_effect=AssertionError("provider forbidden")):
            report = verifier.verify()
        self.assertEqual(report["protocol"], "qa-e0-review-prep/v3")
        self.assertEqual(report["baseline"], "v6")
        self.assertEqual(report["provider_calls"], 0)
        self.assertEqual(report["human_reviewed_labels"], 0)
        self.assertFalse(report["human_gold"])
        self.assertFalse(report["independent_holdout"])
        self.assertIsNone(report["quality_threshold"])
        self.assertEqual(report["v6"]["counts"], dict(queries=12, scoring_cases=8, assessment_cases=6, multiturn_cases=9, season_cases=8))
        self.assertEqual(report["execution_authority"], "none")

    def test_snapshot_preserves_the_pinned_knowledge_and_production_source(self):
        baseline = verifier.v2._json(verifier.CASES.with_name("freeze.json"))
        self.assertEqual(verifier.build_baseline(baseline["baseline_commit"]), baseline)
        with self.assertRaisesRegex(ValueError, "source commit"):
            verifier.build_baseline("HEAD")

    def test_inherited_labels_cannot_change(self):
        original = verifier.v2._json
        def altered(path):
            result = original(path)
            if path == verifier.CASES:
                result["queries"][0]["query"] += "?"
            return result
        with patch.object(verifier.v2, "_json", side_effect=altered):
            with self.assertRaisesRegex(ValueError, "preserve all v5 cases"):
                verifier.build_verification_report()

    def test_manifest_cannot_promote_gold_or_replace_the_source_binding(self):
        expected = verifier.v2._json(verifier.FREEZE)
        original = verifier.v2._json
        for field, value in [("human_gold", True), ("independent_holdout", True),
                             ("quality_threshold", 0.9), ("source_manifest", {})]:
            altered = copy.deepcopy(expected)
            altered[field] = value
            def read(path):
                return altered if path == verifier.FREEZE else original(path)
            with self.subTest(field=field), patch.object(verifier.v2, "_json", side_effect=read), self.assertRaisesRegex(ValueError, "manifest mismatch"):
                verifier.verify()

    def test_exact_current_production_drift_still_fails(self):
        with patch("qa_agent.quality_eval.runner.snapshot", return_value={"digest": "changed"}):
            with self.assertRaisesRegex(ValueError, "source drift"):
                verifier.verify()


if __name__ == "__main__":
    unittest.main()
