# SPDX-License-Identifier: Apache-2.0
"""DXA issue planning and relocation records for the command processor.

Each block load is one kernel containing one issue per logical CTA tile.
Descriptor lifetimes extend across launches. Distinct issue coordinates
do not require reprogramming a descriptor on the host.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
import struct

from ..ir import InvalidIR, Node
from ..ir.dxa import BlockLoad, DCR_COUNT, Descriptor, Register
from ..ir.types import MAX_ADDRESS, integer
from ..passes import MemoryPlan


MAX_REGISTER_WRITES = 21
MAX_ISSUE_RECORD = 16 + 8 * MAX_REGISTER_WRITES


def instruction(rank: int) -> int:
    """Expected vx_dxa_issue_Nd_wg R instruction in sw/kernel/include/vx_dxa.h."""
    integer(rank, "DXA rank", 1, 5)
    rs2 = 0 if rank <= 2 else 30
    return (3 << 25) | (rs2 << 20) | (31 << 15) | 0x0B


@dataclass(frozen=True, slots=True)
class Binding:
    """Immutable descriptor keyed on the relocated arena offset."""

    descriptor: Descriptor
    offset: int

    def __post_init__(self):
        if type(self.descriptor) is not Descriptor:
            raise InvalidIR("expected a checked DXA binding")
        self.descriptor.encode(self.offset, 0)

    def relocate(self, arena: int, slot: int) -> tuple[Register, ...]:
        maximum = MAX_ADDRESS + 1 - self.descriptor.storage_bytes - self.offset
        integer(arena, "DXA arena base", 0, maximum)
        return self.descriptor.encode(arena + self.offset, slot)


@dataclass(frozen=True, slots=True)
class Assignment:
    """Slot reuse is valid only while the corresponding binding remains resident."""

    binding: Binding
    slot: int
    update: bool

    def __post_init__(self):
        integer(self.slot, "DXA slot", 0, DCR_COUNT - 1)
        if type(self.update) is not bool or type(self.binding) is not Binding:
            raise InvalidIR("expected a checked slot and residency flag")


def allocate(bindings: tuple[Binding, ...], *, slots: int = DCR_COUNT) -> tuple[Assignment, ...]:
    """Minimize full descriptor updates by evicting the most distant next user.

    All descriptors occupy a single slot. On a miss each candidate frees
    exactly one slot. A slot with no later users is always preferred.
    """
    integer(slots, "DXA slot budget", 1, DCR_COUNT)
    if type(bindings) is not tuple or any(type(b) is not Binding for b in bindings):
        raise InvalidIR("expected a schedule of DXA bindings")
    uses = defaultdict(deque)
    for index, binding in enumerate(bindings):
        uses[binding].append(index)

    def priority(binding):
        later = uses[binding]
        return (later[0] if later else len(bindings), -resident[binding])

    schedule = []
    resident = {}
    for binding in bindings:
        uses[binding].popleft()
        update = binding not in resident
        if update:
            if len(resident) < slots:
                slot = len(resident)
            else:
                evicted = max(resident, key=priority)
                slot = resident.pop(evicted)
            resident[binding] = slot
        schedule.append(Assignment(binding, resident[binding], update))
    return tuple(schedule)


@dataclass(frozen=True, slots=True)
class Issue:
    """One cooperative load from a bound source with a dynamic coordinate matrix."""

    operation: Node
    load: BlockLoad
    assignment: Assignment

    def __post_init__(self):
        if type(self.operation) is not Node or self.operation.kind != "block_load":
            raise InvalidIR("DXA issue requires a block_load operation")
        if type(self.load) is not BlockLoad or type(self.assignment) is not Assignment:
            raise InvalidIR("DXA issue requires a block and slot assignment")
        if self.load.descriptor != self.assignment.binding.descriptor:
            raise InvalidIR("DXA issue disagrees with its resident descriptor")
        if self.load.attributes() != self.operation.options:
            raise InvalidIR("DXA issue differs from operation attributes")
        if self.operation.type.shape[1:] != self.load.shape:
            raise InvalidIR("DXA issue differs from the result shape")

    @property
    def programs(self) -> int:
        return self.operation.type.shape[0]

    @property
    def rank(self) -> int:
        return self.load.descriptor.rank

    @property
    def words(self) -> tuple[Register, ...]:
        if not self.assignment.update:
            return ()
        return self.assignment.binding.relocate(0, self.assignment.slot)

    @property
    def local_bytes(self) -> int:
        return (self.load.descriptor.tile_bytes + 7) & ~7

    @property
    def estimated_work(self) -> int:
        return self.operation.type.numel + self.rank * self.programs

    def record(self, ordinal: int) -> bytes:
        integer(ordinal, "DXA stage", 1, (1 << 32) - 1)
        writes = self.words
        header = struct.pack("<4I", ordinal, self.assignment.slot, self.rank, len(writes))
        return header + b"".join(struct.pack("<II", r.address, r.value) for r in writes)

    def describe(self) -> dict:
        return {
            "descriptor": self.load.descriptor.describe(),
            "physical_base_offset": self.assignment.binding.offset,
            "slot": self.assignment.slot,
            "dcr_writes": len(self.words),
            "local_strides_elements": self.load.local_steps,
            "expected_instruction": instruction(self.rank),
            "logical_windows": self.programs,
        }


def schedule_issues(plan: MemoryPlan) -> dict[str, Issue]:
    """Assign physical slots after arena allocation, in actual dispatch order."""
    operations = []
    bindings = []
    for node in plan.graph.nodes:
        if node.kind != "block_load":
            continue
        source = node.inputs[0]
        load = BlockLoad.parse(plan.graph.types[source], node.attrs)
        allocation = plan.storage[source]
        offset = allocation.offset + load.base_offset
        binding = Binding(load.descriptor, offset)
        if offset + binding.descriptor.storage_bytes > plan.nbytes:
            raise InvalidIR(f"{node.name}: DXA source exceeds arena")
        operations.append((node, load))
        bindings.append(binding)
    return {
        node.name: Issue(node, load, placement)
        for (node, load), placement in zip(operations, allocate(tuple(bindings)), strict=True)
    }
