# SPDX-License-Identifier: Apache-2.0
"""Static launch costs and independent admissibility checks for a linked variant."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from ..ir import Tensor, TensorType
from ..ir.codec import type_record
from ..ir.types import check_name, integer
from ..rv64.artifact import Module
from ..rv64.elf import MAX_IMAGE
from ..rv64.metrics import _COMPLETION, completion_bytes
from ..rv64.plan import CP_RING_ENTRIES, LANES, LOCAL_BYTES, MAX_ARENA, MAX_COMPLETIONS, MAX_STAGES, WARPS
from .encoding import MAX_ELF, require


@dataclass(frozen=True, slots=True)
class Signature:
    """Named logical arguments and results, including storage layout."""

    inputs: tuple[tuple[str, TensorType], ...]
    outputs: tuple[tuple[str, TensorType], ...]

    def __post_init__(self):
        for items in (self.inputs, self.outputs):
            require(type(items) is tuple, "signature entries must be immutable")
            names = set()
            for item in items:
                require(type(item) is tuple and len(item) == 2 and type(item[1]) is TensorType,
                        "signature entry requires a name and tensor type")
                name = check_name(item[0], "tensor argument")
                require(name not in names, f"duplicate tensor argument {name!r}")
                names.add(name)
        require(self.outputs, "empty result signature")

    @classmethod
    def of(cls, graph):
        inputs = tuple((arg.name, arg.type) for arg in graph.inputs)
        outputs = tuple((name, graph.types[name]) for name in graph.outputs)
        return cls(inputs, outputs)

    @property
    def input_bytes(self):
        return sum(spec.nbytes for _, spec in self.inputs)

    @property
    def output_bytes(self):
        return sum(spec.nbytes for _, spec in self.outputs)

    def check(self, inputs):
        from collections.abc import Mapping
        require(isinstance(inputs, Mapping), "expected named tensor arguments")
        require(len(inputs) == len(self.inputs), "incorrect argument count")
        for name, spec in self.inputs:
            value = inputs.get(name)
            require(type(value) is Tensor and value.type == spec, f"{name}: expected {spec}")

    def describe(self):
        return {
            "inputs": {name: type_record(spec) for name, spec in self.inputs},
            "outputs": {name: type_record(spec) for name, spec in self.outputs},
            "input_bytes": self.input_bytes,
            "output_bytes": self.output_bytes,
        }


@dataclass(frozen=True, slots=True)
class Footprint:
    """Static counts for a single module. Sizes in bytes include explicit alignment gaps.

    The module extent includes static device memory. The two explicit
    launch buffers hold the TensorIR arena and completion records.
    Driver allocations, allocator rounding, host copies, queue storage
    and per-thread stacks are outside the data buffer estimate.
    """

    elf_bytes: int
    image_bytes: int
    loader_bytes: int
    launch_bytes: int
    arena_bytes: int
    completion_bytes: int
    local_bytes: int
    block_threads: int
    launches: int
    submissions: int
    queue_entries: int
    entry_words: int
    collectives: int
    transfers: int
    spill_bytes: int
    work: int

    def __post_init__(self):
        for item in fields(self):
            integer(getattr(self, item.name), item.name, 0, (1 << 63)-1)
        require(0 < self.elf_bytes <= MAX_ELF and self.image_bytes and self.loader_bytes,
                "invalid module extent")
        require(0 < self.submissions <= self.launches <= MAX_STAGES and self.launch_bytes,
                "invalid dispatch counts")
        require(self.entry_words >= self.launches and self.queue_entries and self.work,
                "missing statically scheduled work")
        require(0 < self.arena_bytes <= MAX_ARENA and self.completion_bytes > 0,
                "missing or oversized launch buffers")
        require(0 < self.block_threads <= LANES*WARPS and self.block_threads % LANES == 0
                and self.local_bytes <= LOCAL_BYTES, "invalid thread block resources")

    @property
    def buffer_bytes(self):
        return self.arena_bytes+self.completion_bytes

    @property
    def upload_bytes(self):
        return self.loader_bytes+self.buffer_bytes

    @classmethod
    def of(cls, module: Module):
        require(type(module) is Module, "expected a checked native module")
        plan = module.plan
        stages = plan.stages
        # CP work includes one optional automatic cache flush per launch,
        # consistent with the plan's command ring admission criterion.
        queue_entries = max(sum(2+(len(s.dxa.words) if s.dxa else 0) for s in batch)
                            for batch in plan.batches)
        matrix = sum(len(row.matrix_sites) for row in module.inventories)
        transfers = sum(len(row.dxa_sites) for row in module.inventories)
        spills = sum(stage.maps.local_traffic for stage in stages if stage.maps)
        return cls(
            len(module.files["kernel.elf"]), module.image.runtime_bytes,
            len(module.image.loader_bytes(module.vxbin)), len(plan.descriptor()),
            plan.scheduled.plan.nbytes, completion_bytes(plan),
            max(s.local_bytes for s in stages), max(s.block for s in stages),
            len(stages), len(plan.batches), queue_entries, sum(i.instructions for i in module.inventories),
            matrix, transfers, spills, plan.work,
        )

    def describe(self):
        return {**asdict(self), "buffer_bytes": self.buffer_bytes, "upload_bytes": self.upload_bytes}


@dataclass(frozen=True, slots=True)
class Constraints:
    """Hard scheduling limits. These values describe the selected execution policy."""

    elf_bytes: int = MAX_ELF
    image_bytes: int = MAX_IMAGE
    buffer_bytes: int = MAX_ARENA+MAX_COMPLETIONS*_COMPLETION.size
    local_bytes: int = LOCAL_BYTES
    block_threads: int = LANES*WARPS
    launches: int = MAX_STAGES
    submissions: int = MAX_STAGES
    queue_entries: int = CP_RING_ENTRIES
    spill_bytes: int = (1 << 63)-1
    work: int = (1 << 63)-1

    def __post_init__(self):
        for item in fields(self):
            integer(getattr(self, item.name), item.name, 0, item.default)

    def violations(self, actual):
        require(type(actual) is Footprint, "expected a measured static footprint")
        reasons = []
        for item in fields(self):
            size = getattr(actual, item.name)
            ceiling = getattr(self, item.name)
            if size > ceiling:
                reasons.append(f"{item.name} needs {size}, limit {ceiling}")
        return tuple(reasons)

    def check(self, actual):
        reasons = self.violations(actual)
        require(not reasons, ", ".join(reasons))

    def describe(self):
        return asdict(self)


PRIORITIES = ("buffer_bytes", "upload_bytes", "arena_bytes", "image_bytes", "local_bytes",
              "entry_words", "launches", "submissions", "queue_entries", "spill_bytes", "work")


def priorities(keys):
    """Normalize an ordered, lexicographic choice of statically known costs."""
    require(type(keys) in (list, tuple) and 0 < len(keys) <= len(PRIORITIES)
            and all(type(name) is str and name in PRIORITIES for name in keys), "invalid dispatch priorities")
    require(len(set(keys)) == len(keys), "repeated dispatch priority")
    return tuple(keys)
