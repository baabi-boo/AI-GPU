# SPDX-License-Identifier: Apache-2.0
"""Physical layouts for packed self-attention and tensor-parallel shards."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import NamedTuple

import torch

from ..kernels.execution import check, dims, integer
from ..nn.base import boolean


class Streams(NamedTuple):
    query: torch.Tensor
    key: torch.Tensor
    value: torch.Tensor


def _axis(tensor, axis):
    shape = dims(tensor, "packed projection")
    return integer(axis, "packed axis", -len(shape), len(shape) - 1) % len(shape)


@dataclass(frozen=True, slots=True)
class Layout:
    """Query and KV head counts, key and value widths, and channel order.

    By default the storage consists of all query rows, all key rows and
    all value rows. In grouped storage each KV head follows the queries
    that share it, then the corresponding value head. Packing also works
    on a projection's output feature axis and on the optimizer's moments.
    """

    heads: int
    kv_heads: int
    width: int
    values: int | None = None
    grouped: bool = False

    def __post_init__(self):
        integer(self.heads, "query heads")
        integer(self.kv_heads, "key heads")
        check(self.heads % self.kv_heads == 0, "each KV group must have the same number of queries")
        integer(self.width, "query width")
        if self.values is None:
            object.__setattr__(self, "values", self.width)
        integer(self.values, "value width")
        boolean(self.grouped, "grouped")
        integer(self.channels, "packed channels")

    @property
    def ratio(self):
        return self.heads // self.kv_heads

    @property
    def lengths(self):
        return self.heads * self.width, self.kv_heads * self.width, self.kv_heads * self.values

    @property
    def channels(self):
        return sum(self.lengths)

    @property
    def attention_width(self):
        return self.heads * self.values

    @property
    def group_widths(self):
        return self.ratio * self.width, self.width, self.values

    def _check(self, streams, axis):
        index = _axis(streams.query, axis)
        source = streams.query
        for name, plane, extent in zip(Streams._fields, streams, self.lengths, strict=True):
            shape = dims(plane, name, minimum=source.ndim, maximum=source.ndim)
            check(plane.dtype == source.dtype and plane.device == source.device,
                  "all streams must have matching dtype and device")
            expected = (*source.shape[:index], extent, *source.shape[index + 1:])
            check(shape == expected, f"{name} shape {shape} differs from {expected}")
        return index

    def pack(self, query, key, value, *, axis=-1):
        """Concatenate three projections or activations, with autograd support."""
        tensors = Streams(query, key, value)
        index = self._check(tensors, axis)
        if not self.grouped:
            return torch.cat(tensors, dim=index)
        blocks = [v.unflatten(index, (self.kv_heads, n))
                  for v, n in zip(tensors, self.group_widths, strict=True)]
        return torch.cat(blocks, dim=index + 1).flatten(index, index + 1)

    def unpack(self, tensor, *, axis=-1):
        """Return flat per-stream tensors. These can be views of the input."""
        index = _axis(tensor, axis)
        check(tensor.size(index) == self.channels, "packed axis has the wrong length")
        if not self.grouped:
            return Streams(*tensor.split(self.lengths, dim=index))
        groups = tensor.unflatten(index, (self.kv_heads, sum(self.group_widths)))
        return Streams(*(p.flatten(index, index + 1)
                         for p in groups.split(self.group_widths, dim=index + 1)))

    def reorder(self, tensor, *, grouped, axis=-1):
        destination = replace(self, grouped=grouped)
        return destination.pack(*self.unpack(tensor, axis=axis), axis=axis)

    def shard(self, rank, world_size, *, grouped=None):
        """Split by query head. Replicate a KV group when it spans several ranks."""
        return Shard(self, rank, world_size, self.grouped if grouped is None else grouped)

    def join(self, pieces, *, axis=-1, grouped=None, reduce="check"):
        """Reconstruct parameters or gradients split by `shard`.

        For replicated KV parameters validate exact agreement before
        taking a copy. For their derivatives use `reduce="sum"` to
        accumulate all local contributions to each global projection.
        """
        check(type(pieces) in (tuple, list) and pieces, "missing projection shards")
        check(reduce in ("check", "sum"), "unsupported KV reduction")
        count = len(pieces)
        split = self.shard(0, count, grouped=grouped)
        local = split.local
        index = _axis(pieces[0], axis)
        first = pieces[0]
        streams = []
        for part in pieces:
            check(dims(part, "local projection") == tuple(first.shape)
                  and part.device == first.device and part.dtype == first.dtype,
                  "incompatible projection shards")
            streams.append(local.unpack(part, axis=index))

        def reconcile(components):
            merged = []
            for start in range(0, count, split.replicas):
                group = components[start:start + split.replicas]
                if len(group) == 1:
                    merged.append(group[0])
                elif reduce == "check":
                    check(all(torch.equal(group[0], item) for item in group[1:]),
                          "replicated KV weights are inconsistent")
                    merged.append(group[0])
                else:
                    check(group[0].is_floating_point(), "KV sum needs floating-point derivatives")
                    dtype = torch.float64 if group[0].dtype == torch.float64 else torch.float32
                    merged.append(torch.stack(group).sum(0, dtype=dtype).to(group[0].dtype))
            return torch.cat(merged, dim=index)

        queries = torch.cat([part.query for part in streams], dim=index)
        keys = reconcile([part.key for part in streams])
        values = reconcile([part.value for part in streams])
        return self.pack(queries, keys, values, axis=index)


@dataclass(frozen=True, slots=True)
class Shard:
    """Contiguous query heads and their KV group on a tensor-parallel rank."""

    global_layout: Layout
    rank: int
    world_size: int
    grouped: bool

    def __post_init__(self):
        g = self.global_layout
        check(isinstance(g, Layout), "invalid global layout")
        boolean(self.grouped, "local grouping")
        n = integer(self.world_size, "world size", 1, g.heads)
        integer(self.rank, "rank", 0, n - 1)
        check(g.heads % n == 0 and (g.kv_heads % n == 0 or n % g.kv_heads == 0),
              "invalid tensor-parallel head partition")

    @property
    def local(self):
        g = self.global_layout
        return replace(g, heads=g.heads // self.world_size, kv_heads=max(g.kv_heads // self.world_size, 1),
                       grouped=self.grouped)

    @property
    def replicas(self):
        return max(1, self.world_size // self.global_layout.kv_heads)

    @property
    def peers(self):
        first = self.rank // self.replicas * self.replicas
        return tuple(range(first, first + self.replicas))

    @property
    def query_start(self):
        return self.rank * self.local.heads

    @property
    def key_start(self):
        return self.rank // self.replicas * self.local.kv_heads

    def split(self, packed, *, axis=-1):
        g = self.global_layout
        q, k, v = g.unpack(packed, axis=axis)
        q_length, k_length, v_length = self.local.lengths
        return self.local.pack(q.narrow(axis, self.query_start * g.width, q_length),
                               k.narrow(axis, self.key_start * g.width, k_length),
                               v.narrow(axis, self.key_start * g.values, v_length), axis=axis)

    def projection(self, weight, *, axis=-1):
        """Select corresponding input columns of the output projection."""
        index = _axis(weight, axis)
        check(weight.size(index) == self.global_layout.attention_width,
              "attention output projection has the wrong width")
        return weight.narrow(index, self.query_start * self.local.values, self.local.attention_width)

    def head_parameter(self, data, *, query, axis=0):
        """Select head-specific gains, biases or relative slopes."""
        index = _axis(data, axis)
        if boolean(query, "query"):
            expected = self.global_layout.heads
            start, length = self.query_start, self.local.heads
        else:
            expected = self.global_layout.kv_heads
            start, length = self.key_start, self.local.kv_heads
        check(data.size(index) == expected, "wrong head parameter count")
        return data.narrow(index, start, length)
