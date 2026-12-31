# SPDX-License-Identifier: Apache-2.0
"""Per-program grouped-query attention, positional biases and rotary features."""

from __future__ import annotations

from dataclasses import dataclass

from aigpu_cc import DType
from aigpu_cc.ir.types import broadcast_shape

from .contracts import flag, integral, positive, require
from .emitter import Emitter, Value
from .index import Indices


@dataclass(frozen=True, slots=True)
class _Shape:
    """Normalize [Q,D], [H,Q,D] or [B,H,Q,D] without confusing B with program ID."""

    rank: int
    batches: int
    heads: int
    rows: int
    features: int
    token_major: bool

    @classmethod
    def parse(cls, block: Value, token_major: bool):
        rank = block.ndim
        require(2 <= rank <= 4, "attention blocks must have rank two to four")
        require(block.dtype.floating, "attention expects floating blocks")
        batches, heads, rows, features = (1,)*(4-rank)+block.shape
        if token_major and rank >= 3:
            heads, rows = rows, heads
        return cls(rank, batches, heads, rows, features, token_major)

    def canonical(self, emitter: Emitter, block: Value):
        """Collapse adjacent program and explicit batch axes before TensorIR attention."""
        name = block.name
        if self.token_major and self.rank >= 3:
            order = (*range(self.rank-2), self.rank-1, self.rank-2, self.rank)
            name = emitter.operation("transpose", name, axes=order)
        return emitter.reshape(name, (emitter.programs*self.batches, self.heads, self.rows, self.features))

    def output(self, emitter: Emitter, name: str):
        channels = emitter.type(name).shape[-1]
        target = (self.batches, self.heads, self.rows, channels)[4-self.rank:]
        name = emitter.reshape(name, (emitter.programs, *target))
        if self.token_major and self.rank >= 3:
            order = (*range(self.rank-2), self.rank-1, self.rank-2, self.rank)
            name = emitter.operation("transpose", name, axes=order)
        return emitter.value(name)

    def mask(self, emitter: Emitter, mask, columns: int):
        tensor = emitter.as_value(mask)
        require(tensor.dtype in (DType.BOOL, DType.FP32), "attention mask must be boolean or FP32")
        # The score axes always have Q and K last, even for token-major QKV streams.
        target = (self.batches, self.heads, self.rows, columns)
        require(tensor.ndim <= self.rank and broadcast_shape(tensor.shape, target) == target,
                "mask does not broadcast over the per-program score domain")
        # Materialize only a missing explicit batch. Heads, query rows
        # and keys retain their singleton dimensions through the lowering.
        name = emitter.align(tensor, 4)
        _, _, heads, rows, keys = emitter.type(name).shape
        name = emitter.broadcast(name, (emitter.programs, self.batches, heads, rows, keys))
        return emitter.reshape(name, (emitter.programs*self.batches, heads, rows, keys))


