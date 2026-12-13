#!/usr/bin/env python3
"""Prepare every displayed frame for visual review, or register explicit notes.

No action inference or keyframe selection. Exactly one tile per frame from
the verified source, ordered left to right. Only the final page can have
padding. A rendered page is never considered evidence that it was read.
"""
import argparse
from fractions import Fraction
import json
import os
from pathlib import Path
import tempfile

from build_gameplay_catalog import (
    check_digest, checked_review, inventory, read_clock, read_json, receipts,
)


def verified(root, bvid, page):
    parts = inventory(root)
    key = (bvid, page)
    row = parts[key]
    receipt = receipts(root, parts)[0][key]
    source = root / row["path"]
    check_digest(source, receipt["sha256"], receipt["bytes"])
    for rel in ("frames-retry", "frames"):
        folder = root / rel / source.stem
        if (folder / "summary.json").is_file():
            break
    summary = read_json(folder / "summary.json")
    if (summary["status"] != "decoded" or summary["source_name"] != source.name
            or summary["source_sha256"] != receipt["sha256"]
            or summary["frame_count"] != receipt["packets"]
            or summary["expected_seconds"] != row["duration_sec"]):
        raise ValueError("binding_mismatch")
    index = folder / "frames.jsonl.gz"
    check_digest(index, summary["index_sha256"], summary["index_bytes"])
    return source, summary, read_clock(index, summary), row


def render(source, directory, summary, times):
    import av
    from PIL import Image

    if directory.resolve() != directory:
        raise ValueError("absolute_canonical_directory_required")
    directory.mkdir(mode=0o700)
    unit = Fraction(summary["time_base"])
    count = 0
    with av.open(str(source), format="mp4") as video:
        for i, frame in enumerate(video.decode(video=0)):
            if (frame.is_corrupt or frame.time_base != unit or i >= len(times)
                    or float(frame.pts * unit) != times[i]):
                raise ValueError("unexpected_frame")
            pos = i % 1500
            if pos == 0:
                sheet = Image.new("RGB", (1440, 1400))
            thumb = frame.reformat(width=48, height=28, format="rgb24", interpolation="AREA")
            sheet.paste(thumb.to_image(), ((pos % 30) * 48, (pos // 30) * 28))
            if pos == 1499 or i == len(times) - 1:
                sheet.save(directory / f"{i // 1500:03d}.jpg", quality=93)
            count += 1
    if not count or count != len(times):
        raise ValueError("incomplete_review_pages")
    with (directory / "source.json").open("x") as fp:
        json.dump(dict(source=source.name, source_sha256=summary["source_sha256"],
                       frame_count=count, page_count=(count + 1499) // 1500), fp)
    return count


def register(root, source, summary, times, row, notes):
    """Only a complete set of explicit frame ranges may enter reviews/."""
    sha = summary["source_sha256"]
    if (notes["source_sha256"] != sha or notes["cid"] != row["cid"]
            or notes["training_eligible"] is not False):
        raise ValueError("note_binding")
    row = dict(row, frame_count=len(times), source_sha256=sha)
    result = {key: row[key] for key in ("bvid", "page", "cid", "frame_count", "source_sha256")}
    result.update(schema="sanmou-observation-review-v1", time_base=summary["time_base"],
                  overview_grid_px=[48, 28], overview_pages=notes["pages_seen"],
                  coverage=notes["coverage"], review_scope="visual_timeline_and_native_size_checks",
                  training_eligible=False, windows=[])
    frames = set()
    unit = float(Fraction(summary["time_base"]))
    for i, window in enumerate(notes["windows"], 1):
        if (window.get("reviewed_action_label") is not None or window.get("training_eligible", False)
                or not window["observed"].strip()):
            raise ValueError("observations_only")
        a, b = window["start_frame"], window["end_frame"]
        ids = sorted(set(window["detail_frames"]))
        if not 0 <= a <= b < len(times) or not ids or ids[0] < a or ids[-1] > b:
            raise ValueError("bad_range")
        frames.update(ids)
        result["windows"].append(dict(
            id=f"{source.stem}-W{i:03d}", start_frame=a, end_frame=b, start_s=times[a],
            end_s=times[b + 1] if b + 1 < len(times) else times[0] + summary["duration_sec"],
            detail_frames=ids, detail_pts=[round(times[j] / unit) for j in ids],
            observed=window["observed"], uncertain=window["uncertain"],
            reviewed_action_label=None, training_eligible=False))
    result["full_size_frames_checked"] = len(frames)
    folder = root / "reviews"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.resolve() != folder:
        raise ValueError("unsafe_reviews")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder) as fp:
        json.dump(result, fp, ensure_ascii=False, indent=2, allow_nan=False)
        fp.flush()
        os.fsync(fp.fileno())
        checked_review(Path(fp.name), row, summary, times)
        os.link(fp.name, folder / (source.stem + ".json"), follow_symlinks=False)
    return len(frames)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--bvid", required=True)
    p.add_argument("--page", type=int, default=1)
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--render", type=Path, help="New private directory for full sequential pages")
    choice.add_argument("--notes", type=Path, help="Visual notes with inclusive, zero-based frame numbers")
    args = p.parse_args()
    video, info, clock, part = verified(args.root, args.bvid, args.page)
    if args.render:
        print("rendered_frames", render(video, args.render, info, clock))
    else:
        print("detail_frames", register(args.root, video, info, clock, part, read_json(args.notes)))
