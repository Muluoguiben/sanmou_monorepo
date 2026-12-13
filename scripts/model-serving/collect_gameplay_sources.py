#!/usr/bin/env python3
"""Collect public Bilibili gameplay video tracks, one part at a time.

Input is curated JSONL (bvid, category=primary|review). No cookies, subtitles,
audio, QA publication or training labels. Re-run to retry incomplete parts;
sources.jsonl is an append-only attempt log. For a frozen candidate list,
--skip-verified rehashes all parts covered by a completed view snapshot
locally. Omit it when checking for new parts added since that snapshot.
Requires requests and PyAV.
"""
from __future__ import annotations

import argparse
import collections
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time
from urllib.parse import urlsplit

import requests


class Rejected(Exception):
    """Only fixed error codes may enter the log. Never stringify HTTP errors."""


class Halt(Rejected):
    """Rate limit, access restriction or exhausted local budget."""


def candidates(path, selected, include_review):
    seen = set()
    with path.open(encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            item = json.loads(line)
            bvid, category = item["bvid"], item["category"]
            if not re.fullmatch(r"BV[A-Za-z0-9]{10}", bvid) or category not in ("primary", "review"):
                raise ValueError("invalid_candidate")
            if selected and bvid not in selected:
                continue
            if category == "review" and not include_review:
                continue
            if bvid not in seen:
                seen.add(bvid)
                yield bvid, category


def parts(data, bvid, category):
    pages = data["pages"]
    if (data["bvid"] != bvid or not pages or data["videos"] != len(pages)
            or data["cid"] != pages[0]["cid"] or not data["title"] or not data["owner"]["name"]):
        raise Rejected("view_mismatch")
    seen = set()
    rows = []
    for number, page in enumerate(pages, 1):
        cid, duration = page["cid"], page["duration"]
        if (page["page"] != number or type(cid) is not int or cid <= 0 or cid in seen
                or type(duration) is not int or duration <= 0):
            raise Rejected("invalid_parts")
        seen.add(cid)
        rows.append(dict(
            bvid=bvid, page=number, part_count=len(pages), cid=cid, part=page["part"], category=category,
            title=data["title"], uploader=data["owner"]["name"], mid=data["owner"]["mid"],
            published_at=datetime.fromtimestamp(data["pubdate"], timezone.utc).isoformat(),
            duration_sec=duration, url=f"https://www.bilibili.com/video/{bvid}/?p={number}",
            path=f"sources/{bvid}-P{number:03d}.mp4", training_eligible=False,
        ))
    return rows


def valid_media_url(url, cid):
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname is not None
                and parsed.hostname.endswith((".bilivideo.com", ".bilivideo.cn"))
                and not parsed.username and not parsed.password and parsed.port in (None, 443)
                and not parsed.fragment and f"/{cid}/" in parsed.path)
    except (TypeError, ValueError):
        return False


def tracks(data, part, max_height):
    # Follow qa_agent.video.video_download's base/backup selection. That
    # metadata workflow requires a login cookie and takes the lowest quality;
    # here retain the highest public resolution up to the requested ceiling.
    if abs(data["timelength"] / 1000 - part["duration_sec"]) > 2:
        raise Rejected("duration_mismatch")
    videos = data.get("dash", {}).get("video", [])
    for track in sorted(videos, key=lambda t: (-t["height"], not t["codecs"].startswith("avc"))):
        if track["height"] > max_height:
            continue
        for url in [track.get("baseUrl") or track.get("base_url"),
                    *(track.get("backupUrl") or track.get("backup_url") or [])]:
            if url and valid_media_url(url, part["cid"]):
                yield url


