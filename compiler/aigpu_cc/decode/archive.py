# SPDX-License-Identifier: Apache-2.0
"""Pinned directory envelopes for sequence owners, chronological buffers and device runs."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re

from .. import kv
from ..bundle import publish_new, read_file
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..rv64 import repository
from .plan import Plan
from .state import Lane, Snapshot, _restore


_CACHE = "aigpu.decode.cache.v1"


def pin(value, kind):
    if type(value) is not str or not re.fullmatch("[a-f0-9]{64}", value):
        raise InvalidIR(f"pin the {kind} using its SHA-256 digest")
    return value


def collect(directory, label, expected_sha256):
    """Require an externally supplied digest before interpreting the manifest."""
    expected = pin(expected_sha256, label)
    root = Path(directory).absolute()
    if root != root.resolve(strict=True) or not root.is_dir():
        raise InvalidIR("expected an unambiguous decoder artifact directory")
    raw = read_file(root/label, limit=repository.MAX_MANIFEST)
    if hashlib.sha256(raw).hexdigest() != expected:
        raise InvalidIR(f"{label}: digest differs from expected value")
    record = decode_json(raw, limit=repository.MAX_MANIFEST)
    if type(record) is not dict:
        raise InvalidIR("expected a decoder manifest object")
    return root, record


def members(root, names):
    remaining = set(names)
    for path in root.iterdir():
        if path.is_symlink() or path.name not in remaining:
            raise InvalidIR(f"unexpected decoder artifact member {path.name!r}")
        remaining.remove(path.name)
    if remaining:
        raise InvalidIR("incomplete decoder artifact")


def _manifest(state, cache_sha256):
    return encode_json({
        "format": _CACHE, "storage_sha256": cache_sha256, "snapshot_sha256": state.digest,
        **state.describe(),
    })


def save(state, directory):
    """Publish a compact KV checkpoint under a separately pinned sequence ownership record."""
    if type(state) is not Snapshot:
        raise InvalidIR("expected a decoder snapshot")
    root = repository.create(directory)
    inner = kv.save(state.cache, root/"kv")
    raw = _manifest(state, inner)
    publish_new(root/"owners.json", raw)
    return hashlib.sha256(raw).hexdigest()


def load(plan, directory, *, expected_sha256, max_bytes=64 << 20):
    """Restore exact bindings even when a later model will require one or more explicit resets."""
    if type(plan) is not Plan:
        raise InvalidIR("expected a decoder plan")
    root, meta = collect(directory, "owners.json", expected_sha256)
    members(root, ("kv", "owners.json"))
    if meta.get("format") != _CACHE or meta.get("plan_sha256") != plan.digest:
        raise InvalidIR("decoder checkpoint refers to a different program")
    records = meta.get("owners")
    if type(records) is not list or len(records) > plan.spec.batch:
        raise InvalidIR("checkpoint owner count exceeds the decoder batch")
    lanes = []
    for item in records:
        if type(item) is not dict or set(item) != set(Lane.__slots__):
            raise InvalidIR("invalid sequence owner record")
        lanes.append(Lane(**item))
    digest = pin(meta.get("storage_sha256"), "inner cache")
    cache = kv.load(root/"kv", expected_sha256=digest, spec=plan.spec, max_bytes=max_bytes)
    state = _restore(plan, cache, tuple(lanes))
    if hashlib.sha256(_manifest(state, digest)).hexdigest() != expected_sha256:
        raise InvalidIR("cache ownership differs from canonical restoration")
    return state
