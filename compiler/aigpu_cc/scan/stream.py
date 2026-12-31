# SPDX-License-Identifier: Apache-2.0
"""Reusing one static prefix graph for out-of-core and incremental scans.

Chunk boundaries are wave boundaries. The inter-wave carry can therefore
cross the host in FP32 (or checked I32) without changing the order or
narrowing the device state. FP64 accumulators require a different state
format and are deliberately excluded from this interface.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import struct

import numpy as np

from ..fold.grid import LANES
from ..ir import Builder, DType, Graph, InvalidIR, Tensor, TensorType, fingerprint
from ..ir.codec import encode_json, type_record
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..passes import CapacityError
from ..reference import Limits
from .schedule import Policy


_VERSION = "aigpu.prefix.stream.v1"
_MAGIC = b"AXPSTRM1"
_HEADER = struct.Struct("<8s32sQQ32s")
_MAX_LENGTH = (1 << 63)-1


def _check(value, spec, field_name):
    if type(value) is not Tensor or value.type != spec:
        raise InvalidIR(f"{field_name} requires a tensor of type {spec}")


def _digest(record):
    return hashlib.sha256(encode_json(record)).digest()


def _columns(value, start, length):
    """Copy logical time slices without widening or canonicalizing any stored words."""
    if length == value.type.shape[1]:
        return value
    n, _, c = value.type.shape
    target = replace(value.type, shape=(n, length, c))
    data = np.frombuffer(value.data, dtype=storage_dtype(value.type.dtype)).reshape(value.type.shape)
    return Tensor(target, data[:, start:start+length].tobytes(order="C"))


def _pad(value, target, start):
    if value.type == target:
        return value
    n, t, d = value.type.shape
    raw = np.zeros(target.shape, dtype=storage_dtype(target.dtype))
    raw[:, start:start+t] = np.frombuffer(value.data, dtype=raw.dtype).reshape(n, t, d)
    return Tensor(target, raw.tobytes(order="C"))


@dataclass(frozen=True, slots=True)
class Stream:
    """Shared batch, time and channel geometry for one reusable scan executable.

    Every time column has one reset flag per batch element. Columns in
    a block are in ascending physical order, also for reverse traversal.
    With both=True the device publishes the exclusive prefix as well as
    the inclusive prefix. Both sets of outputs must be representable.
    """

    batch: int
    width: int
    channels: int
    dtype: DType = DType.FP32
    chunk: int = 1
    reverse: bool = False
    both: bool = False
    max_io_bytes: int = 128 << 20
    graph: Graph = field(init=False, repr=False)

    def __post_init__(self):
        sample = TensorType((self.batch, self.width, self.channels), self.dtype)
        object.__setattr__(self, "dtype", sample.dtype)
        if type(self.reverse) is not bool or type(self.both) is not bool:
            raise InvalidIR("reverse and both must be boolean")
        if self.width % (self.policy.chunk*LANES):
            raise InvalidIR("a stream window must contain an integral number of waves")
        integer(self.max_io_bytes, "stream launch I/O limit", 1, 1 << 32)
        if self.io_bytes > self.max_io_bytes:
            raise CapacityError(f"stream window needs {self.io_bytes} bytes of launch I/O")
        builder = Builder("prefix_stream")
        x = builder.input("values", self.values.shape, self.dtype)
        head = builder.input("heads", self.heads.shape, DType.BOOL)
        s = builder.input("carry", self.carry.shape, self.carry.dtype)
        outputs = []
        for kind in (("inclusive", "exclusive") if self.both else ("inclusive",)):
            outputs.append(builder.op("segmented_sum", x, head, s, axis=1, name=kind,
                                      reverse=self.reverse, exclusive=kind == "exclusive"))
        object.__setattr__(self, "graph", builder.finish(*outputs))

    @property
    def policy(self):
        return Policy(chunk=self.chunk)

    @property
    def values(self):
        return TensorType((self.batch, self.width, self.channels), self.dtype)

    @property
    def heads(self):
        return TensorType((self.batch, self.width, 1), DType.BOOL)

    @property
    def carry(self):
        return TensorType((self.batch, self.channels), self.dtype.accumulator)

    @property
    def io_bytes(self):
        inputs = self.values.nbytes+self.heads.nbytes+self.carry.nbytes
        outputs = (1+int(self.both))*self.width*self.carry.nbytes
        return inputs+outputs

    @property
    def record_bytes(self):
        return _HEADER.size+self.carry.nbytes

    def describe(self):
        return {
            "schema": _VERSION, "source_sha256": fingerprint(self.graph),
            "values": type_record(self.values), "heads": type_record(self.heads),
            "carry": type_record(self.carry), "reverse": self.reverse, "both": self.both,
            "chunk": self.chunk, "waves": self.width//(LANES*self.chunk),
            "io_bytes": self.io_bytes, "record_bytes": self.record_bytes,
        }

    def initial(self, total: int, carry: Tensor | None = None):
        """Create an absolute traversal over a known source length and optional incoming state."""
        integer(total, "total stream length", 1, _MAX_LENGTH)
        if carry is None:
            carry = Tensor.splat(self.carry, 0)
        _check(carry, self.carry, "initial state")
        identity = _digest({"stream": self.describe(), "total": total, "initial": carry.digest()})
        return Cursor(self, total, 0, carry, identity)

    def restore(self, data: bytes, *, expected_sha256: str):
        """Require an independent digest of the intended checkpoint, including its position."""
        if type(data) is not bytes or len(data) != self.record_bytes:
            raise InvalidIR("wrong stream checkpoint size")
        if type(expected_sha256) is not str or hashlib.sha256(data).hexdigest() != expected_sha256:
            raise InvalidIR("stream checkpoint digest mismatch")
        magic, schema, total, consumed, chain = _HEADER.unpack_from(data)
        if magic != _MAGIC or schema != _digest(self.describe()):
            raise InvalidIR("checkpoint belongs to another stream configuration")
        state = Tensor(self.carry, data[_HEADER.size:])
        cursor = Cursor(self, total, consumed, state, chain)
        if not consumed and cursor != self.initial(total, state):
            raise InvalidIR("inconsistent initial stream checkpoint")
        return cursor

    def options(self, **kwargs):
        """Build RV64 settings for this network. Other scheduling knobs remain explicit."""
        from ..rv64 import Options
        return Options(scan=self.policy, **kwargs)

    def check_module(self, module):
        """Require matching signatures, mode and exact packet boundaries."""
        from ..rv64 import Module
        if type(module) is not Module or module.plan.source != self.graph:
            raise InvalidIR("expected an RV64 module built from this stream graph")
        programs = tuple(s.scan for s in module.plan.stages)
        if (len(programs) != len(self.graph.nodes)
                or any(p is None or p.policy != self.policy for p in programs)):
            raise InvalidIR("stream packet policy mismatch")


@dataclass(frozen=True, slots=True)
class Interval:
    """Global half-open span and its first live position in the static launch."""

    first: int
    stop: int
    padding_before: int

    @property
    def count(self):
        return self.stop-self.first

    def extract(self, tensor: Tensor):
        """Select columns from a full caller-owned row-major B x T x C tensor."""
        if (type(tensor) is not Tensor or tensor.type.layout.value != "row" or tensor.type.rank != 3
                or type(self.first) is not int or type(self.stop) is not int
                or not 0 <= self.first < self.stop <= tensor.type.shape[1]):
            raise InvalidIR("stream interval is outside the input matrix")
        return _columns(tensor, self.first, self.count)


@dataclass(frozen=True, slots=True)
class Cursor:
    """Immutable state. A failed submission never advances or modifies this cursor."""

    stream: Stream
    total: int
    consumed: int
    carry: Tensor
    chain: bytes = field(repr=False)

    def __post_init__(self):
        if type(self.stream) is not Stream:
            raise InvalidIR("expected a scan stream")
        integer(self.total, "total stream length", 1, _MAX_LENGTH)
        integer(self.consumed, "consumed samples", 0, self.total)
        if not self.finished and self.consumed % self.stream.width:
            raise InvalidIR("only a final window can be short")
        _check(self.carry, self.stream.carry, "stream carry")
        if type(self.chain) is not bytes or len(self.chain) != 32:
            raise InvalidIR("expected a stream transcript digest")

    @property
    def finished(self):
        return self.consumed == self.total

    @property
    def windows(self):
        return (self.consumed+self.stream.width-1)//self.stream.width

    def checkpoint(self):
        """Serialize fixed-size metadata and one raw state matrix, with no activation history."""
        header = _HEADER.pack(_MAGIC, _digest(self.stream.describe()), self.total, self.consumed, self.chain)
        return header+self.carry.data

    def digest(self):
        return hashlib.sha256(self.checkpoint()).hexdigest()

    def next_interval(self):
        if self.finished:
            raise InvalidIR("stream is already complete")
        count = min(self.stream.width, self.total-self.consumed)
        if self.stream.reverse:
            end = self.total-self.consumed
            return Interval(end-count, end, self.stream.width-count)
        return Interval(self.consumed, self.consumed+count, 0)

    def prepare(self, first: int, values: Tensor, heads: Tensor):
        """Validate the next tile before padding it to the static launch shape."""
        window = self.next_interval()
        if type(first) is not int or first != window.first:
            raise InvalidIR("nonconsecutive stream window")
        s = self.stream
        shape = (s.batch, window.count)
        _check(values, TensorType((*shape, s.channels), s.dtype), "window samples")
        _check(heads, TensorType((*shape, 1), DType.BOOL), "window heads")
        return Request(self, _pad(values, s.values, window.padding_before),
                       _pad(heads, s.heads, window.padding_before))


@dataclass(frozen=True, slots=True)
class Prefixes:
    span: Interval
    inclusive: Tensor
    exclusive: Tensor | None
    cursor: Cursor


@dataclass(frozen=True, slots=True)
class Request:
    """One static invocation, with explicit scheduled host replay or native execution."""

    cursor: Cursor
    values: Tensor
    heads: Tensor

    def __post_init__(self):
        if type(self.cursor) is not Cursor or self.cursor.finished:
            raise InvalidIR("expected a live stream cursor")
        _check(self.values, self.cursor.stream.values, "stream values")
        _check(self.heads, self.cursor.stream.heads, "stream heads")
        span = self.cursor.next_interval()
        if span.count < self.cursor.stream.width:
            gap = slice(0, span.padding_before) if span.padding_before else slice(span.count, None)
            for value in (self.values, self.heads):
                raw = np.frombuffer(value.data, dtype=np.uint8).reshape(*value.type.shape[:2], -1)
                if raw[:, gap].any():
                    raise InvalidIR("expected zero storage in stream padding")

    @property
    def arguments(self):
        return {"values": self.values, "heads": self.heads, "carry": self.cursor.carry}

    def _publish(self, outputs):
        s = self.cursor.stream
        section = self.cursor.next_interval()
        first = section.padding_before
        tensors = {}
        for key in s.graph.outputs:
            value = outputs[key]
            _check(value, s.graph.types[key], key)
            tensors[key] = _columns(value, first, section.count)
        inclusive = tensors["inclusive"]
        tail = 0 if s.reverse else section.count-1
        carry = Tensor(s.carry, _columns(inclusive, tail, 1).data)
        chain = _digest({
            "previous": self.cursor.digest(), "first": section.first, "stop": section.stop,
            "values": self.values.digest(), "heads": self.heads.digest(),
            "outputs": {k: t.digest() for k, t in tensors.items()},
        })
        result = Cursor(s, self.cursor.total, self.cursor.consumed+section.count, carry, chain)
        return Prefixes(section, inclusive, tensors.get("exclusive"), result)

    def simulate(self, *, limits=Limits()):
        """Explicit cooperative replay with the launcher's packet order."""
        from ..rv64 import lower, replay_scheduled
        if type(limits) is not Limits:
            raise InvalidIR("expected cooperative replay limits")
        s = self.cursor.stream
        plan = lower(s.graph, s.options(max_work=limits.max_work))
        return self._publish(replay_scheduled(plan, self.arguments, limits=limits).outputs)

    def execute(self, module, session, destination=None, *, timeout_s=120):
        """Run exactly one static request and return prefixes, continuation and raw device receipt."""
        from ..rv64 import Session
        if type(session) is not Session:
            raise InvalidIR("expected an RV64 execution session")
        self.cursor.stream.check_module(module)
        result = session.run(module, self.arguments, destination, timeout_s=timeout_s)
        return self._publish(result.outputs), result
