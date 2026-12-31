# SPDX-License-Identifier: Apache-2.0
"""Seal a complete multi-invocation response and bind its exact demultiplexing decisions."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..adapters.verify import digest
from ..bundle import publish_new, read_file
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..rv64.repository import MAX_MANIFEST


FORMAT = "aigpu.routing.response.v1"
MANIFEST = "response.json"


def _identity(record):
    return hashlib.sha256(encode_json(record)).hexdigest()


def _client(item, outputs):
    return {
        "key": item.key, "rows": item.rows, "arguments": digest(item.arguments),
        "routes": digest(item.routes), "outputs": digest(outputs),
    }


def _invocation(check):
    return {
        "request": check.request.digest, "module": check.module_sha256,
        "run": check.run_sha256, "check": _identity(check.describe()),
    }


def _sequence(items):
    """An ordered sequence of fixed-width digests keeps the manifest size bounded."""
    key = hashlib.sha256()
    for item in items:
        key.update(bytes.fromhex(_identity(item)))
    return key.hexdigest()


def encode(result):
    identities = (_client(item, result.outputs[item.key]) for item in result.schedule.items)
    record = {
        "format": FORMAT, "model": result.model.digest, "plan": result.model.plan.digest,
        "schedule": _identity(result.schedule.describe()), "clients": _sequence(identities),
        "calls": [_invocation(check) for check in result.checks],
    }
    payload = encode_json(record)
    if len(payload) > MAX_MANIFEST:
        raise InvalidIR("response metadata exceeds the manifest limit")
    return payload


def publish(root, result):
    """Publish the terminal marker only after every launch passed both reference checks."""
    if not all(c.module_sha256 is not None and c.run_sha256 is not None for c in result.checks):
        raise InvalidIR("only a complete native response can be sealed on disk")
    publish_new(Path(root)/MANIFEST, encode(result))


def read(directory, expected, schedule, model, module):
    """Reconstruct only deterministic batch paths, pinning each launch digest independently."""
    root = Path(directory).absolute()
    if type(expected) is not str:
        raise InvalidIR("provide the expected response digest")
    payload = read_file(root/MANIFEST, limit=MAX_MANIFEST)
    if hashlib.sha256(payload).hexdigest() != expected:
        raise InvalidIR("response differs from the pinned digest")
    record = decode_json(payload, limit=MAX_MANIFEST)
    if (type(record) is not dict or record.get("format") != FORMAT or record.get("model") != model.digest
            or record.get("plan") != model.plan.digest or record.get("schedule") != _identity(schedule.describe())):
        raise InvalidIR("response belongs to another deployment or packing decision")
    calls = record.get("calls")
    if type(calls) is not list or len(calls) != len(schedule.packs):
        raise InvalidIR("response has the wrong launch count")
    entries = {MANIFEST}
    pins = []
    module_id = module.digest()
    for i, call in enumerate(calls):
        if (type(call) is not dict or call.get("module") != module_id
                or type(call.get("run")) is not str or type(call.get("request")) is not str):
            raise InvalidIR(f"batch {i}: invalid response identity or different RV64 module")
        name = f"batch-{i}"
        entries.add(name)
        pins.append((root/name, call["request"], call["run"]))
    for path in root.iterdir():
        if path.name not in entries or path.is_symlink():
            raise InvalidIR(f"unexpected response member {path.name!r}")
        entries.remove(path.name)
    if entries:
        raise InvalidIR("response is missing a launch directory")
    return tuple(pins)
