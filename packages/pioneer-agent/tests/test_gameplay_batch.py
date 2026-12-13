"""Offline tests for non-destructive batch indexing from collection journals."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[3] / "scripts/model-serving"
with patch.object(sys, "path", [str(BASE), *sys.path]):
    import index_gameplay_batch as batch


class BatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for folder in ("sources", "frames", "frames-retry"):
            (self.root / folder).mkdir()
        self.stem = "BV14mJz6GEZ1-P001"
        self.name = "sources/" + self.stem + ".mp4"
        self.file = self.root / self.name
        self.file.write_bytes(b"abc")
        self.row = dict(path=self.name, bvid=self.stem[:-5], page=1, duration_sec=1,
                        sha256=batch.digest(self.file), cid=11, packets=2, status="downloaded")

    def fake_index(self, source, stage, seconds):
        stage.mkdir()
        index = stage / "frames.jsonl.gz"
        index.write_bytes(b"index")
        data = dict(status="decoded", source_name=source.name, source_sha256=batch.digest(source),
                    frame_count=2, expected_seconds=seconds, index_sha256=batch.digest(index))
        (stage / "summary.json").write_text(json.dumps(data))
        return data

    def test_preserves_partial_and_checks_completed_retry(self):
        first = self.root / "frames" / self.stem
        first.mkdir()
        (first / "interrupted").write_bytes(b"keep")
        with patch.object(batch, "index_video", side_effect=self.fake_index) as decode:
            self.assertEqual(batch.index_one(self.root, self.row), 2)
            self.assertEqual(batch.index_one(self.root, self.row), 2)
            self.assertEqual(decode.call_count, 1)
        self.assertEqual((first / "interrupted").read_bytes(), b"keep")
        (self.root / "frames-retry" / self.stem / "frames.jsonl.gz").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "index_mismatch"):
            batch.index_one(self.root, self.row)

    def test_bad_counts_do_not_publish_or_block_next_attempt(self):
        with patch.object(batch, "index_video", side_effect=self.fake_index):
            with self.assertRaisesRegex(ValueError, "frame_binding_mismatch"):
                batch.index_one(self.root, dict(self.row, packets=3))
            self.assertFalse((self.root / "frames" / self.stem).exists())
            self.assertEqual(batch.index_one(self.root, self.row), 2)

    def test_validates_source_and_part_even_before_decode(self):
        for row in (dict(self.row, path="/tmp/invalid"), dict(self.row, page=3),
                    dict(self.row, sha256="0" * 64)):
            with self.assertRaises(ValueError):
                batch.index_one(self.root, row)

    def test_two_journals_filter_failed_unknown_and_partial_tail(self):
        main, other = "sources.jsonl", "sources-supplement.jsonl"
        (self.root / main).write_text(json.dumps(dict(self.row, status="failed")) + "\n"
                                      + json.dumps(dict(self.row, bvid="BV1qkxX6yEqv")) + "\n")
        (self.root / other).write_text(json.dumps(self.row) + "\n" + '{"bvid":')
        self.assertEqual(list(batch.receipts(self.root, [main, other], {self.row["bvid"]})),
                         [self.row])
