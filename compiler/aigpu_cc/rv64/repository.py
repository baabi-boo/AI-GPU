# SPDX-License-Identifier: Apache-2.0
"""Private flat evidence directories with one canonical completion record."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
import os
import re
from typing import Mapping

from ..bundle import publish_new, read_file
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..ir.types import integer
from .build import sha256


MAX_MANIFEST = 32 << 20
MAX_FILES = 1024
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,254}")


def file_records(files: Mapping[str, bytes]) -> dict[str, dict]:
    return {k: {"bytes": len(v), "sha256": sha256(v)} for k, v in files.items()}


def manifest_bytes(kind: str, files: Mapping[str, bytes], content: dict) -> bytes:
    result = encode_json({"format": kind, "files": file_records(files), "content": content})
    if len(result) > MAX_MANIFEST:
        raise InvalidIR("native artifact metadata exceeds size limit")
    return result


def _tree(names) -> dict[str, set[str]]:
    tree = {"": set()}
    for name in names:
        if type(name) is not str:
            raise InvalidIR("artifact paths must be strings")
        parts = PurePosixPath(name).parts
        if (not 1 <= len(parts) <= 4 or "/".join(parts) != name
                or not all(_NAME.fullmatch(p) for p in parts)):
            raise InvalidIR(f"invalid artifact name {name!r}")
        for i, component in enumerate(parts):
            parent = "/".join(parts[:i])
            tree.setdefault(parent, set()).add(component)
    if len(names) > MAX_FILES or set(tree) & set(names):
        raise InvalidIR("inconsistent file collection")
    return tree


def create(path: str | Path) -> Path:
    root = Path(path).absolute()
    if root.parent.resolve(strict=True) != root.parent:
        raise InvalidIR("choose an unambiguous output directory")
    root.mkdir(mode=0o700)
    return root


def publish(root: Path, files: Mapping[str, bytes], label: str, manifest: bytes):
    if label in files:
        raise InvalidIR("repeated metadata filename")
    tree = _tree({*files, label})
    for prefix in sorted(tree):
        if prefix:
            (root / prefix).mkdir(mode=0o700)
    for name, data in files.items():
        publish_new(root / name, data)
    publish_new(root / label, manifest)


def _members(root: Path, names):
    tree = _tree(names)
    for prefix, expected in tree.items():
        actual = set()
        with os.scandir(root / prefix) as entries:
            for entry in entries:
                if entry.name not in expected or entry.is_symlink():
                    raise InvalidIR(f"unexpected artifact member {entry.name!r}")
                actual.add(entry.name)
        if actual != expected:
            raise InvalidIR(f"missing files under {prefix!r}: {sorted(expected - actual)}")


def collect(path: str | Path, label: str, kind: str, limits: Mapping[str, int], *,
            expected_sha256: str | None = None) -> tuple[dict[str, bytes], bytes, dict]:
    """Only the caller's compiled-in member list can select file paths."""
    root = Path(path).absolute()
    if root.resolve(strict=True) != root or not root.is_dir():
        raise InvalidIR("expected an unambiguous artifact directory")
    _members(root, {*limits, label})
    raw = read_file(root / label, limit=MAX_MANIFEST)
    if expected_sha256 is not None and sha256(raw) != expected_sha256:
        raise InvalidIR("artifact differs from supplied digest")
    envelope = decode_json(raw, limit=MAX_MANIFEST)
    if (type(envelope) is not dict or set(envelope) != {"format", "files", "content"}
            or envelope["format"] != kind or type(envelope["content"]) is not dict):
        raise InvalidIR(f"expected a {kind} manifest")
    records = envelope["files"]
    if type(records) is not dict or set(records) != set(limits):
        raise InvalidIR("inconsistent artifact file list")
    files = {}
    for name, limit in limits.items():
        record = records[name]
        if type(record) is not dict or set(record) != {"bytes", "sha256"}:
            raise InvalidIR(f"{name}: malformed file record")
        length = integer(record["bytes"], f"{name} length", 0, limit)
        payload = read_file(root / name, limit=length, exact=True)
        if sha256(payload) != record["sha256"]:
            raise InvalidIR(f"{name}: payload digest mismatch")
        files[name] = payload
    return files, raw, envelope["content"]