class Attention:
    def __init__(self, emit: Emitter, indices: Indices):
        self.emit = emit
        self.idx = indices

    def attention(self, query, key, value, mask=None, *, scale=None, causal=False,
                  window_left=-1, window_right=-1, token_major=False, empty="zero"):
        """One query row for each score softmax, with suffix-aligned causal positions."""
        e = self.emit
        inputs = tuple(e.as_value(x) for x in (query, key, value))
        order = flag(token_major, "token_major")
        shapes = tuple(_Shape.parse(x, order) for x in inputs)
        q, k, v = shapes
        require(q.rank == k.rank == v.rank, "all attention operands must have the same rank")
        require(q.batches == k.batches == v.batches, "attention batch counts differ")
        require(q.heads % k.heads == 0 and k.heads == v.heads, "invalid grouped-query head counts")
        require(q.features == k.features and k.rows == v.rows, "invalid attention contraction dimensions")
        require(type(empty) is str and empty in ("zero", "nan"), "empty must be 'zero' or 'nan'")
        controls = {
            "causal": flag(causal, "causal"),
            "window_left": integral(window_left, "window_left"),
            "window_right": integral(window_right, "window_right"),
        }
        if empty != "zero":
            controls["empty"] = empty
        if scale is not None:
            require(type(scale) in (int, float), "attention scale must be compile-time numeric")
            controls["scale"] = scale
        names = [shape.canonical(e, x) for shape, x in zip(shapes, inputs, strict=True)]
        if mask is not None:
            names.append(q.mask(e, mask, k.rows))
        return q.output(e, e.operation("attention", *names, **controls))

    def rope(self, x, cosine, sine, *, interleaved=False, width=None):
        """Rotate a prefix while preserving the untouched suffix and per-program axes."""
        e = self.emit
        source = e.as_value(x)
        require(source.ndim >= 1, "RoPE requires a feature axis")
        active = source.shape[-1] if width is None else positive(width, "rotary width")
        require(active % 2 == 0 and active <= source.shape[-1], "invalid rotary width")
        expected = (*source.shape[:-1], active//2)
        names = []
        for arg in cosine, sine:
            table = e.as_value(arg)
            require(broadcast_shape(table.shape, expected) == expected,
                    "rotary table does not broadcast over feature pairs")
            names.append(e.align(table, source.ndim))
        result = e.operation("rope", source.name, *names, width=active,
                             interleaved=flag(interleaved, "interleaved"))
        return e.value(result)

    def _indices(self, queries, keys):
        q = positive(queries, "query length")
        k = positive(keys, "key length")
        # Keys and queries have separate physical rows and common
        # suffix-aligned positions. Compute offsets before broadcasting.
        row = self.idx.arange(0, q).reshape((q, 1), self.emit.budget)
        column = self.idx.arange(0, k).reshape((1, k), self.emit.budget)
        center = self.idx.binary("add", row, k-q)
        return row, column, self.idx.binary("sub", column, center)

    def _limit(self, positions, length):
        """Apply a run-time prefix, independently for each supplied leading axis."""
        e = self.emit
        tensor = e.as_value(length)
        require(tensor.dtype is DType.I32 and tensor.ndim <= 2, "prefix lengths must be INT32 scalars or blocks")
        name = e.reshape(tensor.name, (e.programs, *tensor.shape, 1, 1))
        return e.elementwise("lt", e.as_value(positions), e.value(name))

    def attention_mask(self, queries, keys, *, causal=False, window_left=-1, window_right=-1,
                       query_length=None, key_length=None):
        """Build an explicit [Q,K] window with optional run-time active prefixes."""
        q, k, delta = self._indices(queries, keys)
        left = integral(window_left, "window_left")
        right = integral(window_right, "window_right")
        require(left >= -1 and right >= -1, "window extents must be nonnegative or -1")
        if flag(causal, "causal"):
            require(keys >= queries, "causal attention requires at least as many keys as queries")
            right = 0
        allowed = self.idx.expand(True, (queries, keys))
        if left >= 0:
            allowed = self.idx.binary("and", allowed, self.idx.binary("ge", delta, -left))
        if right >= 0:
            allowed = self.idx.binary("and", allowed, self.idx.binary("le", delta, right))
        if query_length is None and key_length is None:
            return allowed
        result = self.emit.as_value(allowed)
        for positions, length in ((q, query_length), (k, key_length)):
            if length is not None:
                result = self.emit.elementwise("logical_and", result, self._limit(positions, length))
        return result

    def alibi(self, slopes, queries, keys, *, symmetric=False):
        """Relative position slopes. Optional symmetric mode penalizes both tails."""
        e = self.emit
        tensor = e.as_value(slopes)
        require(tensor.dtype.floating and tensor.ndim <= 2, "expected floating scalar or per-head ALiBi slopes")
        _, _, distance = self._indices(queries, keys)
        if flag(symmetric, "symmetric"):
            distance = self.idx.unary("neg", self.idx.unary("abs", distance))
        shape = (e.programs, *tensor.shape, 1, 1)
        value = e.value(e.reshape(e.cast(tensor, DType.FP32).name, shape))
        return e.elementwise("mul", value, e.as_value(distance, DType.FP32))