class PublicClient:
    def __init__(self, session, interval):
        self.session = session
        self.session.trust_env = False
        self.interval = interval
        self.previous = 0.

    def get(self, url, bvid, **kwargs):
        time.sleep(max(0, self.previous + self.interval - time.monotonic()))
        self.previous = time.monotonic()
        self.session.cookies.clear()
        response = self.session.get(url, headers={
            "Referer": f"https://www.bilibili.com/video/{bvid}/",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
            "Accept-Encoding": "identity",
        }, timeout=(10, 45), allow_redirects=False, **kwargs)
        if response.status_code != 200:
            response.close()
            error = Halt if response.status_code in (401, 403, 412, 429) else Rejected
            raise error(f"http_{response.status_code}")
        return response

    def metadata(self, endpoint, video_id, **params):
        with self.get("https://api.bilibili.com/x/" + endpoint, video_id,
                      params={"bvid": video_id, **params}) as response:
            payload = response.json()
        code = payload["code"]
        if type(code) is not int or code != 0:
            if code in (-101, -352, -403, -412, -509, -799, -401):
                raise Halt("access_restricted")
            raise Rejected("metadata_unavailable")
        return payload["data"]


def inspect_mp4(path, expected_seconds):
    import av

    # Demux the whole file, including fragmented MP4 where stream.frames
    # can be zero. Full frame decoding and semantic review happen separately.
    with av.open(str(path), format="mp4", options={"enable_drefs": "0"}) as container:
        if len(container.streams.video) != 1 or container.streams.audio:
            raise Rejected("expected_video_track_only")
        stream = container.streams.video[0]
        first = last = None
        count = 0
        for packet in container.demux(stream):
            if packet.size == 0:
                continue
            if packet.is_corrupt or packet.pts is None:
                raise Rejected("bad_packet")
            start = packet.pts
            end = start + (packet.duration or 0)
            first = start if first is None else min(first, start)
            last = end if last is None else max(last, end)
            count += 1
        duration = float((last - first) * stream.time_base) if count else 0
        if not duration or abs(duration - expected_seconds) > 2:
            raise Rejected("incomplete_media")
        return dict(width=stream.codec_context.width, height=stream.codec_context.height,
                    codec=stream.codec_context.name, packets=count, media_seconds=duration)


def check_space(root, count, reserve):
    if shutil.disk_usage(root).free < reserve + count:
        raise Halt("disk_reserve")


def download(client, row, target, budget, reserve, max_height):
    data = client.metadata("player/playurl", row["bvid"], cid=row["cid"], fnval=80, fourk=1)
    reason = "no_public_track"
    for url in tracks(data, row, max_height):
        try:
            with client.get(url, row["bvid"], stream=True) as response:
                length = int(response.headers.get("Content-Length", "0"))
                if length <= 0 or response.headers.get("Content-Range"):
                    raise Rejected("unknown_or_partial_length")
                if length > budget[0]:
                    raise Halt("download_limit")
                check_space(target.parent, length, reserve)
                with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".partial") as tmp:
                    digest = hashlib.sha256()
                    total = 0
                    for block in response.iter_content(512 * 1024):
                        total += len(block)
                        budget[0] -= len(block)
                        if total > length:
                            raise Rejected("excess_media")
                        check_space(target.parent, len(block), reserve)
                        tmp.write(block)
                        digest.update(block)
                    if total != length:
                        raise Rejected("incomplete_transfer")
                    tmp.flush()
                    os.fsync(tmp.fileno())
                    info = inspect_mp4(tmp.name, row["duration_sec"])
                    os.link(tmp.name, target, follow_symlinks=False)
                    return dict(status="downloaded", bytes=total, sha256=digest.hexdigest(), **info)
        except Halt:
            raise
        except Rejected as exc:
            reason = str(exc)
        except requests.RequestException:
            reason = "network_error"
    raise Rejected(reason)


def file_digest(target):
    with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Rejected("unsafe_existing_file")
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        current = target.lstat()
        if (not os.path.samestat(info, current) or current.st_nlink != 1
                or (info.st_size, info.st_mtime_ns, info.st_ctime_ns) !=
                (current.st_size, current.st_mtime_ns, current.st_ctime_ns)):
            raise Rejected("file_changed_during_verification")
    return digest, info.st_size


