#!/usr/bin/env python3
"""Process locally collected video parts, in full, from a download journal."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import secrets
import time

from index_gameplay_frames import index_video


def digest(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def index_one(root, row):
    name = row["path"]
    if not re.fullmatch(r"sources/BV[A-Za-z0-9]{10}-P[0-9]{3,}\.mp4", name):
        raise ValueError("invalid_source_name")
    source = root / name
    if name != f"sources/{row['bvid']}-P{row['page']:03d}.mp4":
        raise ValueError("part_binding_mismatch")
    if (source.resolve(strict=True) != source or not source.is_file() or
            source.stat().st_nlink != 1 or digest(source) != row["sha256"]):
        raise ValueError("source_mismatch")
    folder = root / "frames" / source.stem
    if folder.is_symlink():
        raise ValueError("unsafe_index_path")
    if folder.exists() and not (folder / "summary.json").exists():
        # An interrupted first pass is evidence, too. Never remove it.
        folder = root / "frames-retry" / source.stem
    summary = folder / "summary.json"
    if folder.exists():
        if folder.is_symlink() or summary.is_symlink() or not summary.is_file():
            raise ValueError("incomplete_previous_index")
        data = json.loads(summary.read_bytes())
        index = folder / "frames.jsonl.gz"
        if index.is_symlink() or digest(index) != data["index_sha256"]:
            raise ValueError("index_mismatch")
    else:
        # Incomplete work is never visible as a published index. A failure
        # can be retried with a new private staging path.
        stage = folder.with_name(f".{source.stem}.pending-{secrets.token_hex(12)}")
        data = index_video(source, stage, row["duration_sec"])
        if (data["source_sha256"] != row["sha256"] or data["frame_count"] != row["packets"]):
            raise ValueError("frame_binding_mismatch")
        if folder.exists() or folder.is_symlink():
            raise FileExistsError("index_already_exists")
        stage.rename(folder)
    if (data["status"] != "decoded" or data["source_name"] != source.name
            or data["source_sha256"] != row["sha256"]
            or data["expected_seconds"] != row["duration_sec"]
            or data["frame_count"] != row["packets"]):
        raise ValueError("frame_binding_mismatch")
    return data["frame_count"]


def receipts(root, journals, allowed):
    for journal in journals:
        file = root / journal
        if not file.exists():
            continue
        if file.is_symlink() or not file.is_file():
            raise ValueError("invalid_receipt_file")
        with file.open(encoding="utf-8") as source:
            for line in source:
                if not line.endswith("\n"):
                    break
                row = json.loads(line)
                if row["status"] not in ("adopted", "downloaded", "verified_existing"):
                    continue
                if allowed is not None and row["bvid"] not in allowed:
                    continue
                yield row


def run(root, jobs, follow_idle, journal="all", selected=None):
    if root.resolve(strict=True) != root:
        raise ValueError("canonical_root_required")
    for name in ("frames", "frames-retry"):
        if (root / name).is_symlink():
            raise ValueError("unsafe_index_directory")
        (root / name).mkdir(exist_ok=True, mode=0o700)
    journals = {"all": ("sources.jsonl", "sources-supplement.jsonl"),
                "main": ("sources.jsonl",), "supplement": ("sources-supplement.jsonl",)}[journal]
    allowed = set(selected) if selected else None
    if (root / "candidates.jsonl").is_file():
        with (root / "candidates.jsonl").open(encoding="utf-8") as source:
            frozen = {json.loads(line)["bvid"] for line in source}
        allowed = frozen if allowed is None else frozen & allowed
    seen = {}
    failures = 0
    last_add = time.monotonic()
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as pool:
        pending = {}
        while True:
            for row in receipts(root, journals, allowed):
                path = row["path"]
                binding = row["cid"], row["sha256"]
                if path in seen:
                    if seen[path] != binding:
                        raise ValueError("conflicting_source_receipts")
                    continue
                seen[path] = binding
                pending[pool.submit(index_one, root, row)] = path
                last_add = time.monotonic()
            if not pending and time.monotonic()-last_add >= follow_idle:
                break
            if not pending:
                time.sleep(2)
                continue
            done, _ = concurrent.futures.wait(pending, timeout=4,
                return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                path = pending.pop(future)
                try:
                    print(path, "decoded", future.result(), flush=True)
                except Exception as exc:
                    failures += 1
                    print(path, "needs_review", type(exc).__name__, str(exc)[:120], flush=True)
    print("parts", len(seen), "unverified", failures, flush=True)
    return int(failures > 0)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    p.add_argument("--journal", choices=("all", "main", "supplement"), default="all")
    p.add_argument("--bvid", action="append", help="Limit processing to a selected BVID. Repeatable.")
    p.add_argument("--follow-idle", type=int, default=0, help="Wait for further receipts for this many seconds.")
    args = p.parse_args()
    if not 0 <= args.follow_idle <= 3600:
        p.error("follow-idle must be 0..3600 seconds")
    raise SystemExit(run(args.root, args.jobs, args.follow_idle, args.journal, args.bvid))
