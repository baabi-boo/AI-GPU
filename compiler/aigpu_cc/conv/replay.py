# SPDX-License-Identifier: Apache-2.0
"""Physical WMMA replay with direct image gathers and NCHW/OIHW stores."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass

from ..ir import ArithmeticFault, DType, InvalidIR, Tensor
from ..ir.types import integer
from ..rv64x.execution import execute_tfr
from ..simt.replay import Machine, ReplayLimits, Traffic
from .schedule import Program


@dataclass(frozen=True, slots=True)
class Receipt:
    matrices: int
    stored: int
    reads: int
    bytes_read: int
    packed_words: int
    padding_elements: int
    barriers: int
    local_reads: int
    local_writes: int

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Replay:
    output: Tensor
    receipt: Receipt


def exponent_mask(dtype):
    if dtype is DType.FP16:
        return 0x7c00
    if dtype is DType.BF16:
        return 0x7f80
    if dtype is DType.I8:
        return 0
    raise InvalidIR("unsupported convolution matrix precision")


class _SpatialMachine(Machine):
    """Share the WMMA issue, shared-memory visibility and accumulator rules."""

    _collective = staticmethod(execute_tfr)

    def __init__(self, spatial, inputs):
        self.spatial = spatial
        self.mask = exponent_mask(spatial.grid.kind.input)
        super().__init__(spatial.warp, inputs)
        self.output_type = spatial.problem.operation.type

    def _bind(self, program, inputs):
        p = self.spatial.problem
        if not isinstance(inputs, Mapping) or set(inputs) != set(p.operation.inputs):
            raise InvalidIR("expected the implicit convolution operand mapping")
        ordered = tuple(inputs[name] for name in p.operation.inputs)
        p.check(ordered)
        left = self.spatial.mapping.left_port
        return (ordered[left], ordered[1-left], *ordered[2:])

    def _task(self, item):
        return self.spatial.task(item)

    def _read(self, operand, pos, step):
        return self.spatial.read(operand.role, self.tile, step, pos)

    def _fetch(self, operand, pos, step):
        packed = super()._fetch(operand, pos, step)
        mask = self.mask
        if mask and (packed & mask == mask or packed >> 16 & mask == mask):
            raise ArithmeticFault(f"nonfinite convolution input at tile {self.tile}, step {step}, "
                                  f"panel {operand.role.value}, word {pos}")
        return packed

    def _verify_traffic(self):
        c = self.spatial.cost
        expected = Traffic(global_bytes=c.global_bytes, global_reads=c.global_reads, zeroes=c.masked,
                           packed_words=c.packed, local_writes=c.local_writes, local_reads=c.local_reads,
                           matrix_ops=c.matrices, fences=c.barriers, stores=c.output_bytes//4)
        if self.stats != expected:
            raise InvalidIR(f"spatial access and replay disagree: {self.stats} versus {expected}")


def _validate(program, limits):
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected an implicit convolution and matrix replay limits")


def capture(program: Program, inputs: Mapping[str, Tensor], *, tile=0, step=0, warp=0,
            limits: ReplayLimits = ReplayLimits()):
    """Issue through one chosen contraction step and return physical registers for one warp."""
    _validate(program, limits)
    g = program.grid
    integer(tile, "convolution tile", 0, g.tiles-1)
    integer(step, "depth step", 0, g.depth.count-1)
    integer(warp, "consumer warp", 0, g.rectangle.warps-1)
    limits.check(g.rectangle.warps*(step+1), 0)
    return _SpatialMachine(program, inputs).registers(tile, step, warp)


def replay(program: Program, inputs: Mapping[str, Tensor], *, limits: ReplayLimits = ReplayLimits()):
    _validate(program, limits)
    limits.check(program.grid.matrix_ops, program.problem.operation.type.numel)
    result = _SpatialMachine(program, inputs).replay()
    t = result.traffic
    return Replay(result.output, Receipt(t.matrix_ops, t.stores, t.global_reads, t.global_bytes,
                                         t.packed_words, t.zeroes, t.fences, t.local_reads, t.local_writes))