def check_existing(target, row, receipt, adopt):
    if receipt is None and not adopt:
        raise Rejected("untracked_existing_file")
    digest, size = file_digest(target)
    if receipt:
        if (any(receipt[k] != row[k] for k in ("bvid", "page", "cid", "duration_sec", "path"))
                or (receipt["sha256"], receipt["bytes"]) != (digest, size)):
            raise Rejected("existing_mismatch")
        # Never propagate stale view metadata or a previous completion seal.
        result = {k: receipt[k] for k in ("sha256", "bytes", "width", "height", "codec",
                                         "packets", "media_seconds") if k in receipt}
        if receipt.get("origin") == "local_unattested" or receipt["status"] == "adopted":
            result["origin"] = "local_unattested"
        return dict(status="verified_existing", **result)
    return dict(status="adopted", bytes=size, sha256=digest, origin="local_unattested",
                **inspect_mp4(target, row["duration_sec"]))


SUCCESS = {"downloaded", "verified_existing", "adopted"}


def seal(rows):
    # A digest of a single complete view attempt, not of mixed historical rows.
    data = [{k: v for k, v in row.items() if k not in ("collected_at", "complete_sha256")}
            for row in rows]
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def verified_snapshot(root, bvid, category, rows):
    if not rows or not rows[-1].get("complete_sha256"):
        return False
    try:
        if rows[-1]["complete_sha256"] != seal(rows):
            return False
        cids = set()
        for page, row in enumerate(rows, 1):
            path = f"sources/{bvid}-P{page:03d}.mp4"
            if (row["bvid"] != bvid or row["category"] != category or row["status"] not in SUCCESS
                    or row["training_eligible"] is not False or row["path"] != path
                    or type(row["page"]) is not int or row["page"] != page
                    or type(row["part_count"]) is not int or row["part_count"] != len(rows)
                    or type(row["cid"]) is not int or row["cid"] <= 0 or row["cid"] in cids
                    or type(row["bytes"]) is not int or row["bytes"] <= 0
                    or type(row["duration_sec"]) is not int or row["duration_sec"] <= 0
                    or file_digest(root / path) != (row["sha256"], row["bytes"])):
                return False
            cids.add(row["cid"])
    except (KeyError, TypeError, ValueError, OSError, Rejected):
        return False
    return True


