# SPDX-License-Identifier: Apache-2.0
"""Shape contracts for dense, ragged, windowed and block sparse attention."""

from __future__ import annotations

from dataclasses import dataclass
import math

import torch

from .execution import MAX_U32, check, dims, integer, scalar, select


ORDERS = ("head_major", "token_major")
SCOPES = ("shared", "batch", "head", "batch_head")
PAIRINGS = ("interleaved", "split_half")
_AXIS = {"query": 1, "head": 2, "batch": 4}


def _ceil(count, block):
    return (count + block - 1) // block


@dataclass(frozen=True, slots=True)
class Sequence:
    """Active prefixes and absolute positions of the first query and key."""

    queries: int
    keys: int
    query_origin: int = 0
    key_origin: int = 0

    def __post_init__(self):
        for name in ("queries", "keys", "query_origin", "key_origin"):
            integer(getattr(self, name), name, 0)
        check(self.query_origin + self.queries <= 1 << 32
              and self.key_origin + self.keys <= 1 << 32, "sequence position overflow")

    @classmethod
    def suffix(cls, queries, keys, *, start=0):
        """Align the last active query with the last active key."""
        integer(queries, "queries", 0)
        integer(keys, "keys", queries)
        integer(start, "start", 0)
        return cls(queries, keys, start + keys - queries, start)

    def check(self, geometry):
        check(self.queries <= geometry.queries and self.keys <= geometry.keys,
              "sequence lengths exceed tensor storage")

    def fields(self):
        return self.queries, self.keys, self.query_origin, self.key_origin


@dataclass(frozen=True, slots=True)
class Rotation:
    """Map a cosine/sine table onto a contiguous range of query and key features."""

    first_position: int = 0
    first_feature: int = 0
    pairing: str = "interleaved"

    def __post_init__(self):
        integer(self.first_position, "first_position", 0)
        integer(self.first_feature, "first_feature", 0)
        select(self.pairing, PAIRINGS, "rotary pairing")

    def check(self, shape, width, sequences):
        positions, pairs, lanes = shape
        check(lanes == 2, "rotary tables must end in cosine and sine pairs")
        check(self.first_feature + 2 * pairs <= width, "rotary interval exceeds query width")
        end = self.first_position + positions
        check(end <= 1 << 32, "rotary position overflow")
        for sequence in sequences:
            for start, count in ((sequence.query_origin, sequence.queries),
                                 (sequence.key_origin, sequence.keys)):
                check(not count or (self.first_position <= start and start + count <= end),
                      "rotary table does not cover the active positions")

    def table(self, positions, features, *, base=10000., stretch=1., device="cpu"):
        """Build a fixed FP32 RoPE table with double precision angle formation."""
        integer(positions, "positions")
        integer(features, "features", 2)
        check(features % 2 == 0, "rotary features must be even")
        check(self.first_position + positions <= 1 << 32
              and self.first_feature + features <= MAX_U32, "rotary extent overflow")
        base = scalar(base, "frequency base", low=1.)
        stretch = scalar(stretch, "position stretch", low=0.)
        check(stretch > 0, "position stretch must be positive")
        t = torch.arange(positions, dtype=torch.float64, device="cpu") + self.first_position
        exponent = torch.arange(0, features, 2, dtype=torch.float64, device="cpu") / features
        angle = (t / stretch)[:, None] * torch.exp(-math.log(base) * exponent)
        return torch.stack((angle.cos(), angle.sin()), dim=-1).to(device=device, dtype=torch.float32)


