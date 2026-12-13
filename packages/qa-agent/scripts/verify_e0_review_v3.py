"""Offline v6 KB baseline and E0 v3 verification. No files are written.

For a reviewed source commit, reproduce v6/freeze.json on stdout with
--baseline-snapshot COMMIT, then e0_review_prep_v3/freeze.json with
--review-snapshot after accepting the v6 freeze. With no argument both
manifests must already exist and pass verification.
"""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import re

from qa_agent.quality_eval import claim_spans, runner
from qa_agent.quality_eval.scoring import digest, snapshot

SCRIPT = Path(__file__).resolve()
PACKAGE = SCRIPT.parents[1]
FIXTURES = PACKAGE / "tests/fixtures/quality_eval"
FREEZE = FIXTURES / "e0_review_prep_v3/freeze.json"
CASES = FIXTURES / "v6/cases.json"

# Keep v2 (including its old drift checks) and its fixtures byte-for-byte.
_spec = importlib.util.spec_from_file_location("e0_v2_reference", SCRIPT.with_name("verify_e0_review_v2.py"))
v2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v2)


def build_baseline(commit: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("invalid source commit binding")
    kb, production = runner.source_snapshots(PACKAGE)
    return {"kb": kb, "production": production,
            "cases_sha256": digest(CASES.read_text(encoding="utf-8-sig")), "baseline_commit": commit}


def _inputs() -> list[Path]:
    return [*v2._inputs(), v2.FREEZE, SCRIPT, CASES, CASES.with_name("freeze.json")]


def build_verification_report() -> dict:
    legacy = v2._legacy_module()
    paths = _inputs()
    for path in paths:
        legacy._no_links(path, PACKAGE)
    before = snapshot(PACKAGE, paths)
    old_sources = v2._json(v2.FREEZE)["source_manifest"]["files"]
    for path, bound_hash in old_sources.items():
        if path.startswith(("scripts/", "tests/fixtures/")) and before["files"].get(path) != bound_hash:
            raise ValueError(f"legacy fixture or script changed: {path}")

    corpus = v2._json(CASES)
    if corpus != {**v2._json(FIXTURES / "v5/cases.json"), "version": 6}:
        raise ValueError("v6 must preserve all v5 cases and labels")
    current = runner.run(PACKAGE, baseline="v6")
    spans = claim_spans.run(PACKAGE, baseline="claim-spans-v1")
    if (not current["season"]["gate_pass"] or not spans["gate_pass"]
            or current["human_reviewed_labels"] != 0 or current["provider"]["calls"] != 0
            or current["holdout"]["status"] != "not_established" or current["quality_threshold"] is not None
            or spans["provider"]["calls"] != 0 or spans["human_review"]["labels"] != 0):
        raise ValueError("development control or review identity mismatch")
    runner._validate_execution_roots(PACKAGE)
    if snapshot(PACKAGE, _inputs()) != before:
        raise ValueError("source drift during review verification")
    return {
        "protocol": "qa-e0-review-prep/v3", "baseline": "v6", "split": "review_queue",
        "v6": {"baseline_commit": current["baseline_commit"], "kb": current["kb"],
               "production": current["production"], "cases_sha256": current["cases_sha256"],
               "counts": {key: len(corpus[key]) for key in
                          ("queries", "scoring_cases", "assessment_cases", "multiturn_cases", "season_cases")},
               "report_sha256": digest(v2._pretty(current))},
        "claim_spans": {"controls": spans["controls"], "fixture": spans["fixture"],
                        "report_sha256": digest(v2._pretty(spans)), "synthetic": True,
                        "label_origin": "developer-authored"},
        "source_manifest": before, "eval_source": current["eval_source"], "metrics": legacy.METRICS,
        "provider_calls": 0, "human_reviewed_labels": 0, "human_gold": False,
        "independent_holdout": False, "quality_threshold": None,
        "execution_authority": "none", "executable": False,
        "material_generation": "not_available_in_v3_verifier; existing user materials unchanged",
    }


def verify() -> dict:
    v2._legacy_module()._no_links(FREEZE, PACKAGE)
    before = snapshot(PACKAGE, [FREEZE])
    expected = v2._json(FREEZE)
    report = build_verification_report()
    if report != expected or snapshot(PACKAGE, [FREEZE]) != before:
        raise ValueError("review preparation v3 manifest mismatch")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--baseline-snapshot", metavar="COMMIT")
    modes.add_argument("--review-snapshot", action="store_true")
    args = parser.parse_args()
    try:
        if args.baseline_snapshot is not None:
            report = build_baseline(args.baseline_snapshot)
        elif args.review_snapshot:
            report = build_verification_report()
        else:
            report = verify()
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f"review preparation v3 failed: {error}\n")
    print(v2._pretty(report), end="")


if __name__ == "__main__":
    main()
