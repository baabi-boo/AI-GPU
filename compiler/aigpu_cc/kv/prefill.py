# SPDX-License-Identifier: Apache-2.0
"""Prefill long ragged histories, join their contexts and switch to a short decode specialization."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from ..ir import InvalidIR, Tensor, TensorType
from ..ir.tensor import storage_dtype
from ..ir.types import MAX_DIM, integer
from ..training.data import signature
from ..training.state import bind
from .chunk import Chunk, _storage
from .config import MAX_POSITION, Spec, counts
from .plan import Plan
from .state import State, _buffer
from .stream import Limits, Result, Stream


def transfer(state, target):
    """Move a chronological suffix to a different fixed chunk size, layout or cache capacity.

    A capacity increase is legal if no required older token has been
    evicted. The target must keep the positional basis and visible
    window unchanged. KV buffers have their own row-major layout.
    """
    if type(state) is not State or type(target) is not Spec:
        raise InvalidIR("expected source cache and target streaming geometry")
    old = state.spec
    if target.history != old.history or replace(
            target, chunk=old.chunk, capacity=old.capacity, layout=old.layout) != old:
        raise InvalidIR("the new specialization changes attention semantics")
    if old.capacity == target.capacity:
        return State(target, state.buffers, state.position, origin=state.origin)
    retained = tuple(min(target.capacity, stop-start) for start, stop in zip(
        state.origin, state.position, strict=True))
    if any(need > have for need, have in zip(retained, state.valid, strict=True)):
        raise InvalidIR("target cache would require previously evicted tokens")
    output = {}
    for name, t in target.cache.items():
        source = _buffer(state.buffers[name])
        current = np.zeros(t.shape, dtype=storage_dtype(t.dtype))
        width = min(old.capacity, target.capacity)
        current[:, :, -width:] = source[:, :, -width:]
        output[name] = Tensor(t, current.tobytes())
    return State(target, output, state.position, origin=state.origin)


def _extend(t, tokens):
    return TensorType((*t.shape[:2], tokens, t.shape[3]), t.dtype, t.layout)


def _slice(tensor, target, start, end):
    data = _storage(tensor)
    physical = np.zeros(target.physical_shape, dtype=storage_dtype(target.dtype))
    logical = physical.transpose(target.storage_order)
    logical[:, :, :end-start] = data[:, :, start:end]
    return Tensor(target, physical.tobytes())


def _admit(plan, state, lengths, maximum, limits):
    spec = plan.spec
    active = counts(lengths, spec.batch, maximum, "prompt length")
    if max(active) == 0:
        raise InvalidIR("at least one prompt lane must be active")
    calls = (max(active)+spec.chunk-1)//spec.chunk
    limits.admit(plan, calls)
    # Include the assembled, padded context as well as the source
    # payloads. This preflight applies before loading checkpoint data.
    amount = sum(_extend(t, maximum).nbytes for t in (*spec.features.values(), spec.context))
    if amount+calls*plan.io_bytes > limits.max_bytes:
        raise InvalidIR("prompt, assembled output and stream exceed the prefill byte limit")
    if any(pos+n > MAX_POSITION for pos, n in zip(state.position, active, strict=True)):
        raise InvalidIR("prompt exceeds the position limit")
    return active


@dataclass(frozen=True, slots=True, init=False)
class Prefill:
    """Pack independent input prefixes into fixed-width calls using the same native graph."""

    stream: Stream = field(repr=False)
    lengths: tuple[int, ...]
    extent: int

    def __init__(self, plan, state, features, lengths, *, limits=Limits()):
        from collections.abc import Mapping
        if type(plan) is not Plan or type(state) is not State or plan.spec != state.spec:
            raise InvalidIR("expected matching plan and initial cache")
        if type(limits) is not Limits or not isinstance(features, Mapping):
            raise InvalidIR("expected a fixed prefill budget and feature mapping")
        query = features.get("query")
        if type(query) is not Tensor or query.type.rank != 4:
            raise InvalidIR("pass a rank-four query with the full prompt extent")
        extent = integer(query.type.shape[2], "prompt extent", 1, MAX_DIM)
        spec = plan.spec
        active = _admit(plan, state, lengths, extent, limits)
        types = {key: _extend(t, extent) for key, t in spec.features.items()}
        data = bind(features, types, "prompt")
        chunks = []
        for start in range(0, max(active), spec.chunk):
            end = min(start+spec.chunk, max(active))
            current = {k: _slice(data[k], t, start, end) for k, t in spec.features.items()}
            n = tuple(max(0, min(length-start, spec.chunk)) for length in active)
            chunks.append(Chunk(spec, current, active=n))
        object.__setattr__(self, "stream", Stream(plan, state, chunks, limits=limits))
        object.__setattr__(self, "extent", extent)
        object.__setattr__(self, "lengths", active)

    @classmethod
    def read(cls, plan, state, path, lengths, *, limits=Limits()):
        from ..frontend import checkpoint_types, read_checkpoint

        if (type(plan) is not Plan or type(state) is not State or state.spec != plan.spec
                or type(limits) is not Limits):
            raise InvalidIR("expected matching plan, cache and stream limits")
        types = plan.spec.features
        found = checkpoint_types(signature(types), path)
        if found["query"].rank != 4:
            raise InvalidIR("expected rank-four prompt projections")
        extent = found["query"].shape[2]
        expected = {key: _extend(t, extent) for key, t in types.items()}
        if expected != found:
            raise InvalidIR("only the time extent can change in a prompt checkpoint")
        _admit(plan, state, lengths, extent, limits)
        volume = sum(t.nbytes for t in expected.values())
        inputs = read_checkpoint(signature(expected), path, max_bytes=volume)
        return cls(plan, state, inputs, lengths, limits=limits)

    @property
    def context_type(self):
        return _extend(self.stream.plan.spec.context, self.extent)

    def assemble(self, result):
        """Recover the original padded extent, leaving each inactive query at zero."""
        if type(result) is not Result or result.stream.digest != self.stream.digest:
            raise InvalidIR("the response belongs to a different prompt")
        t = self.context_type
        buffer = np.zeros(t.shape, dtype=storage_dtype(t.dtype))
        start = 0
        for checked in result.steps:
            block = _storage(checked.context)
            end = min(self.extent, start+block.shape[2])
            buffer[:, :, start:end] = block[:, :, :end-start]
            start = end
        return Tensor(t, buffer.tobytes())

    def decode(self, result, plan):
        """Transfer the exact completed state to a compatible short-token program."""
        if type(result) is not Result or result.stream.digest != self.stream.digest or type(plan) is not Plan:
            raise InvalidIR("expected matching prefill output and a decode plan")
        return transfer(result.final, plan.spec)

    def describe(self):
        return {
            "lengths": self.lengths, "source_extent": self.extent,
            "output_bytes": self.context_type.nbytes,
            "unused_queries": sum(self.extent-n for n in self.lengths),
            "stream": self.stream.describe(),
        }
