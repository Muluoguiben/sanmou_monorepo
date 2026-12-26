"""Exercise the repository's documented QA handoff with offline fixtures only."""

import io
import json
import re
import shlex
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from qa_agent.app import normalize_ingestion, publish_staging, query, run_video_pipeline
from qa_agent.ingestion.loader import load_staging_entries
from qa_agent.ingestion.models import ReviewStatus

QA = Path(__file__).resolve().parents[1]
ROOT = QA.parents[1]
SKILLS = ROOT / ".agents/skills"
EXPLICIT = {"bilibili-video-knowledge-workflow", "sanmou-qa-knowledge-publish", "sanmou-record-replay"}
AUTOMATIC = {
    "sanmou-advisor-golden-replay", "sanmou-client-control",
    "sanmou-computer-use-safety", "sanmou-qa-knowledge-review",
}


def frontmatter(path):
    header, body = path.read_text(encoding="utf-8").removeprefix("---\n").split("\n---\n", 1)
    return yaml.safe_load(header), body


def example_args(path, module):
    # Parse arguments only. Never evaluate instructions or shell code from a document.
    doc = path.read_text(encoding="utf-8").replace("\\\n", " ")
    prefix = f"python3 -m {module.__name__} "
    line, = [line for line in doc.splitlines() if prefix in line]
    return shlex.split(line.split(prefix, 1)[1])


def run_cli(module, *args):
    output = io.StringIO()
    with patch.object(sys, "argv", [module.__name__, *map(str, args)]), redirect_stdout(output):
        module.main()
    return json.loads(output.getvalue())


class RepositorySkillTests(unittest.TestCase):
    def test_invocation_policy_and_shared_entrypoints(self):
        index = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        for name in EXPLICIT | AUTOMATIC:
            with self.subTest(skill=name):
                skill = SKILLS / name / "SKILL.md"
                meta, _ = frontmatter(skill)
                self.assertEqual(meta["name"], name)
                self.assertTrue(meta["description"].strip())
                self.assertIn(skill.relative_to(ROOT).as_posix(), index)
                config = yaml.safe_load((skill.parent / "agents/openai.yaml").read_text(encoding="utf-8"))
                self.assertIs(config.get("policy", {}).get("allow_implicit_invocation", True), name in AUTOMATIC)
                self.assertIn("$" + name, config["interface"]["default_prompt"])
                self.assertFalse((ROOT / ".agent/skills" / name / "SKILL.md").exists())
                if name in EXPLICIT or name == "sanmou-client-control":
                    wrapper = ROOT / ".claude/skills" / name / "SKILL.md"
                    header, body = frontmatter(wrapper)
                    self.assertIs(header.get("disable-model-invocation", False), name in EXPLICIT)
                    links = re.findall(r"\]\(([^)]+/SKILL\.md)\)", body)
                    self.assertIn(skill, [(wrapper.parent / link).resolve() for link in links])

    def test_review_example_is_a_raw_preview(self):
        path = SKILLS / "sanmou-qa-knowledge-review/SKILL.md"
        self.assertEqual(example_args(path, normalize_ingestion), ["--input", "$RAW_BATCH"])
        batch = QA / "ingestion/raw/skills/sgmdtx-golden-sample.yaml"
        with patch.object(normalize_ingestion, "publish_entries") as publish:
            preview = run_cli(normalize_ingestion, "--input", batch)
        publish.assert_not_called()
        self.assertTrue(preview)

    def test_video_to_reviewed_staging_and_readback(self):
        runbook = ROOT / "docs/runbooks/bilibili-video-knowledge-workflow.md"
        publish = SKILLS / "sanmou-qa-knowledge-publish/SKILL.md"
        self.assertEqual(example_args(runbook, run_video_pipeline),
                         ["--input", "$BUNDLE", "--workspace", "$WORKSPACE", "--extractor", "heuristic"])
        self.assertEqual(example_args(publish, publish_staging),
                         ["--input", "$REVIEWED_STAGING", "--knowledge-dir", "$KB_ROOT"])
        self.assertEqual(example_args(publish, query),
                         ["lookup_topic", "$TOPIC", "--domain", "$DOMAIN", "--sources-dir", "$KB_ROOT"])

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            source = QA / "ingestion/raw/videos/bilibili-bundle-sample.yaml"
            result = run_cli(run_video_pipeline, "--input", source, "--workspace", work, "--extractor", "heuristic")
            self.assertTrue(result["review_required"])
            self.assertIsNone(result["knowledge_root"])
            pending = Path(result["staging_path"])
            video_skill = (SKILLS / "bilibili-video-knowledge-workflow/SKILL.md").read_text(encoding="utf-8")
            self.assertIn(pending.name, video_skill)
            self.assertNotIn("video-staging-reviewed.yaml", video_skill)
            entries = load_staging_entries(pending)
            self.assertTrue(all(item.metadata.review_status == ReviewStatus.NORMALIZED for item in entries))

            # A synthetic review of one lineup only. Exercise the real default filter.
            lineup = next(item for item in entries if item.entry.domain.value == "solution")
            lineup.metadata.review_status = ReviewStatus.REVIEWED
            staged = work / "mixed.yaml"
            staged.write_text(yaml.safe_dump([e.model_dump(mode="json") for e in entries]), encoding="utf-8")
            kb = work / "fixture kb"
            report = run_cli(publish_staging, "--input", staged, "--knowledge-dir", kb)
            self.assertEqual(report["published_entries"], 1)
            self.assertEqual(report["skipped_entries"], len(entries) - 1)
            answer = run_cli(query, "lookup_topic", lineup.entry.topic, "--domain", "solution", "--sources-dir", kb)
            self.assertEqual(answer["coverage"], "exact")
            self.assertEqual(answer["evidence"][0]["entry_id"], lineup.entry.id)
