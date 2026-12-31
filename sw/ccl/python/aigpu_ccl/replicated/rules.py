# SPDX-License-Identifier: Apache-2.0
"""Per-field reduction semantics and explicit transitions in tensor ownership."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import struct
from types import MappingProxyType

from aigpu_drm.tensor import Scalar

from .._util import OVERFLOWS, REDUCTIONS, choice, instance, integer
from ..managed import Field, Placement
from ..managed.protocol import encode


_OPERATIONS = ("all_gather", "reduce_scatter", "all_reduce", "broadcast", "scatter", "gather",
               "reduce")
_ARITHMETIC = ("all_reduce", "reduce_scatter", "reduce")
_PARTITIONED_INPUT = ("all_gather", "gather")
_ROOT_INPUT = ("broadcast", "scatter")
_PARTITIONED_OUTPUT = ("reduce_scatter", "scatter")
_ROOT_OUTPUT = ("reduce", "gather")
_SUPPORTED = (Scalar.F32, Scalar.F16, Scalar.BF16, Scalar.E4M3FN, Scalar.E5M2, Scalar.I8)


@dataclass(frozen=True, slots=True)
class BucketLimits:
    """Bound dense bytes per bucket, total collective calls and slicing metadata."""

    bytes: int = 1 << 20
    buckets: int = 4096
    pieces: int = 65536

    def __post_init__(self):
        object.__setattr__(self, "bytes", integer(self.bytes, "bucket bytes", 128 << 20, 1))
        object.__setattr__(self, "buckets", integer(self.buckets, "buckets", 65536, 1))
        object.__setattr__(self, "pieces", integer(self.pieces, "pieces", 1 << 20, 1))


@dataclass(frozen=True, slots=True)
class Reduction:
    """Reduce in the source format, or promote each input and the output to FP32.

    The CCL program accumulates in its standard widened format for
    either option. Promotion changes the publication range and precision.
    """

    operation: str = "sum"
    overflow: str = "reject"
    promote: bool = False

    def __post_init__(self):
        if type(self.operation) is not str or type(self.overflow) is not str:
            raise TypeError("expected plain reduction and overflow names")
        choice(self.operation, REDUCTIONS, "reduction")
        choice(self.overflow, OVERFLOWS, "overflow")
        if type(self.promote) is not bool:
            raise TypeError("promote must be bool")

    def result(self, scalar):
        dtype = Scalar.parse(scalar)
        if dtype not in _SUPPORTED:
            raise TypeError(f"unsupported reduction input type {dtype.value}")
        return Scalar.F32 if self.promote else dtype

    def encode(self):
        return bytes((REDUCTIONS.index(self.operation), OVERFLOWS.index(self.overflow), self.promote))


def _resolve(placement, operation, reductions):
    if operation not in _ARITHMETIC:
        if reductions is not None:
            raise ValueError("copy operations cannot carry reduction settings")
        return {}
    if reductions is None:
        reductions = Reduction()
    if isinstance(reductions, Reduction):
        return {name: reductions for name in placement}
    instance(reductions, Mapping, "reduction rules")
    if len(placement) != len(reductions) or set(placement) != set(reductions):
        raise ValueError("provide exactly one reduction rule for every field")
    return {name: instance(reductions[name], Reduction, "field reduction") for name in placement}


def _result(placement, rules):
    if not rules:
        return placement
    fields = {}
    for name, spec in placement.items():
        dtype = rules[name].result(spec.scalar)
        fields[name] = Field(dtype, spec.mapping, spec.single)
    return Placement(fields)


@dataclass(frozen=True, slots=True, init=False)
class Ownership:
    """Global input and output layouts and one exact descriptor for peer agreement."""

    placement: Placement
    result: Placement
    operation: str
    root: int
    rules: Mapping[str, Reduction]

    def __init__(self, placement, operation, root, reductions):
        instance(placement, Placement, "placement")
        if type(operation) is not str:
            raise TypeError("expected a plain operation name")
        choice(operation, _OPERATIONS, "operation")
        selected = integer(root, "root", placement.size - 1)
        if selected and operation not in _ROOT_INPUT + _ROOT_OUTPUT:
            raise ValueError("this operation has no root")
        rules = _resolve(placement, operation, reductions)
        object.__setattr__(self, "placement", placement)
        object.__setattr__(self, "result", _result(placement, rules))
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "root", selected)
        object.__setattr__(self, "rules", MappingProxyType(rules))

    @property
    def size(self):
        return self.placement.size

    @property
    def partitioned_input(self):
        return self.operation in _PARTITIONED_INPUT

    @property
    def partitioned_output(self):
        return self.operation in _PARTITIONED_OUTPUT

    @property
    def root_input(self):
        return self.operation in _ROOT_INPUT

    @property
    def root_output(self):
        return self.operation in _ROOT_OUTPUT

    def reads(self, rank):
        return not self.root_input or rank == self.root

    def writes(self, rank):
        return not self.root_output or rank == self.root

    def source(self, rank):
        """Expected input layout. A full replica is wholly owned by this local rank."""
        member = integer(rank, "rank", self.size - 1)
        if self.partitioned_input:
            return self.placement.local(member)
        return self.placement.root(self.root if self.root_input else member).local(member)

    def target(self, rank):
        """Expected result layout, including any requested promotion."""
        member = integer(rank, "rank", self.size - 1)
        if self.partitioned_output:
            return self.result.local(member)
        return self.result.root(self.root if self.root_output else member).local(member)

    def signature(self, width):
        # Bucket formation is deterministic for a given implementation,
        # byte limit, placement and rule vector in canonical name order.
        flags = struct.pack("<4sBBI", b"RPL1", _OPERATIONS.index(self.operation), self.root, width)
        rules = b"".join(rule.encode() for rule in self.rules.values())
        return encode((flags, self.placement.encode(), rules))