@dataclass(frozen=True, slots=True)
class BlockMask:
    """CSR visibility over query/key blocks.

    Rows are ordered by selected batch then selected head, with query
    block as the fastest index. A block only grants eligibility. The
    per-token visibility, active limits and window still apply.
    """

    query_block: int
    key_block: int
    offsets: tuple[int, ...]
    columns: tuple[int, ...]
    scope: str = "shared"
    grid_shape: tuple[int, ...] | None = None

    def __post_init__(self):
        integer(self.query_block, "query block")
        integer(self.key_block, "key block")
        select(self.scope, SCOPES, "block scope")
        object.__setattr__(self, "offsets", tuple(self.offsets))
        object.__setattr__(self, "columns", tuple(self.columns))
        integer(len(self.columns), "block entries", 0)
        integer(len(self.offsets) - 1, "block rows")
        for offset in self.offsets:
            integer(offset, "block offset", 0, len(self.columns))
        check(self.offsets[0] == 0 and self.offsets[-1] == len(self.columns),
              "block offsets must cover the entire column list")
        for start, stop in zip(self.offsets, self.offsets[1:]):
            check(start <= stop, "nonmonotonic block offsets")
            previous = -1
            for index in range(start, stop):
                col = integer(self.columns[index], "key column", 0)
                check(previous < col, "key columns must be strictly increasing in each row")
                previous = col
        if self.grid_shape is not None:
            object.__setattr__(self, "grid_shape", tuple(self.grid_shape))
            rank = 2 + int("batch" in self.scope) + int("head" in self.scope)
            check(len(self.grid_shape) == rank, "wrong block grid rank")
            for size in self.grid_shape:
                integer(size, "grid extent")
            check(math.prod(self.grid_shape[:-1]) == len(self.offsets) - 1
                  and all(c < self.grid_shape[-1] for c in self.columns), "block grid extent mismatch")

    @classmethod
    def from_rows(cls, query_block, key_block, rows, *, scope="shared"):
        offsets = [0]
        columns = []
        for row in rows:
            columns.extend(row)
            offsets.append(len(columns))
        return cls(query_block, key_block, tuple(offsets), tuple(columns), scope)

    @classmethod
    def from_grid(cls, query_block, key_block, visibility, *, scope="shared"):
        """Compress a CPU boolean grid with a final pair of block dimensions."""
        select(scope, SCOPES, "block scope")
        rank = 2 + int("batch" in scope) + int("head" in scope)
        shape = dims(visibility, "block visibility", minimum=rank, maximum=rank)
        check(visibility.device.type == "cpu" and visibility.dtype == torch.bool,
              "block visibility must be a CPU boolean tensor")
        grid = visibility.reshape(-1, shape[-1])
        rows = (torch.nonzero(row, as_tuple=True)[0].tolist() for row in grid)
        compact = cls.from_rows(query_block, key_block, rows, scope=scope)
        return cls(query_block, key_block, compact.offsets, compact.columns, scope, shape)

    @classmethod
    def window(cls, queries, keys, query_block, key_block, *, left=None, right=0,
               sinks=0, query_origin=0, key_origin=0):
        """Construct a superset of a position window for use alongside exact token bounds."""
        integer(queries, "queries")
        integer(keys, "keys")
        integer(query_block, "query block")
        integer(key_block, "key block")
        integer(sinks, "sinks", 0, keys)
        seq = Sequence(queries, keys, query_origin, key_origin)
        left = MAX_U32 if left is None else integer(left, "left", 0)
        right = MAX_U32 if right is None else integer(right, "right", 0)

        def rows():
            for begin in range(0, queries, query_block):
                end = min(begin + query_block, queries)
                start = max(0, begin + seq.query_origin - seq.key_origin - left)
                stop = min(keys, end + seq.query_origin - seq.key_origin + right)
                if stop <= 0:
                    yield ()
                    continue
                prefix = _ceil(min(stop, sinks), key_block)
                first = max(prefix, start // key_block)
                yield (*range(prefix), *range(first, _ceil(stop, key_block)))

        return cls.from_rows(query_block, key_block, rows())

    def check(self, geometry):
        leading = (geometry.batches,) if "batch" in self.scope else ()
        if "head" in self.scope:
            leading += (geometry.heads,)
        leading += (_ceil(geometry.queries, self.query_block),)
        rows = math.prod(leading)
        check(len(self.offsets) == rows + 1, "block row count differs from attention shape")
        limit = _ceil(geometry.keys, self.key_block)
        check(self.grid_shape is None or self.grid_shape == leading + (limit,),
              "block grid dimensions differ from attention shape")
        check(all(key < limit for key in self.columns), "key block exceeds attention shape")

    @property
    def nbytes(self):
        return (len(self.offsets) + len(self.columns)) * 4


@dataclass(frozen=True, slots=True)
class ScorePlane:
    """Compact bias, visibility or keep tensor with explicitly varying axes.

    Example: a `[batch, keys]` bias uses `ScorePlane(bias, ("batch",))`.
    When both query and head vary, their order follows the Q tensor.
    The key dimension is always present and last.
    """

    tensor: torch.Tensor
    axes: tuple[str, ...]

    def __post_init__(self):
        object.__setattr__(self, "axes", tuple(self.axes))
        check(all(isinstance(a, str) and a in _AXIS for a in self.axes)
              and len(self.axes) == len(set(self.axes)), "invalid or repeated score axes")


@dataclass(frozen=True, slots=True)
class Geometry:
    batches: int
    queries: int
    keys: int
    heads: int
    kv_heads: int
    width: int
    values: int
    order: str

    @classmethod
    def infer(cls, query, key, value, order):
        def split(tensor, label):
            b, h, t, d = dims(tensor, label, minimum=4, maximum=4)
            if order == "token_major":
                h, t = t, h
            return b, h, t, d

        select(order, ORDERS, "order")
        b, h, q, width = split(query, "query")
        bk, kv, keys, wk = split(key, "key")
        bv, hv, tv, values = split(value, "value")
        check(b == bk == bv and wk == width and hv == kv and tv == keys,
              "incompatible query, key and value dimensions")
        check(h % kv == 0, "query heads must be divisible by key and value heads")
        return cls(b, q, keys, h, kv, width, values, order)

    @property
    def axes(self):
        if self.order == "head_major":
            return ("batch", "head", "query")
        return ("batch", "query", "head")

    def project(self, plane, name):
        """Drop only broadcast singleton dimensions, preserving physical row order."""
        tagged = isinstance(plane, ScorePlane)
        tensor = plane.tensor if tagged else plane
        actual = dims(tensor, name, maximum=4)
        extents = {"batch": self.batches, "head": self.heads, "query": self.queries}
        check(actual[-1] == self.keys, f"{name} must have one column per key")
        if tagged:
            axes = tuple(a for a in self.axes if a in plane.axes)
            check(axes == plane.axes, f"{name} axes must follow {self.order} order")
            check(actual[:-1] == tuple(extents[a] for a in axes), f"wrong compact {name} shape")
        else:
            leading = (1,) * (4 - len(actual)) + actual[:-1]
            pairs = tuple(zip(self.axes, leading, strict=True))
            check(all(size in (1, extents[a]) for a, size in pairs),
                  f"{name} does not broadcast to the attention scores")
            axes = tuple(a for a, size in pairs if size != 1)
        return tensor, sum(_AXIS[a] for a in axes)
