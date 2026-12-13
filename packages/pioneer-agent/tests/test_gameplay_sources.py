"""Offline coverage for public gameplay intake. No public API or CDN calls."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


path = Path(__file__).resolve().parents[3] / "scripts/model-serving/collect_gameplay_sources.py"
spec = importlib.util.spec_from_file_location("collect_gameplay_sources", path)
sources = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sources)
BVID = "BV1qkxX6yEqv"
TRACK = "https://example.bilivideo.com/upgcxcode/1/2/123/123-1.m4s?private=UNSAVED"


class Response:
    def __init__(self, payload=None, *, length=4, status=200):
        self.status_code = status
        self.headers = {"Content-Length": str(length)}
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def close(self):
        pass

    def json(self):
        return {"code": 0, "data": self.payload}

    def iter_content(self, size):
        yield b"data"


def metadata():
    return {"bvid": BVID, "videos": 1, "cid": 123, "title": "开荒实录",
            "owner": {"mid": 7, "name": "测试"}, "pubdate": 1700000000,
            "pages": [{"page": 1, "cid": 123, "duration": 7, "part": "P1"}]}


def play():
    return {"timelength": 6950, "dash": {"video": [
        {"baseUrl": TRACK, "height": 480, "codecs": "avc1"}]}}


class SourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.input = root / "candidates.jsonl"
        self.output = root / "dataset"
        self.input.write_text((json.dumps(dict(bvid=BVID, category="primary")) + "\n") * 2)
        self.args = sources.parser().parse_args(
            ["--output", str(self.output), "--candidates", str(self.input)])
        self.args.reserve_gib = 0
        self.session = Mock()
        self.client = sources.PublicClient(self.session, 0)

    def run_collect(self, *responses):
        self.session.get.side_effect = responses
        with patch.object(sources, "inspect_mp4", return_value={"packets": 12}):
            return sources.collect(self.args, self.client)

    def rows(self):
        return [json.loads(line) for line in (self.output / "sources.jsonl").read_text().splitlines()]

    def test_metadata_snapshot_requires_all_parts_and_never_overwrites(self):
        self.args.metadata_only = True
        self.assertEqual(self.run_collect(Response(metadata())), 0)
        with self.assertRaisesRegex(ValueError, "missing_metadata"):
            sources.freeze_parts(self.output, {BVID: "primary", "BV14mJz6GEZ1": "review"})
        manifest = self.output / "parts.jsonl"
        self.assertFalse(manifest.exists())
        sources.freeze_parts(self.output, {BVID: "primary"})
        row = json.loads(manifest.read_bytes())
        self.assertEqual((row["cid"], row["parts_total"]), (123, 1))
        self.assertNotIn("status", row)
        with self.assertRaises(FileExistsError):
            sources.freeze_parts(self.output, {BVID: "primary"})

    def test_resume_uses_cid_and_hash_without_replacing_changed_file(self):
        self.assertEqual(self.run_collect(Response(metadata()), Response(play()), Response()), 0)
        self.assertEqual(len(self.rows()), 1)
        receipt = self.rows()[0]
        self.assertEqual(receipt["sha256"], hashlib.sha256(b"data").hexdigest())
        self.assertFalse(receipt["training_eligible"])
        self.assertNotIn("UNSAVED", json.dumps(receipt))
        self.assertFalse(self.session.trust_env)
        for call in self.session.get.call_args_list:
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertNotIn("Cookie", call.kwargs["headers"])
        target = self.output / receipt["path"]
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_collect(Response(metadata())), 0)
        self.assertEqual(self.rows()[-1]["status"], "verified_existing")
        changed = metadata()
        changed["cid"] = changed["pages"][0]["cid"] = 456
        self.assertEqual(self.run_collect(Response(changed)), 1)
        self.assertEqual(self.rows()[-1]["error"], "existing_mismatch")
        target.write_bytes(b"edit")
        self.assertEqual(self.run_collect(Response(metadata())), 1)
        self.assertEqual(target.read_bytes(), b"edit")

    def test_part_identity_is_checked_before_transfer(self):
        item = metadata()
        item["videos"] = 2
        item["pages"].append({"page": 2, "cid": 124, "part": "P2", "duration": 8})
        self.assertEqual(self.run_collect(Response(item), Response(play()), Response(), Response(play())), 1)
        a, b = self.rows()
        self.assertEqual((a["cid"], a["status"]), (123, "downloaded"))
        self.assertEqual((b["cid"], b["error"]), (124, "no_public_track"))
        self.assertNotEqual(a["path"], b["path"])
        item["pages"][1]["cid"] = 123
        self.assertEqual(self.run_collect(Response(item)), 1)
        self.assertEqual(self.rows()[-1]["error"], "invalid_parts")

    def test_no_overwrite_untrusted_or_partial_media(self):
        self.assertEqual(self.run_collect(Response(metadata()), Response(play()), Response(length=7)), 1)
        self.assertEqual(self.rows()[-1]["error"], "incomplete_transfer")
        self.assertFalse(list((self.output / "sources").iterdir()))
        target = self.output / self.rows()[-1]["path"]
        target.write_bytes(b"existing")
        self.assertEqual(self.run_collect(Response(metadata())), 1)
        self.assertEqual(self.rows()[-1]["error"], "untracked_existing_file")
        self.assertEqual(target.read_bytes(), b"existing")

    def test_unknown_domain_or_mixed_cid_not_allowed(self):
        self.assertTrue(sources.valid_media_url(TRACK, 123))
        for other in [TRACK.replace("https:", "http:"), TRACK.replace(".com/", ".com.evil/"),
                      TRACK.replace("example.", "user@example."), TRACK.replace("/123/", "/9123/")]:
            self.assertFalse(sources.valid_media_url(other, 123))

    def test_access_denied_and_size_limits_stop_the_batch(self):
        self.assertEqual(self.run_collect(Response(status=412)), 2)
        self.assertEqual(self.rows()[-1]["error"], "http_412")
        self.args.max_bytes = 3
        self.assertEqual(self.run_collect(Response(metadata()), Response(play()), Response()), 2)
        self.assertEqual(self.rows()[-1]["error"], "download_limit")
        self.assertFalse(list((self.output / "sources").iterdir()))

    def test_no_review_or_unselected_transfer(self):
        self.input.write_text(json.dumps(dict(bvid=BVID, category="review")) + "\n")
        self.assertEqual(self.run_collect(), 0)
        self.assertFalse(self.rows())
        self.args.include_review = True
        self.args.metadata_only = True
        self.assertEqual(self.run_collect(Response(metadata())), 0)
        self.assertEqual(self.rows()[-1]["status"], "metadata_only")

    def test_skip_rehashes_every_part_and_refuses_stale_or_modified_files(self):
        m = metadata()
        m["videos"] = 2
        m["pages"].append({"page": 2, "cid": 124, "part": "P2", "duration": 7})
        play2 = play()
        play2["dash"]["video"][0]["baseUrl"] = TRACK.replace("/123/", "/124/")
        self.args.skip_verified = True
        self.args.max_parts = 1
        self.assertEqual(self.run_collect(Response(m), Response(play()), Response()), 0)
        self.assertNotIn("complete_sha256", self.rows()[-1])
        self.assertEqual(self.run_collect(Response(m), Response(play2), Response()), 0)
        self.assertEqual([x["status"] for x in self.rows()], ["downloaded", "verified_existing", "downloaded"])
        self.assertIn("complete_sha256", self.rows()[-1])
        # Any unexpected HTTP would exhaust the mock and raise StopIteration.
        self.assertEqual(self.run_collect(), 0)
        self.assertEqual(len(self.rows()), 3)
        first = self.output / self.rows()[0]["path"]
        first.write_bytes(b"edit")
        self.assertEqual(self.run_collect(Response(m)), 1)
        self.assertEqual(self.rows()[-2]["error"], "existing_mismatch")
        self.assertNotIn("complete_sha256", self.rows()[-1])
        self.assertEqual(first.read_bytes(), b"edit")

    def test_legacy_record_requires_view_does_not_hide_new_part_or_overwrite(self):
        self.assertEqual(self.run_collect(Response(metadata()), Response(play()), Response()), 0)
        old = self.rows()[0]
        old.pop("complete_sha256")
        old.pop("part_count")
        (self.output / "sources.jsonl").write_text(json.dumps(old) + "\n")
        self.args.skip_verified = True
        m = metadata()
        m["videos"] = 2
        m["pages"].append({"page": 2, "cid": 124, "part": "P2", "duration": 7})
        self.assertEqual(self.run_collect(Response(m), Response(status=429)), 2)
        self.assertEqual(self.rows()[-2]["part_count"], 2)
        self.assertEqual(self.rows()[-2]["status"], "verified_existing")
        self.assertEqual(self.rows()[-1]["error"], "http_429")
        self.assertNotIn("complete_sha256", self.rows()[-1])
        self.assertEqual((self.output / old["path"]).read_bytes(), b"data")

    def test_metadata_only_and_local_provenance_survive_recheck(self):
        self.args.skip_verified = True
        self.args.metadata_only = True
        self.assertEqual(self.run_collect(Response(metadata())), 0)
        target = self.output / self.rows()[0]["path"]
        target.write_bytes(b"seed")
        self.args.adopt_existing = True
        self.args.metadata_only = False
        self.assertEqual(self.run_collect(Response(metadata())), 0)
        self.assertEqual(self.rows()[-1]["origin"], "local_unattested")
        self.assertEqual(self.run_collect(), 0)
        self.args.skip_verified = False
        self.assertEqual(self.run_collect(Response(metadata())), 0)
        self.assertEqual(self.rows()[-1]["origin"], "local_unattested")

    def test_invalid_seal_and_missing_file_cannot_skip(self):
        self.assertEqual(self.run_collect(Response(metadata()), Response(play()), Response()), 0)
        self.args.skip_verified = True
        item = self.rows()[0]
        item["cid"] += 1
        (self.output / "sources.jsonl").write_text(json.dumps(item) + "\n")
        self.assertEqual(self.run_collect(Response(metadata())), 1)
        self.assertEqual(self.rows()[-1]["error"], "existing_mismatch")
        item["cid"] -= 1
        (self.output / "sources.jsonl").write_text(json.dumps(item) + "\n")
        (self.output / item["path"]).rename(self.output / "kept.mp4")
        self.assertEqual(self.run_collect(Response(metadata()), Response(play()), Response()), 0)
        self.assertEqual(self.rows()[-1]["status"], "downloaded")
