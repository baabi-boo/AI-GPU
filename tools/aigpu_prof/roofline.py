# SPDX-License-Identifier: Apache-2.0
"""Cycle-based, unit-explicit roofline analysis for independently supplied work counts."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite

from .profile import Measures
from .records import check, real, uint


@dataclass(frozen=True)
class Work:
    operations: int | None = None
    block_bytes: int | None = None
    peak_ops: float | None = None
    peak_bytes: float | None = None

    def __post_init__(self) -> None:
        if self.operations is not None:
            uint(self.operations, "operation count", positive=True)
        if self.block_bytes is not None:
            n = uint(self.block_bytes, "memory block size", positive=True, maximum=1 << 20)
            check(n & (n - 1) == 0, "memory block size must be a power of two")
        check((self.peak_ops is None) == (self.peak_bytes is None), "supply both roofline ceilings")
        if self.peak_ops is not None:
            check(self.operations is not None and self.block_bytes is not None,
                  "roofline requires an operation count and memory block size")
            for name, peak in (("compute ceiling", self.peak_ops), ("memory ceiling", self.peak_bytes)):
                check(real(peak, name) > 0, f"{name} must be positive")
            check(isfinite(self.peak_ops / self.peak_bytes), "ceiling ratio overflows")

    def assumptions(self) -> dict:
        return {key: value for key, value in asdict(self).items() if value is not None}

    def apply(self, m: Measures, cycles: int, requests: int | None) -> list[str]:
        notes = []
        if not self.assumptions():
            return notes
        check(cycles > 0, "work rates require a nonzero cycle count")
        if self.operations is not None:
            m.add("operations", self.operations, "ops", "Work", "Useful operations specified by the caller")
            m.ratio("throughput", self.operations, cycles, "ops/cycle", "Work",
                    "Caller-specified work per maximum active cycle")
            notes.append("Operation count is supplied by the caller and must match the complete workload.")
        if self.block_bytes is None:
            return notes
        check(requests is not None, "a memory counter dump is required to estimate bytes")
        size = uint(requests * self.block_bytes, "estimated memory volume")
        m.add("dram.estimated_bytes", size, "B", "Work", "Off-chip requests times assumed block size")
        m.ratio("dram.estimated_bandwidth", size, cycles, "B/cycle", "Work",
                "Block-equivalent memory bytes per maximum active cycle")
        notes.append(f"Traffic assumes {self.block_bytes} bytes per off-chip request, including writes.")
        if self.operations is None:
            return notes
        m.ratio("intensity", self.operations, size, "ops/B", "Work", "Operations per estimated off-chip byte")
        if self.peak_ops is None:
            return notes
        check(size > 0, "roofline requires nonzero observed memory traffic")
        knee = self.peak_ops / self.peak_bytes
        intensity = self.operations / size
        memory_bound = self.peak_bytes * intensity
        compute_cycles = self.operations / self.peak_ops
        memory_cycles = size / self.peak_bytes
        ceiling = min(self.peak_ops, memory_bound)
        check(ceiling > 0 and isfinite(memory_bound) and isfinite(max(compute_cycles, memory_cycles)),
              "ceiling outside representable range")
        m.add("roofline.crossover", knee, "ops/B", "Roofline", "Intensity at which the two ceilings intersect")
        m.add("roofline.compute_ceiling", self.peak_ops, "ops/cycle", "Roofline",
              "Caller-specified device compute ceiling")
        m.add("roofline.memory_ceiling", memory_bound, "ops/cycle", "Roofline",
              "Caller-specified memory bandwidth times workload intensity")
        m.add("roofline.ceiling", ceiling, "ops/cycle", "Roofline", "Lower throughput ceiling at this intensity")
        m.add("roofline.compute_cycles", compute_cycles, "cycles", "Roofline",
              "Continuous minimum cycles at the supplied compute ceiling")
        m.add("roofline.memory_cycles", memory_cycles, "cycles", "Roofline",
              "Continuous minimum cycles at the supplied memory ceiling")
        m.ratio("roofline.attainment", self.operations / cycles, ceiling, "%", "Roofline",
                "Observed work rate divided by the lower supplied ceiling", scale=100)
        m.ratio("roofline.compute_share", compute_cycles, cycles, "%", "Roofline",
                "Rate relative to the supplied compute ceiling", scale=100)
        m.ratio("roofline.bandwidth_share", memory_cycles, cycles, "%", "Roofline",
                "Estimated bandwidth relative to the supplied memory ceiling", scale=100)
        if self.operations / cycles > ceiling:
            notes.append("Rate exceeds a supplied ceiling. Check the work count, block size, counters and peak assumptions.")
        elif memory_bound < self.peak_ops:
            notes.append("Memory gives the lower theoretical bound at the estimated intensity.")
        elif memory_bound > self.peak_ops:
            notes.append("Compute gives the lower theoretical bound at the estimated intensity.")
        else:
            notes.append("The supplied theoretical compute and bandwidth bounds coincide.")
        notes.append("A theoretical ceiling alone cannot establish which resource limited execution.")
        return notes
