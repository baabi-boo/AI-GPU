# SPDX-License-Identifier: Apache-2.0
"""Build prefix and segment operations over statically packed ragged sequences."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from itertools import accumulate
from math import isfinite

import numpy as np

from ..ir import Builder, DType, InvalidIR, Tensor, TensorType
from ..ir.types import MAX_DIM, axis_index, integer
from ..passes import CapacityError


_MAX_SEGMENTS = 1 << 20
_MAX_CONTROL = 64 << 20


@dataclass(frozen=True, slots=True)
class Partition:
    """Lengths along one packed axis. Empty sequences have valid output slots."""

    lengths: tuple[int, ...]
    offsets: tuple[int, ...] = field(init=False)

    def __post_init__(self):
        if type(self.lengths) is not tuple or not 0 < len(self.lengths) <= _MAX_SEGMENTS:
            raise InvalidIR("expected a bounded tuple of sequence lengths")
        for count in self.lengths:
            integer(count, "sequence length", 0, MAX_DIM)
        offsets = tuple(accumulate(self.lengths, initial=0))
        integer(offsets[-1], "packed sequence size", 1, MAX_DIM)
        object.__setattr__(self, "offsets", offsets)

    @classmethod
    def from_offsets(cls, offsets):
        """Accept a conventional CSR row pointer, including repeated boundaries."""
        if type(offsets) is not tuple or not 2 <= len(offsets) <= _MAX_SEGMENTS+1:
            raise InvalidIR("expected bounded sequence offsets")
        if offsets[0] != 0:
            raise InvalidIR("packed sequences must begin at zero")
        for start in offsets:
            integer(start, "sequence offset", 0, MAX_DIM)
        return cls(tuple(b-a for a, b in zip(offsets, offsets[1:])))

    @property
    def segments(self):
        return len(self.lengths)

    @property
    def samples(self):
        return self.offsets[-1]

    @property
    def empty(self):
        return 0 in self.lengths

    def interval(self, segment):
        integer(segment, "sequence index", 0, self.segments-1)
        return self.offsets[segment], self.offsets[segment+1]

    def locate(self, position):
        """Find a token without assigning anything to an empty sequence."""
        integer(position, "packed position", 0, self.samples-1)
        segment = bisect_right(self.offsets, position)-1
        return segment, position-self.offsets[segment]

    def bind(self, builder: Builder, name: str, *, axis=0, metadata_bytes=16 << 20):
        return Packed(self, builder, name, axis=axis, metadata_bytes=metadata_bytes)


class Packed:
    """An SSA builder view with shared constants and lazily emitted subexpressions.

    The metadata budget counts materialized controls, including all
    broadcast flags, endpoint tables and optional segment ownership.
    It does not scale with the number of features or batch size.
    """

    def __init__(self, partition: Partition, builder: Builder, name: str, *, axis=0, metadata_bytes=16 << 20):
        if type(builder) is not Builder or type(partition) is not Partition:
            raise InvalidIR("expected a sequence partition and TensorIR builder")
        source = builder.type(name)
        self.axis = axis_index(axis, source.rank)
        if source.shape[self.axis] != partition.samples or source.dtype is DType.BOOL:
            raise InvalidIR("packed data requires a matching numeric token axis")
        self.partition = partition
        self.source = source
        self.builder = builder
        self.name = name
        self.limit = integer(metadata_bytes, "packed metadata budget", 0, _MAX_CONTROL)
        self._metadata = 0
        self._controls = {}
        self._operations = {}

    @property
    def metadata_bytes(self):
        return self._metadata

    @property
    def group_shape(self):
        shape = self.source.shape
        return (*shape[:self.axis], self.partition.segments, *shape[self.axis+1:])

    def _vector(self, length):
        return (1,)*self.axis+(length,)+(1,)*(self.source.rank-self.axis-1)

    def _constant(self, tag, shape, dtype, producer):
        if tag in self._controls:
            return self._controls[tag]
        spec = TensorType(shape, dtype)
        limit = self._metadata+spec.nbytes
        if limit > self.limit:
            raise CapacityError(f"{tag} requires {limit} total packed metadata bytes, budget is {self.limit}")
        vector = producer()
        payload = Tensor.from_array(vector.reshape(shape), spec)
        result = self.builder.constant(self.builder.fresh(tag), payload)
        self._metadata = limit
        self._controls[tag] = result
        return result

    def _op(self, kind, *args, **attrs):
        key = (kind, args, tuple(sorted(attrs.items())))
        if key not in self._operations:
            self._operations[key] = self.builder.op(kind, *args, **attrs)
        return self._operations[key]

    def _wide(self, value):
        spec = self.builder.type(value)
        return value if spec.dtype == spec.dtype.accumulator else self._op("cast", value, dtype=spec.dtype.accumulator)

    def _heads(self, reverse):
        part = self.partition

        def flags():
            data = np.zeros(part.samples, dtype=bool)
            for i, length in enumerate(part.lengths):
                if length:
                    data[part.offsets[i+1]-1 if reverse else part.offsets[i]] = True
            return data

        return self._constant("ends" if reverse else "heads", self._vector(part.samples), DType.BOOL, flags)

    def _endpoints(self, first):
        part = self.partition

        def indices():
            return np.fromiter(
                (0 if not n else part.offsets[i] if first else part.offsets[i+1]-1
                 for i, n in enumerate(part.lengths)),
                dtype=np.int32, count=part.segments,
            )

        return self._constant("first" if first else "last", (part.segments,), DType.I32, indices)

    def _live(self):
        return self._constant("nonempty", self._vector(self.partition.segments), DType.BOOL,
                              lambda: np.asarray(self.partition.lengths, dtype=bool))

    def _divisors(self):
        p = self.partition

        def counts():
            return np.fromiter((max(1, n) for n in p.lengths), dtype=np.float32, count=p.segments)

        return self._constant("divisors", self._vector(p.segments), DType.FP32, counts)

    def _edge(self, key, first):
        values = self._op("gather", key, self._endpoints(first), axis=self.axis)
        if not self.partition.empty:
            return values
        dtype = self.builder.type(values).dtype
        zero = 0. if dtype.floating else 0
        empty = self._op("fill", shape=(), dtype=dtype, value=zero)
        return self._op("where", self._live(), values, empty)

    def endpoint(self, *, first=False):
        """First or last token of every run. Empty outputs are zero, including at either edge."""
        if type(first) is not bool:
            raise InvalidIR("first must be boolean")
        return self._edge(self.name, first)

    def _prefix(self, key, reverse=False, exclusive=False):
        if type(reverse) is not bool or type(exclusive) is not bool:
            raise InvalidIR("expected boolean prefix flags")
        return self._op("segmented_sum", key, self._heads(reverse), reverse=reverse,
                        exclusive=exclusive, axis=self.axis)

    def prefix(self, *, reverse=False, exclusive=False):
        """Scan in either order, including resetting before the final token of a reversed segment."""
        return self._prefix(self.name, reverse, exclusive)

    def _sum(self, key, reverse=False):
        return self._edge(self._prefix(key, reverse), reverse)

    def sum(self, *, reverse=False):
        """Sum at each segment endpoint. All intermediate prefixes must be representable."""
        return self._sum(self.name, reverse)

    def expand(self, groups):
        """Gather one value per packed sample from a segment-sized result or parameter."""
        if self.builder.type(groups).shape != self.group_shape:
            raise InvalidIR("expected one value per packed segment and feature")
        p = self.partition

        def owners():
            values = np.empty(p.samples, dtype=np.int32)
            for i, size in enumerate(p.lengths):
                if size:
                    values[p.offsets[i]:p.offsets[i+1]] = i
            return values

        ids = self._constant("owners", (p.samples,), DType.I32, owners)
        return self._op("gather", groups, ids, axis=self.axis)

    def mean(self):
        if not self.source.dtype.floating:
            raise InvalidIR("packed statistics require floating data")
        return self._op("div", self.sum(), self._divisors())

    def centered(self):
        """Subtract each segment mean across its original packed samples."""
        mean = self.expand(self.mean())
        return self._op("sub", self._wide(self.name), mean)

    def variance(self):
        """Population variance with a second pass over centered samples. Empty rows return zero."""
        square = self._op("square", self.centered())
        return self._op("div", self._sum(square), self._divisors())

    def normalize(self, epsilon=1.e-5):
        """Normalize each feature over the samples of each nonempty segment."""
        if (type(epsilon) is not float or not isfinite(epsilon)
                or not 2.**-126 <= epsilon <= float(np.finfo(np.float32).max)):
            raise InvalidIR("packed epsilon must be a positive normal FP32 number")
        stabilizer = self._op("fill", shape=(), dtype=DType.FP32, value=epsilon)
        scale = self._op("rsqrt", self._op("add", self.variance(), stabilizer))
        return self._op("mul", self.centered(), self.expand(scale))
