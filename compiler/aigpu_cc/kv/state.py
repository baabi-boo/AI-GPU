# SPDX-License-Identifier: Apache-2.0
"""Immutable right-aligned KV buffers with exact lane reordering, eviction and rollback."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
from types import MappingProxyType

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.codec import encode_json
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..training.state import bind
from .config import MAX_POSITION, Spec, counts


def identity(record):
    return hashlib.sha256(encode_json(record)).hexdigest()


def _finite(name, tensor):
    data = np.frombuffer(tensor.data, dtype=storage_dtype(tensor.type.dtype))
    if tensor.type.dtype.value == "bf16":
        okay = ((data & 0x7f80) != 0x7f80).all()
    else:
        okay = np.isfinite(data).all()
    if not okay:
        raise InvalidIR(f"{name}: streaming attention requires finite components")


def _buffer(tensor):
    return np.frombuffer(tensor.data, dtype=storage_dtype(tensor.type.dtype)).reshape(tensor.type.shape)


def _checked_cache(spec, data, valid):
    buffers = bind(data, spec.cache, "attention cache")
    for name, tensor in buffers.items():
        _finite(name, tensor)
        if min(valid) == spec.capacity:
            continue
        words = _buffer(tensor)
        for index, n in enumerate(valid):
            # Only canonical +0 storage is valid outside the live suffix.
            if words[index, :, :spec.capacity-n].view("u1").any():
                raise InvalidIR(f"{name}: nonzero data in inactive cache prefix for lane {index}")
    return MappingProxyType(buffers)


def counter(spec, vector):
    return Tensor.from_array(np.asarray(vector, dtype="<i4"), spec.counter)


@dataclass(frozen=True, slots=True, init=False)
class State:
    """One KV snapshot with absolute next positions and first positions of each stream.

    The origin distinguishes a new sequence starting at a nonzero
    position from a rolling window whose earlier keys were evicted.
    """

    spec: Spec = field(repr=False)
    buffers: Mapping[str, Tensor] = field(repr=False)
    position: tuple[int, ...]
    origin: tuple[int, ...]
    valid: tuple[int, ...]
    digest: str

    def __init__(self, spec, buffers, position, *, origin=None):
        if type(spec) is not Spec:
            raise InvalidIR("expected a streaming attention specification")
        if origin is None:
            origin = (0,)*spec.batch
        first = counts(origin, spec.batch, MAX_POSITION, "stream origin")
        current = counts(position, spec.batch, MAX_POSITION, "absolute position")
        retained = tuple(min(spec.capacity, end-start) for start, end in zip(first, current, strict=True))
        if min(retained) < 0:
            raise InvalidIR("cache position precedes the start of a stream")
        data = _checked_cache(spec, buffers, retained)
        object.__setattr__(self, "spec", spec)
        object.__setattr__(self, "buffers", data)
        object.__setattr__(self, "origin", first)
        object.__setattr__(self, "position", current)
        object.__setattr__(self, "valid", retained)
        object.__setattr__(self, "digest", identity(self.describe()))

    @classmethod
    def empty(cls, spec, *, position=None):
        if type(spec) is not Spec:
            raise InvalidIR("expected a streaming attention specification")
        start = counts((0,)*spec.batch if position is None else position,
                       spec.batch, MAX_POSITION, "initial position")
        buffers = {key: Tensor(t, bytes(t.nbytes)) for key, t in spec.cache.items()}
        return cls(spec, buffers, start, origin=start)

    @property
    def inputs(self):
        return {**self.buffers, "valid": counter(self.spec, self.valid)}

    @property
    def evicted(self):
        return tuple(end-start-kept for start, end, kept in zip(self.origin, self.position, self.valid,
                                                              strict=True))

    def interval(self, lane):
        row = integer(lane, "cache lane", 0, self.spec.batch-1)
        end = self.position[row]
        return end-self.valid[row], end

    def view(self, lane, name):
        """Read a logical [KV heads, retained tokens, channels] array. Empty lanes are allowed."""
        if name not in ("past_key", "past_value"):
            raise InvalidIR("choose past_key or past_value")
        row = integer(lane, "cache lane", 0, self.spec.batch-1)
        return self.buffers[name].array()[row, :, self.spec.capacity-self.valid[row]:]

    def remap(self, parents):
        """Fork or compact beam lanes. A None parent starts a fresh sequence at zero."""
        if type(parents) not in (tuple, list) or len(parents) != self.spec.batch:
            raise InvalidIR("supply one parent per destination lane")
        ids = tuple(None if k is None else integer(k, "parent", 0, self.spec.batch-1) for k in parents)
        buffers = {}
        for name, tensor in self.buffers.items():
            source = _buffer(tensor)
            result = np.zeros_like(source)
            for lane, parent in enumerate(ids):
                if parent is not None:
                    result[lane] = source[parent]
            buffers[name] = Tensor(tensor.type, result.tobytes())

        def gather(vector):
            return tuple(0 if k is None else vector[k] for k in ids)
        return State(self.spec, buffers, gather(self.position), origin=gather(self.origin))

    def rewind(self, remove):
        """Rewind only if the full resulting retained history is still present."""
        drop = counts(remove, self.spec.batch, self.spec.capacity, "rewind count")
        if any(n > self.valid[i] or (n and self.position[i]-self.origin[i] > self.spec.capacity)
               for i, n in enumerate(drop)):
            raise InvalidIR("rewind would cross the retained prefix or need evicted keys")
        buffers = {}
        for name, tensor in self.buffers.items():
            source = _buffer(tensor)
            result = np.zeros_like(source)
            for i, n in enumerate(drop):
                result[i, :, n:] = source[i, :, :self.spec.capacity-n]
            buffers[name] = Tensor(tensor.type, result.tobytes())
        end = tuple(pos-d for pos, d in zip(self.position, drop, strict=True))
        return State(self.spec, buffers, end, origin=self.origin)

    def describe(self):
        return {
            "spec_sha256": self.spec.digest, "position": self.position, "origin": self.origin,
            "retained": self.valid, "evicted": self.evicted,
            "tensors": {k: value.digest() for k, value in self.buffers.items()},
        }
