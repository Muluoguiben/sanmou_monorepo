#!/usr/bin/env python3
"""Resume a frozen gameplay manifest without overwriting the first collector's log.

During a concurrent initial collection, --subset must name only BVIDs excluded
from that collector's entire input. Run once without --subset after it finishes
to verify all parts from both journals. Missing metadata remains pending.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import stat
import threading
import time

import requests

from collect_gameplay_sources import (
    Halt, PublicClient, Rejected, SUCCESS, candidates, check_existing,
    check_space, download,
)

RESERVE = 60 * 2**30
LIMIT = 40 * 10**9


def rows(path):
    with path.open(encoding="utf-8") as source:
        for line in source:
            if not line.endswith("\n"):
                raise ValueError("incomplete_journal_line")
            yield json.loads(line)


def plan(root, subset):
    allowed = dict(candidates(root / "candidates.jsonl", None, True))
    if subset is not None:
        selected = {item["bvid"] for item in rows(subset)}
        if not selected or not selected <= allowed.keys():
            raise ValueError("empty_or_unknown_subset")
        allowed = {b: category for b, category in allowed.items() if b in selected}
    by_bv = defaultdict(list)
    for row in rows(root / "parts.jsonl"):
        bvid = row["bvid"]
        if bvid not in allowed:
            continue
        page = row["page"]
        if (any(type(row[k]) is not int or row[k] <= 0
                for k in ("page", "cid", "duration_sec", "parts_total"))
                or row["path"] != f"sources/{bvid}-P{page:03d}.mp4"
                or row["category"] != allowed[bvid] or row["training_eligible"] is not False):
            raise ValueError("invalid_part")
        by_bv[bvid].append({k: row[k] for k in (
            "bvid", "page", "parts_total", "cid", "part", "category", "title",
            "uploader", "mid", "published_at", "duration_sec", "path", "training_eligible")})
    todo = []
    for bvid in sorted(allowed, key=lambda b: allowed[b] != "primary"):
        parts = by_bv.get(bvid, [])
        if not parts:
            continue
        if (len({p["cid"] for p in parts}) != len(parts)
                or any(p["parts_total"] != len(parts) or p["page"] != i
                       for i, p in enumerate(parts, 1))):
            raise ValueError("incomplete_or_duplicate_parts")
        for part in parts:
            part["url"] = f"https://www.bilibili.com/video/{bvid}/?p={part['page']}"
        todo.extend(parts)
    return todo, set(allowed) - by_bv.keys()


class Gate:
    """Serialize request starts and reserve full track sizes before reading bytes."""
    def __init__(self, media, limit=LIMIT, interval=1.0):
        self.media = media
        self.left = limit
        self.interval = interval
        self.next_start = 0.
        self.in_flight = 0
        self.lock = threading.Lock()
        self.stopped = threading.Event()


class LimitedClient(PublicClient):
    def __init__(self, session, gate):
        super().__init__(session, 0.)
        self.gate = gate
        self.reserved = 0

    def get(self, url, bvid, **kwargs):
        gate = self.gate
        with gate.lock:
            if gate.stopped.is_set():
                raise Halt("batch_paused")
            # The previous media response, if any, has closed before a fallback.
            gate.in_flight -= self.reserved
            self.reserved = 0
            time.sleep(max(0., gate.next_start - time.monotonic()))
            gate.next_start = time.monotonic() + gate.interval
            response = None
            try:
                response = super().get(url, bvid, **kwargs)
                if kwargs.get("stream"):
                    length = int(response.headers.get("Content-Length", 0))
                    if length <= 0:
                        raise Rejected("unknown_or_partial_length")
                    if length > gate.left:
                        raise Halt("download_limit")
                    check_space(gate.media, gate.in_flight + length, RESERVE)
                    gate.in_flight += length
                    self.reserved = length
                    # A failed or partial CDN attempt consumes its full reservation.
                    gate.left -= length
                return response
            except Exception as exc:
                if response is not None:
                    response.close()
                if isinstance(exc, Halt):
                    gate.stopped.set()
                raise

    def release(self):
        with self.gate.lock:
            self.gate.in_flight -= self.reserved
            self.reserved = 0


def fetch(root, part, gate):
    with requests.Session() as session:
        client = LimitedClient(session, gate)
        try:
            return download(client, part, root / part["path"], [LIMIT], RESERVE, 480)
        except requests.RequestException:
            return dict(status="failed", error="network_error")
        except (Halt, OSError) as exc:
            gate.stopped.set()
            return dict(status="failed", error=str(exc) if isinstance(exc, Halt) else "local_io_error")
        except Rejected as exc:
            return dict(status="failed", error=str(exc))
        except (KeyError, TypeError, ValueError):
            return dict(status="failed", error="transfer_error")
        finally:
            client.release()


def run(root, workers, subset):
    root = root.absolute()
    media = root / "sources"
    if (root.resolve(strict=True) != root or media.resolve(strict=True) != media
            or not media.is_dir() or media.stat().st_uid != os.getuid() or media.stat().st_mode & 0o077):
        raise ValueError("private_sources_directory_required")
    parts, missing = plan(root, subset)
    main_path = root / "sources.jsonl"
    path = root / "sources-supplement.jsonl"
    with main_path.open("rb") as main, os.fdopen(
        os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600),
        "a+", encoding="utf-8",
    ) as journal:
        info = os.fstat(journal.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077
                or info.st_uid != os.getuid()):
            raise ValueError("unsafe_supplement_journal")
        fcntl.flock(journal, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            fcntl.flock(main, fcntl.LOCK_SH | fcntl.LOCK_NB)
            concurrent_main = False
        except BlockingIOError:
            if subset is None:
                raise ValueError("active_primary_requires_disjoint_subset") from None
            concurrent_main = True
        receipts = {}
        selected = {p["bvid"] for p in parts}
        for source in (main_path, path):
            for record in rows(source):
                if concurrent_main and source == main_path and record["bvid"] in selected:
                    raise ValueError("overlap_with_active_primary")
                if record["status"] in SUCCESS:
                    receipts[record["path"]] = record

        gate = Gate(media)
        counts = Counter()
        def emit(part, result):
            item = {**part, **result, "collected_at": datetime.now(timezone.utc).isoformat()}
            journal.write(json.dumps(item, ensure_ascii=False, allow_nan=False) + "\n")
            journal.flush()
            os.fsync(journal.fileno())
            counts[result["status"]] += 1
            print(part["bvid"], part["page"], result["status"], result.get("error", ""), flush=True)

        def jobs():
            for part in parts:
                target = root / part["path"]
                if target.exists() or target.is_symlink():
                    try:
                        check_existing(target, part, receipts.get(part["path"]), False)
                    except (KeyError, OSError, Rejected):
                        emit(part, dict(status="failed", error="unverified_existing_file"))
                    else:
                        counts["verified_existing"] += 1
                else:
                    yield part

        pending = {}
        it = jobs()
        print("planned_parts", len(parts), "missing_metadata", len(missing), flush=True)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while True:
                while len(pending) < workers and not gate.stopped.is_set():
                    part = next(it, None)
                    if part is None:
                        break
                    pending[pool.submit(fetch, root, part, gate)] = part
                if not pending:
                    break
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    emit(pending.pop(future), future.result())
        print(json.dumps(dict(counts=counts, missing_bvids=sorted(missing),
                              halted=gate.stopped.is_set(), unprocessed=len(parts)-sum(counts.values()))),
              flush=True)
        return 2 if gate.stopped.is_set() else int(bool(counts["failed"] or missing))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=(1, 2), default=2)
    parser.add_argument("--subset", type=Path, help="Disjoint BVID JSONL for concurrent intake")
    arg = parser.parse_args()
    try:
        raise SystemExit(run(arg.root, arg.workers, arg.subset))
    except Exception as exc:
        print("intake_error", type(exc).__name__, flush=True)
        raise SystemExit(2)
