"""Display-order and completeness checks for unreviewed SFT video intake."""
import gzip
import hashlib
import importlib.util
import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "gameplay_index", ROOT / "scripts/model-serving/index_gameplay_frames.py"
)
indexer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(indexer)


class ClockTests(unittest.TestCase):
    def test_exact_nonzero_stream_end_is_distinct_from_missing_tail(self):
        self.assertTrue(indexer._includes_start_offset(599456, 736, 736, 600192, 533))
        self.assertFalse(indexer._includes_start_offset(599456, 736, 736, 599456, 533))
        for first, start, end in [(736, 0, 600192), (736, 736, 600193), (0, 0, None)]:
            with self.assertRaisesRegex(ValueError, "stream_duration_mismatch"):
                indexer._includes_start_offset(599456, first, start, end, 533)

    def test_first_pts_must_match_the_actual_stream_start(self):
        self.assertFalse(indexer._validate_timing(0, 256, 533, None, 533, stream_start=256))
        with self.assertRaisesRegex(ValueError, "missing_stream_start"):
            indexer._validate_timing(0, 789, 533, None, 533, stream_start=256)

    def test_held_sample_is_distinct_from_missing_presentation_time(self):
        self.assertTrue(indexer._validate_timing(2, 1600, 533, 533, 533, previous_duration=1067))
        with self.assertRaisesRegex(ValueError, "frame_gap"):
            indexer._validate_timing(2, 1600, 533, 533, 533, previous_duration=534)

    def test_timestamps_cannot_be_absent_repeated_or_skip_a_frame(self):
        for index, pts, duration, prior in (
            (0, 533, 533, None), (1, None, 533, 0), (1, 533, 0, 0),
            (2, 533, 533, 533), (2, 532, 533, 533), (2, 1600, 533, 533),
        ):
            with self.subTest(index=index, pts=pts, prior=prior), self.assertRaises(ValueError):
                indexer._validate_timing(index, pts, duration, prior, 16000 / 30)


@unittest.skipUnless(importlib.util.find_spec("av") and importlib.util.find_spec("numpy"),
                     "video intake extras (PyAV + NumPy) are optional")
class FrameIndexTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.video = self.root / "fixture.mp4"
        self.output = self.root / "indexed"

    def write_video(self, *, held_ticks=0):
        import av
        import numpy as np

        with av.open(str(self.video), "w") as container:
            video = container.add_stream("mpeg4", rate=12)
            video.codec_context.width = 128
            video.codec_context.height = 72
            video.codec_context.pix_fmt = "yuv420p"
            video.codec_context.max_b_frames = 2
            for i in range(26):
                rgb = np.zeros((72, 128, 3), dtype=np.uint8)
                if i == 11:
                    rgb[24:32, 40:48] = 255
                frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
                frame.pts = i + (held_ticks if i >= 4 else 0)
                frame.time_base = Fraction(1, 12)
                container.mux(video.encode(frame))
            container.mux(video.encode(None))

    def test_one_frame_flash_and_decoder_flush_are_indexed(self):
        import av

        self.write_video()
        summary = indexer.index_video(self.video, self.output, 3)
        self.assertEqual(summary["frame_count"], 26)
        self.assertFalse(summary["semantic_reviewed"])
        self.assertFalse(summary["sft_eligible"])
        path = self.output / summary["index_file"]
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), summary["index_sha256"])
        with gzip.open(path, "rt") as inp:
            rows = [json.loads(row) for row in inp]
        self.assertEqual([r["i"] for r in rows], list(range(26)))
        with av.open(str(self.video)) as container:
            for i, frame in enumerate(container.decode(video=0)):
                self.assertEqual(frame.pts, rows[i]["pts"])
                self.assertEqual(frame.duration, rows[i]["duration"])
                plane = frame.to_ndarray(format="yuv420p")[:72]
                self.assertEqual(hashlib.sha256(plane.tobytes()).hexdigest(), rows[i]["luma_sha256"])
        self.assertIsNone(rows[0]["mad"])
        self.assertGreater(rows[11]["local_mad"], 200)
        self.assertEqual(rows[11]["local_cell"], 3 * 16 + 5)
        self.assertGreater(rows[12]["local_mad"], 200)
        self.assertLess(rows[13]["local_mad"], 10)
        with self.assertRaises(FileExistsError):
            indexer.index_video(self.video, self.output, 3)

    def test_valid_variable_rate_with_reordered_frames(self):
        self.write_video(held_ticks=4)
        result = indexer.index_video(self.video, self.output, 3)
        self.assertEqual(result["frame_count"], 26)
        self.assertEqual(result["duration_sec"], 2.5)
        self.assertEqual(result["quality_flags"], ["long_sample_durations"])
        self.assertEqual(result["long_sample_count"], 1)
        self.assertTrue(result["frame_packet_pts_matched"])
        self.assertEqual(result["source_capture_completeness"], "unknown")
        self.assertFalse(result["sft_eligible"])

    def test_high_bit_depth_preserves_low_bits_and_ignores_stride_padding(self):
        import av
        import numpy as np

        frame = av.VideoFrame(130, 70, "yuv420p10le")
        plane = frame.planes[0]
        all_bytes = np.frombuffer(plane, dtype=np.uint8)
        all_bytes.fill(255)
        visible = np.ndarray((70, 130), dtype="<u2", buffer=plane, strides=(plane.line_size, 2))
        visible.fill(512)
        digest, method = indexer._luma_digest(frame)
        self.assertEqual(method, "native_luma")
        self.assertEqual(digest, hashlib.sha256(visible.tobytes()).hexdigest())
        visible[0, 0] += 1
        self.assertNotEqual(indexer._luma_digest(frame)[0], digest)
        packed = av.VideoFrame.from_ndarray(np.zeros((70, 130, 3), dtype=np.uint8), format="rgb24")
        self.assertEqual(indexer._luma_digest(packed)[1], "converted_gray8")

    def test_short_or_corrupt_input_cannot_publish_success(self):
        import av

        self.write_video()
        with self.assertRaisesRegex(ValueError, "page_duration_mismatch"):
            indexer.index_video(self.video, self.output, 60)
        self.assertFalse((self.output / "summary.json").exists())
        broken = self.root / "broken.mp4"
        broken.write_bytes(self.video.read_bytes()[:100])
        with self.assertRaises((ValueError, av.error.FFmpegError)):
            indexer.index_video(broken, self.root / "broken", 3)
        self.assertFalse((self.root / "broken" / "summary.json").exists())


if __name__ == "__main__":
    unittest.main()
