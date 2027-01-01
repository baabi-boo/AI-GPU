# SPDX-License-Identifier: Apache-2.0
"""Format constraints and search limits for local affine weight compression."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..errors import InvalidRequest, boolean, check, integer, number
from ..lowbit import Packing, Projection


@dataclass(frozen=True, slots=True)
class Recipe:
    """One calibration policy shared by the packed matrices in a checkpoint."""

    format: str = "gptq_v2"
    bits: int = 4
    group_size: int = 128
    scale_type: str = "F16"
    symmetric: bool = False
    reorder: bool = False
    clip_steps: int = 4
    min_range: float = 0.8
    zero_radius: int = 1
    refinements: int = 2

    def __post_init__(self):
        check(self.format in ("gptq_v2", "gptq", "awq_gemm"), "unsupported packed format")
        bits = integer(self.bits, "bits")
        check(bits in (2, 3, 4, 8), "unsupported weight width")
        size = integer(self.group_size, "group size", -1, 1 << 24)
        check(size != 0, "group size cannot be zero")
        boolean(self.symmetric, "symmetric")
        boolean(self.reorder, "reorder")
        check(self.scale_type in ("F32", "F16"), "expected F32 or F16 scales")
        if self.format == "awq_gemm":
            check(bits == 4 and not self.symmetric and not self.reorder,
                  "AWQ GEMM needs asymmetric four-bit groups in natural order")
        object.__setattr__(self, "bits", bits)
        object.__setattr__(self, "group_size", size)
        object.__setattr__(self, "min_range", number(self.min_range, "minimum retained range", 0.01, 1.0))
        for field, bound in (("clip_steps", 100), ("zero_radius", 8), ("refinements", 16)):
            object.__setattr__(self, field, integer(getattr(self, field), field, 0, bound))

    @property
    def maximum(self):
        return (1 << self.bits) - 1

    @property
    def minimum_zero(self):
        return int(self.format == "gptq")

    @property
    def packing(self):
        method = "awq" if self.format == "awq_gemm" else "gptq"
        return Packing(method, self.format, self.bits, self.group_size, self.reorder, self.symmetric)

    def metadata(self):
        """Return the quantization_config value consumed by the checkpoint reader."""
        values = dict(quant_method=self.packing.method, bits=self.bits, group_size=self.group_size)
        if self.format == "awq_gemm":
            values.update(version="gemm", backend="autoawq", zero_point=True)
        else:
            values.update(checkpoint_format=self.format, sym=self.symmetric, desc_act=self.reorder)
        return values

    def describe(self):
        return asdict(self)

    def incompatible(self, outputs, inputs):
        """Return an exclusion reason before attempting a conversion."""
        outputs = integer(outputs, "outputs", 1, 1 << 24)
        inputs = integer(inputs, "inputs", 1, 1 << 24)
        if self.format == "awq_gemm":
            if outputs % 8:
                return "AWQ GEMM needs complete blocks of eight outputs"
            if self.group_size != -1 and inputs % self.group_size:
                return "AWQ GEMM needs complete input groups"
        return None

    def projection(self, outputs, inputs, prefix=""):
        reason = self.incompatible(outputs, inputs)
        if reason:
            raise InvalidRequest(reason)
        check(isinstance(prefix, str) and (not prefix or prefix.endswith(".")),
              "expected an empty or dot-terminated projection prefix")
        return Projection(self.packing, prefix, int(outputs), int(inputs), self.reorder)

    def byte_count(self, outputs, inputs):
        plan = self.projection(outputs, inputs)
        words = plan.weight_shape[0] * plan.weight_shape[1] + plan.zero_shape[0] * plan.zero_shape[1]
        scales = plan.groups * plan.outputs * (2 if self.scale_type == "F16" else 4)
        return 4 * (words + (plan.inputs if plan.indexed else 0)) + scales
