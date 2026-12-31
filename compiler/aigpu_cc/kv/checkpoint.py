# SPDX-License-Identifier: Apache-2.0
"""Compact canonical cache snapshots with exact logical stream metadata."""

from __future__ import annotations

import hashlib

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..rv64 import repository
from .config import MAX_SPEC, Spec, counts
from .state import State, _buffer


FORMAT = "aigpu.kv.checkpoint.v1"
MANIFEST = "cache.json"
_LIMITS = {"layer.json": MAX_SPEC, "keys.bin": 32 << 20, "values.bin": 32 << 20}


def _compact(tensor, valid):
    words = _buffer(tensor)
    capacity = words.shape[2]
    return b"".join(words[i, :, capacity-n:].tobytes() for i, n in enumerate(valid))


def _restore(spec, valid, data):
    import numpy as np
    from ..ir.tensor import storage_dtype
    _, heads, capacity, width = spec.shape
    if len(data) != heads*width*sum(valid)*spec.dtype.bytes:
        raise InvalidIR("compact cache length differs from the retained token counts")
    storage = storage_dtype(spec.dtype)
    result = np.zeros(spec.shape, dtype=storage)
    source = np.frombuffer(data, dtype=storage)
    offset = 0
    for i, n in enumerate(valid):
        length = heads*n*width
        result[i, :, capacity-n:] = source[offset:offset+length].reshape(heads, n, width)
        offset += length
    return Tensor(spec, result.tobytes())


def save(state, path):
    if type(state) is not State:
        raise InvalidIR("expected a KV state")
    files = {
        "layer.json": state.spec.dumps(),
        "keys.bin": _compact(state.buffers["past_key"], state.valid),
        "values.bin": _compact(state.buffers["past_value"], state.valid),
    }
    manifest = repository.manifest_bytes(FORMAT, files, state.describe())
    repository.publish(repository.create(path), files, MANIFEST, manifest)
    return hashlib.sha256(manifest).hexdigest()


def load(path, *, expected_sha256=None, spec=None, max_bytes=64 << 20):
    """Regenerate zero padding, verify absolute positions and recheck the complete tensor digests."""
    integer(max_bytes, "cache storage bytes", 1, 64 << 20)
    files, raw, metadata = repository.collect(path, MANIFEST, FORMAT, _LIMITS,
                                              expected_sha256=expected_sha256)
    layer = Spec.loads(files["layer.json"])
    if spec is not None and (type(spec) is not Spec or layer != spec):
        raise InvalidIR("snapshot is for a different layer")
    if sum(t.nbytes for t in layer.cache.values()) > max_bytes:
        raise InvalidIR("reconstructed state exceeds the cache storage limit")
    valid = counts(metadata.get("retained"), layer.batch, layer.capacity, "retained lengths")
    if "origin" not in metadata or "position" not in metadata:
        raise InvalidIR("missing snapshot positions")
    data = {key: _restore(layer.cache[key], valid, files[member])
            for key, member in (("past_key", "keys.bin"), ("past_value", "values.bin"))}
    state = State(layer, data, metadata["position"], origin=metadata["origin"])
    canonical = {**files, "layer.json": layer.dumps()}
    if repository.manifest_bytes(FORMAT, canonical, state.describe()) != raw:
        raise InvalidIR("cache differs from canonical restoration")
    return state