def freeze_parts(root, wanted):
    """Export complete part groups from a metadata pass, never mixed attempts."""
    path = root / "sources.jsonl"
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing_journal")
    groups = {}
    with path.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            bv = row["bvid"]
            if bv not in wanted:
                continue
            if row.get("page") in (None, 1):
                groups[bv] = []
            groups.setdefault(bv, []).append(row)
    result, seen = [], set()
    for bv, category in wanted.items():
        group = groups.get(bv)
        if not group:
            raise ValueError("missing_metadata")
        for number, row in enumerate(group, 1):
            if (row["status"] not in SUCCESS | {"metadata_only"} or row["category"] != category
                    or row["page"] != number or row["part_count"] != len(group)
                    or row["cid"] in seen or row["training_eligible"] is not False
                    or row["path"] != f"sources/{bv}-P{number:03d}.mp4"):
                raise ValueError("incomplete_group")
            seen.add(row["cid"])
            part = {k: row[k] for k in ("bvid", "page", "part", "cid", "category", "title",
                    "uploader", "mid", "published_at", "duration_sec", "url", "path", "training_eligible")}
            result.append(dict(part, parts_total=len(group)))
    if not result:
        raise ValueError("empty_inventory")
    with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8") as tmp:
        for part in result:
            tmp.write(json.dumps(part, ensure_ascii=False) + "\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, root / "parts.jsonl", follow_symlinks=False)


def collect(args, client):
    root = args.output.absolute()
    if root.resolve() != root:
        raise ValueError("canonical_output_required")
    media = root / "sources"
    media.mkdir(mode=0o700, parents=True, exist_ok=True)
    if media.is_symlink() or media.stat().st_uid != os.getuid() or media.stat().st_mode & 0o077:
        raise ValueError("private_sources_directory_required")
    index = root / "sources.jsonl"
    fd = os.open(index, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    counts = collections.Counter()
    budget = [args.max_bytes]
    with os.fdopen(fd, "a+", encoding="utf-8") as out:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not stat.S_ISREG(os.fstat(fd).st_mode) or os.fstat(fd).st_nlink != 1:
            raise ValueError("unsafe_index")
        out.seek(0)
        receipts = {}
        latest = {}
        for line in out:
            x = json.loads(line)
            if x.get("page") in (None, 1):
                latest[x["bvid"]] = []
            latest.setdefault(x["bvid"], []).append(x)
            if x["status"] in SUCCESS:
                receipts[x["path"]] = x

        def record(item):
            item["collected_at"] = datetime.now(timezone.utc).isoformat()
            out.write(json.dumps(item, ensure_ascii=False, allow_nan=False) + "\n")
            out.flush()
            os.fsync(fd)
            counts[item["status"]] += 1
            print(item["bvid"], item.get("page"), item["status"], item.get("error", ""), flush=True)

        attempted = 0
        for bvid, category in candidates(args.candidates, args.bvid, args.include_review):
            if attempted >= args.max_parts:
                break
            if (args.skip_verified and not args.metadata_only
                    and verified_snapshot(root, bvid, category, latest.get(bvid))):
                print(bvid, "skipped_verified", len(latest[bvid]), flush=True)
                continue
            row = dict(bvid=bvid, category=category, training_eligible=False)
            try:
                data = client.metadata("web-interface/view", bvid)
                rows = parts(data, bvid, category)
            except (Rejected, requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
                record({**row, "status":"failed", "error":str(exc) if isinstance(exc, Rejected) else "view_error"})
                if isinstance(exc, Halt):
                    return 2
                attempted += 1
                continue
            completed = []
            for row in rows:
                target = root / row["path"]
                prior = receipts.get(row["path"])
                if attempted >= args.max_parts:
                    break
                if prior is None or not target.exists():
                    attempted += 1
                try:
                    if args.metadata_only:
                        result = dict(status="metadata_only")
                    elif target.exists() or target.is_symlink():
                        result = check_existing(target, row, prior, args.adopt_existing)
                    else:
                        result = download(client, row, target, budget, args.reserve_gib * 2**30, args.max_height)
                except (Rejected, requests.RequestException, ValueError, KeyError, TypeError, OSError) as exc:
                    result = dict(status="failed", error=str(exc) if isinstance(exc, Rejected) else "media_error")
                    if isinstance(exc, Halt):
                        record({**row, **result})
                        return 2
                item = {**row, **result}
                if result["status"] in SUCCESS:
                    completed.append(item)
                    if len(completed) == len(rows):
                        item["complete_sha256"] = seal(completed)
                record(item)
    return 1 if counts["failed"] else 0


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--candidates", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--bvid", action="append")
    p.add_argument("--include-review", action="store_true")
    p.add_argument("--adopt-existing", action="store_true")
    p.add_argument("--metadata-only", action="store_true")
    p.add_argument("--freeze-parts", action="store_true",
                   help="After collection, write parts.jsonl once for the whole input inventory")
    p.add_argument("--skip-verified", action="store_true",
                   help="For a frozen list, skip a full sealed BVID after rehashing all local parts")
    p.add_argument("--max-parts", type=int, default=10)
    p.add_argument("--max-bytes", type=int, default=2 * 2**30)
    p.add_argument("--reserve-gib", type=int, default=20)
    p.add_argument("--interval", type=float, default=1.5)
    p.add_argument("--max-height", type=int, default=480)
    return p


if __name__ == "__main__":
    args = parser().parse_args()
    if min(args.max_parts, args.max_bytes, args.reserve_gib, args.max_height) <= 0 or not math.isfinite(args.interval) or args.interval < 1:
        raise SystemExit("invalid limits or request interval below 1 second")
    if args.freeze_parts and (args.bvid or not args.include_review or
            args.candidates.resolve() != args.output.resolve() / "candidates.jsonl"):
        raise SystemExit("freezing requires --include-review and OUTPUT/candidates.jsonl without --bvid")
    with requests.Session() as session:
        result = collect(args, PublicClient(session, args.interval))
        if not result and args.freeze_parts:
            freeze_parts(args.output.absolute(), dict(candidates(args.candidates, None, True)))
        raise SystemExit(result)
