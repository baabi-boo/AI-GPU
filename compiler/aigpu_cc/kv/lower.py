# SPDX-License-Identifier: Apache-2.0
"""Emit a fixed-shape append, attention and conditional prefix commit graph."""

from __future__ import annotations

import numpy as np

from ..ir import Builder, DType, InvalidIR, Tensor, TensorType
from .config import Spec


def _positions(b, spec):
    """Current chunk starts at column capacity. Every lane is right aligned."""
    rows = b.op("arange", stop=spec.chunk)
    queries = b.op("reshape", rows, shape=(1, 1, spec.chunk, 1))
    columns = b.op("arange", stop=spec.columns)
    width = b.op("fill", shape=(), dtype="i32", value=spec.capacity)
    start = b.op("sub", width, "valid")
    offsets = b.op("reshape", start, shape=(spec.batch, 1, 1, 1))
    used = b.op("reshape", "active", shape=(spec.batch, 1, 1, 1))
    # Causality also excludes the inactive suffix for every active
    # query. The explicit mask suppresses padded queries themselves.
    valid = b.op("ge", columns, offsets)
    enabled = b.op("lt", queries, used)
    allowed = b.op("logical_and", valid, enabled, name="visible")
    if spec.slopes is None:
        return allowed
    scale = TensorType((1, spec.heads, 1, 1), DType.FP32)
    weights = Tensor.from_array(np.asarray(spec.slopes).reshape(scale.shape), scale)
    slopes = b.constant("slopes", weights)
    distance = b.op("sub", columns, b.op("add", queries, width))
    bias = b.op("mul", b.op("cast", distance, dtype="fp32"), slopes)
    blocked = b.constant("blocked", Tensor.from_array(float("-inf"), dtype=DType.FP32))
    return b.op("where", allowed, bias, blocked, name="score_bias")


def _rotation(b, source, rotary):
    if rotary is None:
        return source
    return b.op("rope", source, "cosine", "sine", width=rotary.width,
                interleaved=rotary.interleaved, name=f"rotated_{source}")


def _append(b, source, new):
    return b.op("concat", "past_"+source, new, axis=2, name="combined_"+source)


def _indices(b, spec):
    """Build one vector index per retained token, shared by all features and by K and V."""
    count = spec.batch*spec.kv_heads
    step = b.op("fill", shape=(), dtype="i32", value=spec.columns)
    bases = b.op("mul", b.op("arange", stop=count), step)
    grid = b.op("reshape", bases, shape=(spec.batch, spec.kv_heads, 1))
    shift = b.op("reshape", "accept", shape=(spec.batch, 1, 1))
    indices = b.op("arange", stop=spec.capacity)
    return b.op("add", b.op("add", grid, shift), indices, name="commit_rows")


def _commit(b, spec, name, values, rows):
    total = spec.batch*spec.kv_heads*spec.columns
    channels = b.type(values).shape[-1]
    flat = b.op("reshape", values, shape=(total, channels))
    return b.op("gather", flat, rows, axis=0, name="next_"+name)


def lower(spec):
    """One online-attention operator and compact vector cache gathers, without dynamic shapes."""
    if type(spec) is not Spec:
        raise InvalidIR("expected streaming attention geometry")
    b = Builder("kv_stream")
    for name, t in spec.inputs.items():
        b.input(name, t)
    mask = _positions(b, spec)
    query = _rotation(b, "query", spec.rotary)
    key = _append(b, "key", _rotation(b, "key", spec.rotary))
    value = _append(b, "value", "value")
    result = b.op("attention", query, key, value, mask, causal=True,
                  window_left=spec.history, scale=spec.scale, name="context")
    rows = _indices(b, spec)
    k = _commit(b, spec, "key", key, rows)
    v = _commit(b, spec, "value", value, rows)
    n = b.op("clamp", b.op("add", "valid", "accept"), minimum=0,
             maximum=spec.capacity, name="next_valid")
    graph = b.finish(result, k, v, n)
    if {key: graph.types[key] for key in graph.outputs} != spec.outputs:
        raise InvalidIR("KV lowering changed the state or context type")
    if graph.types[mask] != spec.mask:
        raise InvalidIR("KV mask lowering changed broadcast semantics")
    return graph
