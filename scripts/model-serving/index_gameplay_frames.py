#!/usr/bin/env python3
"""Index every displayed frame of a local MP4, without seeking or labeling actions.

Requires PyAV and NumPy (only imported when indexing). Output times are the
original stream ticks. A completed index is technical coverage, not SFT approval.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import stat


def _hash_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _signature(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("local_regular_video_required")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _validate_timing(index, pts, duration, previous_pts, nominal, *,
                     stream_start=0, previous_duration=None):
    if pts is None or duration is None or duration <= 0:
        raise ValueError(f"missing_frame_timing:{index}")
    if previous_pts is None:
        # Some valid DASH representations start a few ticks after zero.
        if abs(pts - stream_start) > 1:
            raise ValueError("missing_stream_start")
        return False
    step = pts - previous_pts
    if step <= 0:
        raise ValueError(f"non_monotonic_pts:{index}")
    if step > nominal * 1.5 + 1:
        # A longer, explicitly held VFR sample is not a gap. A jump without
        # the preceding sample covering it is ambiguous and needs inspection.
        if previous_duration is None or abs(step - previous_duration) > 1:
            raise ValueError(f"frame_gap:{index}")
        return True
    return False


def _includes_start_offset(ticks, first, start, declared, nominal):
    if declared is not None and abs(ticks - declared) <= nominal + 1:
        return False
    # Some fragmented MP4s declare the end timestamp as duration, including
    # the initial empty interval. Accept only an exact match to that origin.
    if first > 0 and first == start and declared == first + ticks:
        return True
    raise ValueError("stream_duration_mismatch")


def _luma_digest(frame):
    """Hash visible luma, never the FFmpeg row padding or subsampled chroma."""
    import numpy as np

    y = frame.format.components[0]
    if (y.is_luma and (frame.format.is_planar or len(frame.format.components) == 1)
            and 8 <= y.bits <= 16):
        # Semi-planar P010 and 10–16 bit planar formats use 16-bit containers.
        row_bytes = frame.width * (1 if y.bits == 8 else 2)
        plane = frame.planes[y.plane]
        if plane.line_size < row_bytes:
            raise ValueError("unsupported_luma_stride")
        luma = np.ndarray((frame.height, row_bytes), np.uint8, buffer=plane,
                          strides=(plane.line_size, 1))
        method = "native_luma"
    else:
        # Packed/RGB input has no addressable luma plane. Mark the derived
        # digest and retain the original file SHA, not a claim of losslessness.
        luma = frame.to_ndarray(format="gray")
        method = "converted_gray8"
    return hashlib.sha256(np.ascontiguousarray(luma)).hexdigest(), method


def _write_new(path):
    return os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb")


def _decode(container, output):
    from av.video.reformatter import VideoReformatter
    import numpy as np

    if len(container.streams.video) != 1:
        raise ValueError("one_video_stream_required")
    stream = container.streams.video[0]
    if not stream.time_base or stream.time_base <= 0 or not stream.average_rate or stream.average_rate <= 0:
        raise ValueError("missing_video_clock")
    clock = stream.time_base
    nominal = float(1 / (clock * stream.average_rate))
    stream.codec_context.thread_count = 3
    stream.codec_context.options = {"err_detect": "explode"}
    previous = previous_pts = previous_duration = None
    first_pts = None
    previous_dts = None
    held_intervals = 0
    pending_pts = set()
    reformatter = VideoReformatter()
    frames = packets = 0
    max_step = 0
    shape = None
    for packet in container.demux(stream):
        if packet.is_corrupt:
            raise ValueError("corrupt_video_packet")
        if packet.size:
            if packet.pts is None or packet.dts is None or not packet.duration or packet.duration < 0:
                raise ValueError(f"missing_packet_timing:{packets}")
            # DTS orders decoding. With B frames the packet duration can be
            # the display interval, so adding it to DTS is not a valid gap test.
            # Test coverage using PTS and the preceding *displayed* sample.
            if previous_dts is not None and packet.dts <= previous_dts:
                raise ValueError(f"non_monotonic_dts:{packets}")
            if packet.pts in pending_pts:
                raise ValueError(f"duplicate_packet_pts:{packets}")
            pending_pts.add(packet.pts)
            previous_dts = packet.dts
            packets += 1
        # Include decoder flush packets so reordered trailing frames are kept.
        for frame in packet.decode():
            if frame.is_corrupt or frame.time_base != clock:
                raise ValueError(f"corrupt_frame_or_clock_change:{frames}")
            pts, duration = frame.pts, frame.duration
            if pts not in pending_pts:
                raise ValueError(f"frame_without_matching_packet:{frames}")
            pending_pts.remove(pts)
            held_intervals += int(_validate_timing(
                frames, pts, duration, previous_pts, nominal,
                stream_start=stream.start_time or 0, previous_duration=previous_duration))
            if first_pts is None:
                first_pts = pts
            if previous_pts is not None:
                max_step = max(max_step, pts - previous_pts)
            dims = (frame.width, frame.height, frame.format.name)
            if shape is not None and dims != shape:
                raise ValueError("stream_format_changed")
            shape = dims
            digest, hash_method = _luma_digest(frame)
            # Temporal coverage is exhaustive. Only the spatial representation
            # for motion scoring is reduced, to a 16 by 9 grid of 8x8 tiles.
            current = reformatter.reformat(frame, width=128, height=72, format="gray",
                                           interpolation="BILINEAR").to_ndarray().astype(np.int16)
            if previous is None:
                mad = local_mad = local_cell = None
            else:
                difference = np.abs(current - previous)
                cells = difference.reshape(9, 8, 16, 8).sum(axis=(1, 3))
                local_cell = int(cells.argmax())
                local_mad = round(float(cells.flat[local_cell]) / 64, 3)
                mad = round(float(cells.sum()) / difference.size, 3)
            record = dict(i=frames, pts=pts, duration=duration, luma_sha256=digest,
                          mad=mad, local_mad=local_mad, local_cell=local_cell)
            output.write((json.dumps(record, separators=(",", ":")) + "\n").encode("ascii"))
            previous, previous_pts, previous_duration = current, pts, duration
            frames += 1

    if not frames or pending_pts or packets != frames or (stream.frames and stream.frames != frames):
        raise ValueError(f"video_frame_count_mismatch:{packets}:{frames}:{stream.frames}")
    ticks = previous_pts + previous_duration - first_pts
    includes_offset = _includes_start_offset(
        ticks, first_pts, stream.start_time, stream.duration, nominal)
    if previous_duration > nominal * 1.5 + 1:
        held_intervals += 1
    flags = []
    if first_pts:
        flags.append("nonzero_start")
    if includes_offset:
        flags.append("declared_duration_includes_start")
    if held_intervals:
        flags.append("long_sample_durations")
    if hash_method == "converted_gray8":
        flags.append("derived_luma")
    return dict(frame_count=frames, packet_count=packets, stream_declared_frames=stream.frames or None,
                width=shape[0], height=shape[1], pixel_format=shape[2], codec=stream.codec_context.name,
                time_base=str(clock), fps=str(stream.average_rate), first_pts=first_pts, last_pts=previous_pts,
                luma_hash_method=hash_method, long_sample_count=held_intervals, quality_flags=flags,
                frame_packet_pts_matched=True, source_capture_completeness="unknown",
                max_pts_step=max_step, duration_sec=float(ticks * clock),
                stream_duration_sec=float(stream.duration * clock))


def index_video(source: Path, output: Path, expected_seconds: float):
    import av

    if not math.isfinite(expected_seconds) or expected_seconds <= 0:
        raise ValueError("invalid_expected_seconds")
    signature = _signature(source)
    if output.parent.resolve(strict=True) != output.parent or output.name in (".", ".."):
        raise ValueError("canonical_absolute_output_required")
    output.mkdir(mode=0o700)
    index = output / "frames.jsonl.gz"
    with source.open("rb") as src, av.open(src, format="mp4") as container:
        with _write_new(index) as raw:
            with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=1, mtime=0,
                               filename="") as gz:
                result = _decode(container, gz)
            raw.flush()
            os.fsync(raw.fileno())

    # The page metadata rounds the duration to a whole second. Use the actual
    # packet/stream checks above for tighter, subsecond validation.
    if abs(result["duration_sec"] - expected_seconds) > 1.05:
        raise ValueError("page_duration_mismatch")
    summary = dict(schema="sanmou-gameplay-frames-v1", source_name=source.name,
                   source_bytes=signature[2], source_sha256=_hash_file(source),
                   expected_seconds=expected_seconds, index_file=index.name,
                   index_sha256=_hash_file(index), index_bytes=index.stat().st_size,
                   pyav_version=av.__version__, status="decoded",
                   semantic_reviewed=False, sft_eligible=False, **result)
    if _signature(source) != signature:
        raise ValueError("source_changed_during_decode")
    # Publish the completion marker only after a full decode and all checks.
    with _write_new(output / "summary.json") as stream:
        stream.write((json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True,
                        help="New absolute directory, within an existing private parent")
    parser.add_argument("--expected-seconds", type=float, required=True,
                        help="Expected duration of this part from the original video page")
    args = parser.parse_args()
    print(json.dumps(index_video(args.input, args.output, args.expected_seconds),
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
