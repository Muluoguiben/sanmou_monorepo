#!/usr/bin/env python3
"""Build the offline player catalogue from verified local video parts and PTS.

The frozen inventory controls membership. Only the two append-only collection
journals may have an unfinished last line. Reuse hashes only for unchanged local
files in the trusted dataset directory. --full-verify bypasses that cache.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from fractions import Fraction
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile


SUCCESS = {"adopted", "downloaded", "verified_existing"}
CLOCK = "window.SANMOU_CLOCK="
CATALOG = "window.SANMOU_CATALOG="
SCHEMA = "sanmou-gameplay-catalog-v1"


def signature(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or path.resolve(strict=True) != path):
        raise ValueError("unsafe_file")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def check_digest(path, expected, size, cached=None):
    before = signature(path)
    token = [expected, before]
    if type(size) is not int or size <= 0 or before[2] != size:
        raise ValueError("size_mismatch")
    if cached != token:
        with path.open("rb") as fp:
            if hashlib.file_digest(fp, "sha256").hexdigest() != expected or signature(path) != before:
                raise ValueError("hash_mismatch")
    return token


def read_json(path):
    signature(path)
    return json.loads(path.read_bytes())


def read_rows(path, *, journal=False):
    if journal and not path.exists():
        return
    signature(path)
    with path.open("rb") as source:
        for data in source:
            if journal and not data.endswith(b"\n"):
                break
            yield json.loads(data)


def publish(path, data, prefix="", *, readable=False):
    """Only replace a recognised generated file, never user files or links."""
    marker = (prefix or '{"schema":"' + SCHEMA + '"').encode()
    if path.exists() or path.is_symlink():
        signature(path)
        with path.open("rb") as fp:
            if fp.read(len(marker)) != marker:
                raise ValueError("foreign_output")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        if readable:
            # Keep the generated-file marker and put one observation per line.
            header = {k: v for k, v in data.items() if k != "windows"}
            body = json.dumps(header, separators=(",", ":"))[:-1] + ',"windows":[\n'
            body += ",\n".join(json.dumps(row, ensure_ascii=False, allow_nan=False)
                               for row in data["windows"]) + "\n]}"
        else:
            body = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        tmp.write((prefix + body + (";\n" if prefix else "\n")).encode("utf-8"))
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def inventory(root):
    candidates = {}
    for entry in read_rows(root / "candidates.jsonl"):
        bvid = entry["bvid"]
        if (not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid) or bvid in candidates
                or entry["category"] not in ("primary", "review")):
            raise ValueError("invalid_candidate")
        candidates[bvid] = entry
    parts, pages, cids = {}, defaultdict(list), set()
    for row in read_rows(root / "parts.jsonl"):
        bv, page, cid = row["bvid"], row["page"], row["cid"]
        c = candidates[bv]
        if (any(type(n) is not int or n <= 0 for n in (page, cid, row["duration_sec"], row["parts_total"]))
                or (bv, page) in parts or cid in cids or c["category"] != row["category"]
                or c.get("mid", row["mid"]) != row["mid"] or row["path"] != f"sources/{bv}-P{page:03d}.mp4"):
            raise ValueError("invalid_part")
        item = {k: row[k] for k in ("bvid", "page", "cid", "title", "part", "uploader",
                                      "mid", "published_at", "path", "duration_sec", "category")}
        item.update(url=f"https://www.bilibili.com/video/{bv}/?p={page}",
                    speed_hint=0.5 if row["uploader"] in ("谋圣卧龙", "谋生卧龙") else 1.5,
                    status="pending", windows=[], fps=None, frame_count=None, training_eligible=False)
        parts[bv, page] = item
        pages[bv].append((page, row["parts_total"]))
        cids.add(cid)
    for bv in candidates:
        group = pages[bv]
        if not group or sorted(group) != [(p + 1, len(group)) for p in range(len(group))]:
            raise ValueError("missing_part")
    return parts


def receipts(root, parts):
    good, failed = {}, set()
    for name in ("sources.jsonl", "sources-supplement.jsonl"):
        for row in read_rows(root / name, journal=True):
            key = row["bvid"], row.get("page")
            item = parts.get(key)
            if not item:
                continue
            if row["status"] == "failed":
                failed.add(key)
            if row["status"] not in SUCCESS:
                continue
            if any(row.get(k) != item[k] for k in ("cid", "path", "duration_sec")):
                failed.add(key)
                continue
            if key in good and any(good[key][k] != row[k] for k in ("sha256", "bytes", "packets")):
                raise ValueError("conflicting_receipts")
            good[key] = row
    return good, failed


def read_clock(index, summary):
    tb = Fraction(summary["time_base"])
    if tb <= 0:
        raise ValueError("invalid_time_base")
    pts = []
    with gzip.open(index, "rb") as fp:
        for line in fp:
            row = json.loads(line)
            t = row["pts"]
            if (type(t) is not int or row["i"] != len(pts) or (pts and t <= pts[-1])
                    or type(row["duration"]) is not int or row["duration"] <= 0):
                raise ValueError("invalid_index_timeline")
            pts.append(t)
    if (not pts or len(pts) != summary["frame_count"] or pts[-1] != summary["last_pts"]
            or pts[0] != summary.get("first_pts", 0)
            or abs(float((pts[-1] + row["duration"] - pts[0]) * tb) - summary["duration_sec"]) > 1e-6):
        raise ValueError("incomplete_index")
    return [t * tb.numerator / tb.denominator for t in pts]


def checked_review(path, item, summary, times):
    data = read_json(path)
    if (data.get("schema") != "sanmou-observation-review-v1"
            or data["training_eligible"] is not False or not data["windows"]
            or any(data[k] != item[k] for k in ("bvid", "page", "cid", "source_sha256", "frame_count"))
            or data["time_base"] != summary["time_base"]):
        raise ValueError("review_binding")
    windows, frames = [], set()
    count = item["frame_count"]
    # Every cell represents one displayed frame, including duplicates. Verify
    # evidence coverage separately from the selected native-size checks.
    pages = list(range((count + 1499) // 1500))
    if data["overview_grid_px"] != [48, 28] or data["overview_pages"] != pages:
        raise ValueError("review_pages")
    cursor = 0
    for block in data["coverage"]:
        last = block["last"]
        if (type(last) is not int or block["first"] != cursor or not cursor <= last < count
                or block["source_pages"] != list(range(cursor // 1500, last // 1500 + 1))
                or not isinstance(block["method"], str) or not block["method"].strip()):
            raise ValueError("review_coverage")
        cursor = last + 1
    if cursor != count:
        raise ValueError("review_incomplete")
    tb = float(Fraction(summary["time_base"]))
    for w in data["windows"]:
        a, b, ids = w["start_frame"], w["end_frame"], w["detail_frames"]
        if (type(a) is not int or type(b) is not int or not 0 <= a <= b < count
                or not ids or any(type(i) is not int or not a <= i <= b for i in ids)
                or w["detail_pts"] != [round(times[i] / tb) for i in ids]
                or w["training_eligible"] is not False or w.get("reviewed_action_label") is not None
                or not all(isinstance(w[k], str) for k in ("observed", "uncertain"))):
            raise ValueError("review_frame_range")
        frames.update(ids)
        end = times[b + 1] if b + 1 < count else times[0] + summary["duration_sec"]
        windows.append(dict(start_frame=a, end_frame=b, start_s=times[a], end_s=end,
                            detail_pts=w["detail_pts"], time_base=summary["time_base"],
                            detail_frames=ids, observed=w["observed"], uncertain=w["uncertain"]))
    if len(frames) != data["full_size_frames_checked"]:
        raise ValueError("review_count")
    return windows, len(frames)


def attach_index(root, stem, item, receipt, cached, entry):
    folder = next((root / rel / stem for rel in ("frames-retry", "frames")
                   if (root / rel / stem / "summary.json").exists()), None)
    if folder is None:
        return
    summary = read_json(folder / "summary.json")
    if (summary["schema"] != "sanmou-gameplay-frames-v1" or summary["status"] != "decoded"
            or summary["source_name"] != stem + ".mp4" or summary["index_file"] != "frames.jsonl.gz"
            or summary["source_sha256"] != receipt["sha256"] or summary["source_bytes"] != receipt["bytes"]
            or summary["frame_count"] != receipt["packets"] or summary["packet_count"] != receipt["packets"]
            or summary["expected_seconds"] != item["duration_sec"]):
        raise ValueError("index_binding")
    index = folder / "frames.jsonl.gz"
    stamp = check_digest(index, summary["index_sha256"], summary["index_bytes"], cached.get("index"))
    clock = root / "clocks" / (stem + ".js")
    review = root / "reviews" / (stem + ".json")
    key = [stamp, signature(folder / "summary.json")]
    if (clock.exists() and cached.get("clock") == [key, signature(clock)]):
        times = None
    else:
        times = read_clock(index, summary)
        publish(clock, dict(id=stem, times=times), CLOCK)
    entry.update(index=stamp, clock=[key, signature(clock)])
    item.update(status="indexed", frame_count=summary["frame_count"], fps=float(Fraction(summary["fps"])))
    if review.exists():
        if times is None:
            times = json.loads(clock.read_text()[len(CLOCK):].rstrip(";\n"))["times"]
        windows, checked = checked_review(review, item, summary, times)
        item.update(status="reviewed", windows=windows, full_size_frames_checked=checked)


def build(root, full_verify=False):
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("canonical_root_required")
    clocks = root / "clocks"
    clocks.mkdir(mode=0o700, exist_ok=True)
    if clocks.resolve(strict=True) != clocks:
        raise ValueError("unsafe_clock_directory")
    parts = inventory(root)
    good, failed = receipts(root, parts)
    cache = root / ".catalog-cache.json"
    previous = {} if full_verify or not cache.exists() else read_json(cache)["files"]
    entries, issues = {}, {}
    for key, item in parts.items():
        receipt = good.get(key)
        if not receipt:
            if key in failed:
                item["status"] = "failed"
            continue
        stem = Path(item["path"]).stem
        old = previous.get(stem, {})
        entry = {}
        try:
            entry["source"] = check_digest(root / item["path"], receipt["sha256"], receipt["bytes"],
                                           old.get("source"))
            item.update(status="downloaded", source_sha256=receipt["sha256"], bytes=receipt["bytes"])
            attach_index(root, stem, item, receipt, old, entry)
            entries[stem] = entry
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError, EOFError) as exc:
            if item["status"] == "pending":
                item["status"] = "failed"
            issues[stem] = type(exc).__name__
    rows = list(parts.values())
    now = datetime.now(timezone.utc).isoformat()
    stats = dict(schema=SCHEMA, updated_at=now, candidates=len({r["bvid"] for r in rows}),
                 parts=len(rows), uploaders=len({r["mid"] for r in rows}),
                 statuses=dict(Counter(r["status"] for r in rows)),
                 local_parts=sum("bytes" in r for r in rows), local_bytes=sum(r.get("bytes", 0) for r in rows),
                 local_seconds_by_page=sum(r["duration_sec"] for r in rows if "bytes" in r),
                 indexed_parts=sum(r["frame_count"] is not None for r in rows),
                 indexed_frames=sum(r["frame_count"] or 0 for r in rows),
                 overview_frames=sum(r["frame_count"] for r in rows if r["status"] == "reviewed"),
                 reviewed_uploaders=len({r["mid"] for r in rows if r["status"] == "reviewed"}),
                 reviewed_windows=sum(len(r["windows"]) for r in rows),
                 full_size_frames_checked=sum(r.get("full_size_frames_checked", 0) for r in rows),
                 training_eligible=False, issues=issues)
    publish(cache, dict(schema=SCHEMA, files=entries))
    observations = [dict(bvid=r["bvid"], page=r["page"], cid=r["cid"], uploader=r["uploader"],
                         source_sha256=r["source_sha256"], path=r["path"],
                         url=r["url"] + "&t=" + str(max(0, int(w["start_s"]))),
                         reviewed_action_label=None, training_eligible=False, **w)
                    for r in rows for w in sorted(r["windows"], key=lambda x: x["start_frame"])]
    publish(root / "observations.json", dict(schema=SCHEMA, updated_at=now,
                                             training_eligible=False, windows=observations),
            readable=True)
    publish(root / "catalog.js", dict(schema=SCHEMA, updated_at=now, items=rows), CATALOG)
    publish(root / "progress.json", stats)
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--full-verify", action="store_true")
    args = parser.parse_args()
    result = build(args.root, args.full_verify)
    print(json.dumps(result, ensure_ascii=False))
    if result["issues"]:
        raise SystemExit(1)
