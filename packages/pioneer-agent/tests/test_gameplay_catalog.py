"""Offline catalogue checks using synthetic media bytes and real gzip indices."""
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


MODULE = Path(__file__).resolve().parents[3] / "scripts/model-serving/build_gameplay_catalog.py"
SPEC = importlib.util.spec_from_file_location("build_gameplay_catalog", MODULE)
catalog = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(catalog)
with patch.object(sys, "path", [str(MODULE.parent), *sys.path]):
    import review_gameplay_part as review


def put(path, data):
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


class CatalogTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.bv = "BV1qkxX6yEqv"
        self.stem = self.bv + "-P001"
        self.part = dict(bvid=self.bv, page=1, cid=1122, parts_total=1, mid=11,
                         category="primary", path=f"sources/{self.stem}.mp4", part="first",
                         duration_sec=1, uploader="谋圣卧龙", published_at="2026-11-01",
                         title="投稿</script>")
        put(self.root / "candidates.jsonl", self.part)
        put(self.root / "parts.jsonl", self.part)
        (self.root / "sources").mkdir()
        self.video = self.root / self.part["path"]
        self.video.write_bytes(b"video")
        self.receipt = dict(self.part, status="downloaded", bytes=5, sha256=sha(b"video"), packets=3)
        put(self.root / "sources-supplement.jsonl", self.receipt)
        self.sub = self.root / "frames-retry" / self.stem
        self.sub.mkdir(parents=True)
        self.index = self.sub / "frames.jsonl.gz"
        self.index.write_bytes(gzip.compress(b"".join(
            (json.dumps(dict(i=i, pts=pts, duration=duration)) + "\n").encode()
            for i, (pts, duration) in enumerate([(1, 2), (3, 6), (9, 2)]))))
        self.summary = dict(schema="sanmou-gameplay-frames-v1", status="decoded", source_bytes=5,
                            source_name=self.video.name, source_sha256=sha(b"video"),
                            index_file=self.index.name, index_sha256=sha(self.index.read_bytes()),
                            index_bytes=self.index.stat().st_size, frame_count=3, packet_count=3,
                            expected_seconds=1, duration_sec=1, fps="3", time_base="1/10",
                            first_pts=1, last_pts=9)
        put(self.sub / "summary.json", self.summary)
        (self.root / "reviews").mkdir()
        self.review_file = self.root / "reviews" / (self.stem + ".json")
        self.review = dict(schema="sanmou-observation-review-v1", source_sha256=sha(b"video"),
                           frame_count=3, bvid=self.bv, cid=1122, page=1, time_base="1/10",
                           overview_grid_px=[48, 28], overview_pages=[0],
                           coverage=[dict(first=0, last=2, source_pages=[0], method="all frames")],
                           full_size_frames_checked=2, training_eligible=False, windows=[
                               dict(start_frame=1, end_frame=2, detail_frames=[1, 2], detail_pts=[3, 9],
                                    observed="升级", uncertain="遮挡", training_eligible=False)])
        put(self.review_file, self.review)

    def player(self):
        raw = (self.root / "catalog.js").read_text()
        return json.loads(raw.removeprefix(catalog.CATALOG).rstrip(";\n"))["items"]

    def test_supplement_and_retry_nonzero_vfr_with_incomplete_journal_tail(self):
        # A receipt for a rejected result must not become an extra part.
        put(self.root / "sources.jsonl", dict(self.receipt, bvid="BV2qkxX6yEqv"))
        with (self.root / "sources.jsonl").open("ab") as out:
            out.write(b'{"bvid":')
        summary = catalog.build(self.root)
        self.assertEqual((summary["parts"], summary["full_size_frames_checked"]), (1, 2))
        item, = self.player()
        self.assertEqual((item["speed_hint"], item["status"]), (.5, "reviewed"))
        self.assertFalse(item["training_eligible"])
        self.assertEqual((item["windows"][0]["start_s"], item["windows"][0]["end_s"]), (.3, 1.1))
        clock = (self.root / "clocks" / (self.stem + ".js")).read_text()
        self.assertEqual(json.loads(clock.removeprefix(catalog.CLOCK).rstrip(";\n"))["times"], [.1, .3, .9])
        with patch.object(catalog, "read_clock", side_effect=AssertionError("unnecessary decode")), \
                patch.object(catalog.hashlib, "file_digest", side_effect=AssertionError("unnecessary hash")):
            catalog.build(self.root)

    def test_tampered_source_is_not_credited_even_with_previous_clock(self):
        catalog.build(self.root)
        self.video.write_bytes(b"Video")
        result = catalog.build(self.root)
        self.assertEqual(result["local_parts"], 0)
        self.assertEqual(result["reviewed_windows"], 0)
        self.assertEqual(self.player()[0]["status"], "failed")

    def test_overview_cannot_credit_missing_frames_or_action_labels(self):
        result = catalog.build(self.root)
        self.assertEqual((result["overview_frames"], result["full_size_frames_checked"]), (3, 2))
        observations = self.root / "observations.json"
        record, = json.loads(observations.read_bytes())["windows"]
        self.assertIn("升级", observations.read_text())
        self.assertEqual(record["detail_pts"], [3, 9])
        self.assertIsNone(record["reviewed_action_label"])
        for broken in [dict(self.review, coverage=[]), dict(self.review, overview_pages=[]),
                       dict(self.review, coverage=[dict(self.review["coverage"][0], last=1)]),
                       dict(self.review, windows=[dict(self.review["windows"][0],
                                                      reviewed_action_label="upgrade")])]:
            put(self.review_file, broken)
            self.assertTrue(catalog.build(self.root)["issues"])
            self.assertEqual(json.loads(observations.read_bytes())["windows"], [])

    def test_mismatched_cid_or_frame_never_publishes_review(self):
        for field, value in [("cid", 999), ("source_sha256", "b"*64), ("frame_count", 1)]:
            put(self.review_file, dict(self.review, **{field: value}))
            self.assertTrue(catalog.build(self.root)["issues"])
            self.assertEqual(self.player()[0]["status"], "indexed")
        self.review["windows"][0]["end_frame"] = 3
        put(self.review_file, self.review)
        self.assertTrue(catalog.build(self.root)["issues"])
        self.assertEqual(self.player()[0]["windows"], [])

    def test_register_uses_verified_clock_not_rounded_fps(self):
        # Keep the original fixture and register a fresh note in its own folder.
        root = self.root / "other"
        root.mkdir()
        source, summary, clock, row = review.verified(self.root, self.bv, 1)
        notes = dict(self.review, pages_seen=[0])
        with self.assertRaisesRegex(ValueError, "note_binding"):
            review.register(root, source, summary, clock, row, dict(notes, cid=1))
        with self.assertRaisesRegex(ValueError, "review_pages"):
            review.register(root, source, summary, clock, row, dict(notes, pages_seen=[]))
        self.assertEqual(review.register(root, source, summary, clock, row, notes), 2)
        saved = json.loads((root / "reviews" / self.review_file.name).read_bytes())
        window, = saved["windows"]
        self.assertEqual((window["detail_pts"], window["start_s"], window["end_s"]), ([3, 9], .3, 1.1))
        self.assertFalse(saved["training_eligible"])
        with self.assertRaises(FileExistsError):
            review.register(root, source, summary, clock, row, notes)

    def test_corrupt_index_or_receipt_does_not_count(self):
        self.index.write_bytes(b"x" * self.summary["index_bytes"])
        self.assertTrue(catalog.build(self.root)["issues"])
        self.assertEqual(self.player()[0]["status"], "downloaded")
        put(self.root / "sources-supplement.jsonl", dict(self.receipt, cid=1234))
        self.assertEqual(catalog.build(self.root)["local_parts"], 0)
        self.assertEqual(self.player()[0]["status"], "failed")

    def test_foreign_output_is_preserved(self):
        path = self.root / "catalog.js"
        path.write_text("my own draft")
        with self.assertRaisesRegex(ValueError, "foreign_output"):
            catalog.build(self.root)
        self.assertEqual(path.read_text(), "my own draft")

    def test_frozen_parts_must_be_complete(self):
        put(self.root / "parts.jsonl", dict(self.part, parts_total=2))
        with self.assertRaisesRegex(ValueError, "missing_part"):
            catalog.build(self.root)
