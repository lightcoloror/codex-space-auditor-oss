"""Summarize a static directory, without collecting a session index."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

BUCKETS = ("sessions", "archived_sessions", "attachments")
MAX_LINE_BYTES = 1024 * 1024


class ScanLimitExceeded(RuntimeError):
    pass


DATA_IMAGE_PREFIX = "data:image/"


def iter_data_images(value: Any) -> Iterable[tuple[str, int]]:
    if isinstance(value, str):
        if value.startswith(DATA_IMAGE_PREFIX) and "," in value:
            encoded = value.split(",", 1)[1]
            if encoded:
                raw = encoded.encode("utf-8")
                yield hashlib.sha256(raw).hexdigest(), len(raw)
        return
    if isinstance(value, list):
        for item in value:
            yield from iter_data_images(item)
        return
    if isinstance(value, dict):
        for item in value.values():
            yield from iter_data_images(item)


def is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def bounded_files(root: Path, max_entries: int, max_bytes: int, skipped: Counter):
    """Share both limits across all buckets, including nested directories."""
    stack = []
    for name in BUCKETS:
        folder = root / name
        try:
            info = folder.lstat()
        except FileNotFoundError:
            continue
        if is_link(info) or not stat.S_ISDIR(info.st_mode):
            skipped["links_or_special"] += 1
        else:
            stack.append((name, folder))
    if not stack:
        raise ValueError("No recognized input directories")

    count = logical_bytes = 0
    while stack:
        bucket, current = stack.pop()
        # Refuse a directory replaced by a link since enumeration.
        info = current.lstat()
        if is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError("Input directory changed")
        with os.scandir(current) as entries:
            for entry in entries:
                count += 1
                if count > max_entries:
                    raise ScanLimitExceeded("entry_limit")
                path = Path(entry.path)
                info = path.lstat()  # DirEntry.stat omits the file index on some systems.
                if is_link(info):
                    skipped["links_or_special"] += 1
                elif stat.S_ISDIR(info.st_mode):
                    stack.append((bucket, path))
                elif stat.S_ISREG(info.st_mode):
                    logical_bytes += info.st_size
                    if logical_bytes > max_bytes:
                        raise ScanLimitExceeded("byte_limit")
                    yield bucket, path, info
                else:
                    skipped["links_or_special"] += 1


def session_records(path: Path, expected: os.stat_result):
    """Read a bounded JSONL stream only when explicitly requested."""
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(opened, expected) or opened.st_nlink != 1:
            raise ValueError("File changed")
        consumed = 0
        while line := stream.readline(MAX_LINE_BYTES + 1):
            consumed += len(line)
            if len(line) > MAX_LINE_BYTES or consumed > expected.st_size:
                raise ScanLimitExceeded("line_or_size_limit")
            if not line.strip():
                continue
            try:
                record = json.loads(line.decode("utf-8-sig"))
                if not isinstance(record, dict):
                    raise ValueError
                yield list(iter_data_images(record))
            except (ValueError, RecursionError):
                yield None
        if (
            consumed != expected.st_size
            or os.fstat(stream.fileno()).st_mtime_ns != expected.st_mtime_ns
        ):
            raise ValueError("File changed")


def audit(
    root: Path,
    *,
    images: bool = False,
    max_entries: int = 10000,
    max_bytes: int = 256 * 1024 * 1024,
    max_records: int = 50000,
) -> dict:
    """Return aggregate sizes and optional image statistics. Never return file names."""
    if any(type(n) is not int or n < 1 for n in (max_entries, max_bytes, max_records)):
        raise ValueError("Limits must be positive integers")
    root = Path(root).absolute()
    if any(is_link(p.lstat()) for p in (root, *root.parents)) or not root.is_dir():
        raise ValueError("Expected a plain directory")
    buckets = {k: {"files": 0, "logical_bytes": 0} for k in BUCKETS}
    skipped = Counter()
    seen = set()
    unique_bytes = 0
    image_stats = {"records": 0, "occurrences": 0, "encoded_bytes": 0}
    digests = {}
    for bucket, path, info in bounded_files(root, max_entries, max_bytes, skipped):
        buckets[bucket]["files"] += 1
        buckets[bucket]["logical_bytes"] += info.st_size
        identity = (info.st_dev, info.st_ino)
        if not info.st_ino:
            skipped["unavailable_file_id"] += 1
        elif identity not in seen:
            seen.add(identity)
            unique_bytes += info.st_size
        if not images or bucket == "attachments" or path.suffix.lower() != ".jsonl":
            continue
        if info.st_nlink != 1 or not info.st_ino:
            skipped["unread_session"] += 1
            continue
        for record in session_records(path, info):
            image_stats["records"] += 1
            if image_stats["records"] > max_records:
                raise ScanLimitExceeded("record_limit")
            if record is None:
                skipped["invalid_record"] += 1
                continue
            for digest, length in record:
                image_stats["occurrences"] += 1
                image_stats["encoded_bytes"] += length
                digests.setdefault(digest, length)
    image_stats["duplicate_encoded_bytes"] = image_stats["encoded_bytes"] - sum(digests.values())
    return {
        "buckets": buckets,
        "logical_bytes": sum(b["logical_bytes"] for b in buckets.values()),
        "unique_file_bytes": None if skipped["unavailable_file_id"] else unique_bytes,
        "images": image_stats if images else None,
        "skipped": dict(sorted(skipped.items())),
        "complete": not skipped,
    }
