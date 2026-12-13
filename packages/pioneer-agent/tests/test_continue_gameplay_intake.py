"""Offline checks for resuming a partially collected Bilibili directory."""
from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parents[3] / "scripts/model-serving"
with patch.object(sys, "path", [str(BASE), *sys.path]):
    spec = importlib.util.spec_from_file_location("continue_gameplay_intake", BASE / "continue_gameplay_intake.py")
    intake = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(intake)

BV_A, BV_B = "BV1qkxX6yEqv", "BV14mJz6GEZ1"


def jsonl(values):
    return "".join(json.dumps(row) + "\n" for row in values)


def part(bvid, p, count, category):
    return dict(bvid=bvid, page=p, cid=100*p, parts_total=count,
                title="demo", part="demo", uploader="example", mid=22, published_at="2026",
                category=category, duration_sec=120, path=f"sources/{bvid}-P{p:03d}.mp4",
                training_eligible=False)


class IntakeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "sources").mkdir(mode=0o700)
        self.primary = self.root / "sources.jsonl"
        self.primary.write_text("")
        self.supplement = self.root / "sources-supplement.jsonl"
        self.subset = self.root / "subset.jsonl"
        self.candidates = [dict(bvid=BV_A, category="review"), dict(bvid=BV_B, category="primary")]
        (self.root / "candidates.jsonl").write_text(jsonl(self.candidates))
        self.parts = [part(BV_A, 1, 1, "review"), part(BV_B, 1, 2, "primary"), part(BV_B, 2, 2, "primary")]
        (self.root / "parts.jsonl").write_text(jsonl(self.parts))

    def install(self, row):
        (self.root / row["path"]).write_bytes(b"existing")
        return {**row, "status": "downloaded", "bytes": 8,
                "sha256": hashlib.sha256(b"existing").hexdigest()}

    def test_frozen_order_and_all_pages_required(self):
        todo, missing = intake.plan(self.root, None)
        self.assertFalse(missing)
        self.assertEqual([(p["bvid"],p["page"]) for p in todo], [(BV_B,1),(BV_B,2),(BV_A,1)])
        (self.root / "parts.jsonl").write_text(jsonl(self.parts[:2]))
        with self.assertRaisesRegex(ValueError, "incomplete_or_duplicate"):
            intake.plan(self.root, None)
        self.parts[-1]["path"] = "../x.mp4"
        (self.root / "parts.jsonl").write_text(jsonl(self.parts))
        with self.assertRaisesRegex(ValueError, "invalid_part"):
            intake.plan(self.root, None)

    def test_active_writer_needs_subset_and_refuses_overlap(self):
        self.primary.write_text(jsonl([self.install(self.parts[0])]))
        with self.primary.open() as primary, patch.object(intake, "fetch") as fetch:
            fcntl.flock(primary, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, "requires_disjoint"):
                intake.run(self.root, 2, None)
            self.subset.write_text(jsonl([{"bvid":BV_A}]))
            with self.assertRaisesRegex(ValueError, "overlap_with_active"):
                intake.run(self.root, 2, self.subset)
            fetch.assert_not_called()

    def test_disjoint_subset_never_changes_primary_and_resume_rehashes_all(self):
        initial = jsonl([self.install(self.parts[0])])
        self.primary.write_text(initial)
        self.subset.write_text(jsonl([{"bvid":BV_B}]))
        with self.primary.open() as primary, patch.object(intake, "fetch",
                side_effect=lambda root, row, gate: self.install(row)) as fetch:
            fcntl.flock(primary, fcntl.LOCK_EX)
            self.assertEqual(intake.run(self.root, 2, self.subset), 0)
            self.assertEqual(fetch.call_count, 2)
        with patch.object(intake, "fetch") as fetch:
            self.assertEqual(intake.run(self.root, 2, None), 0)
            (self.root / self.parts[1]["path"]).write_bytes(b"tampered")
            self.assertEqual(intake.run(self.root, 2, None), 1)
            fetch.assert_not_called()
            self.assertEqual((self.root / self.parts[1]["path"]).read_bytes(), b"tampered")
            self.assertEqual(self.primary.read_text(), initial)
            self.assertEqual(list(intake.rows(self.supplement))[-1]["error"],"unverified_existing_file")

    def test_parallel_clients_share_budget_and_halt(self):
        gate = intake.Gate(self.root, limit=10, interval=0.)
        s1, s2 = Mock(), Mock()
        s1.get.return_value.status_code = s2.get.return_value.status_code = 200
        s1.get.return_value.headers = s2.get.return_value.headers = {"Content-Length": "6"}
        c1, c2 = intake.LimitedClient(s1, gate), intake.LimitedClient(s2, gate)
        with patch.object(intake, "check_space"):
            c1.get("https://test.invalid/file", BV_A, stream=True)
            with self.assertRaisesRegex(intake.Halt, "download_limit"):
                c2.get("https://test.invalid/file", BV_B, stream=True)
            self.assertEqual(gate.left, 4)
            self.assertTrue(gate.stopped.is_set())
            c1.release()
            self.assertEqual(gate.in_flight, 0)
            with self.assertRaisesRegex(intake.Halt, "batch_paused"):
                c1.get("https://test.invalid/file", BV_A)
            s1.get.assert_called_once()

    def test_rate_limit_stops_future_requests(self):
        gate = intake.Gate(self.root, interval=0.)
        session = Mock()
        session.get.return_value.status_code = 429
        client = intake.LimitedClient(session, gate)
        with self.assertRaisesRegex(intake.Halt, "http_429"):
            client.get("https://test.invalid", BV_B)
        with self.assertRaisesRegex(intake.Halt, "batch_paused"):
            client.get("https://test.invalid", BV_A)
        session.get.assert_called_once()


if __name__ == "__main__":
    unittest.main()
