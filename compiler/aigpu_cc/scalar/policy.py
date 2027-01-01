# SPDX-License-Identifier: Apache-2.0
"""Bound the scalar SSA region, register file and per-thread spill frame."""

from __future__ import annotations

from dataclasses import dataclass, fields

from ..ir import InvalidIR
from ..ir.maps import MAX_INPUTS, MAX_OPERATIONS
from ..ir.types import integer
from ..regalloc import ALLOCATORS, ORDERS


LANES = 8
LOCAL_BYTES = 16 << 10
# Caller-saved single precision registers in the RV64D ABI. Avoid extra
# frame traffic for callee-saved registers around the inline dispatch.
FREGS = (*range(8), *range(28, 32), *range(10, 18))


@dataclass(frozen=True, slots=True)
class Policy:
    """Combine same-domain FP32 chains and select machine register placement.

    Explicit scalar maps must respect the input and operation ceilings.
    The minimum region size applies only to automatically fused regions.
    """

    registers: int = 8
    algorithm: str = "auto"
    order: str = "auto"
    max_local_bytes: int = LOCAL_BYTES
    max_inputs: int = MAX_INPUTS
    max_ops: int = MAX_OPERATIONS
    min_ops: int = 2
    peephole: bool = True
    fusion: bool = True

    def __post_init__(self):
        integer(self.registers, "FP32 registers", 2, len(FREGS))
        integer(self.max_local_bytes, "local memory budget", 0, LOCAL_BYTES)
        integer(self.max_inputs, "map operands", 1, MAX_INPUTS)
        integer(self.max_ops, "map operation count", 1, MAX_OPERATIONS)
        integer(self.min_ops, "minimum map region", 1, self.max_ops)
        if type(self.algorithm) is not str or self.algorithm not in (*ALLOCATORS, "auto"):
            raise InvalidIR("select linear, color or auto allocation")
        if type(self.order) is not str or self.order not in (*ORDERS, "auto"):
            raise InvalidIR("select source, depth, pressure or auto schedule")
        if type(self.peephole) is not bool or type(self.fusion) is not bool:
            raise InvalidIR("map transformation switches must be boolean")

    @classmethod
    def parse(cls, data):
        if type(data) is not dict or set(data) != {f.name for f in fields(cls)}:
            raise InvalidIR("invalid scalar map policy")
        return cls(**data)
