# SPDX-License-Identifier: Apache-2.0
"""Static per-lane map lowering, local frame layout and transfer accounting."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..ir import InvalidIR, Node, TensorType
from ..ir.maps import Formula
from ..ir.types import integer
from ..passes import CapacityError
from ..regalloc import Dependencies, Search
from .encoding import Word, encode, validate_entry
from .policy import FREGS, LANES, Policy
from .select import Selection, select


@dataclass(frozen=True, slots=True)
class Scratch:
    """A private spill array per lane.

    Interleaving sends each lane to its own 8-byte bank word. Two
    adjacent slots share that word. A compact tail layout can avoid
    padding when the local memory budget is tight.
    """

    threads: int
    slots: int
    interleave: bool = True

    def __post_init__(self):
        integer(self.threads, "block size", LANES, 8*LANES)
        if self.threads % LANES:
            raise InvalidIR("map scratch requires whole warps")
        integer(self.slots, "spill slots", 0, 32)
        if type(self.interleave) is not bool:
            raise InvalidIR("expected a boolean layout selector")

    @property
    def stride(self):
        return 8 if self.interleave else 4

    @property
    def padded(self):
        return self.slots + int(self.interleave and self.slots % 2)

    @property
    def nbytes(self):
        return self.threads*self.padded*4

    @property
    def warp_bytes(self):
        return self.padded*LANES*4

    def displacement(self, slot):
        """Immediate in flw/fsw relative to the thread's private frame pointer."""
        integer(slot, "spill slot", 0, self.slots-1)
        row, byte = divmod(slot*4, self.stride)
        return row*self.stride*LANES + byte

    def slot(self, displacement):
        integer(displacement, "scratch displacement", 0, self.warp_bytes-4)
        row, byte = divmod(displacement, self.stride*LANES)
        if byte % 4 or byte >= self.stride:
            raise InvalidIR("unexpected displacement in spill frame")
        return integer((row*self.stride+byte)//4, "spill number", 0, self.slots-1)

    def offset(self, tid, slot):
        """Return the byte address within this CTA's allocation."""
        integer(tid, "local thread", 0, self.threads-1)
        warp, lane = divmod(tid, LANES)
        return warp*self.warp_bytes + self.displacement(slot) + lane*self.stride

    def owner(self, offset):
        """Invert a reported local access into its thread and spill number."""
        integer(offset, "local word address", 0, self.nbytes-4)
        if offset % 4:
            raise InvalidIR("misaligned FP32 spill address")
        warp, relative = divmod(offset, self.warp_bytes)
        lane = relative//self.stride % LANES
        return warp*LANES+lane, self.slot(relative-lane*self.stride)


@dataclass(frozen=True, slots=True)
class Program:
    """A checked lowering of one TensorIR scalar map for an RV64 tile."""

    operation: Node
    operands: tuple[TensorType, ...]
    block: int
    policy: Policy = Policy()
    formula: Formula = field(init=False)
    selection: Selection = field(init=False)
    search: Search = field(init=False)
    words: tuple[Word, ...] = field(init=False)
    scratch: Scratch = field(init=False)

    def __post_init__(self):
        if type(self.operation) is not Node or type(self.policy) is not Policy:
            raise InvalidIR("expected a scalar_map node and policy")
        if type(self.operands) not in (tuple, list):
            raise InvalidIR("expected scalar map operand types")
        p = self.policy
        formula = Formula.from_node(self.operation)
        output = formula.types(self.operands)[-1]
        seen = {}
        for name, spec in zip(self.operation.inputs, self.operands, strict=True):
            if name == self.operation.name or seen.setdefault(name, spec) != spec:
                raise InvalidIR("inconsistent scalar operand identity")
        if output != self.operation.type:
            raise InvalidIR("scalar map result type mismatch")
        if formula.arity > p.max_inputs or len(formula.steps) > p.max_ops:
            raise CapacityError("explicit map exceeds region capacity")
        integer(self.block, "block width", LANES, 8*LANES)
        if self.block % LANES:
            raise InvalidIR("incomplete warp in scalar map")
        selection = select(formula, peephole=p.peephole)
        slots = min(32, p.max_local_bytes//(self.block*4))
        search = Search(selection.block, p.registers, max_slots=slots, algorithm=p.algorithm, order=p.order)
        scratch = Scratch(self.block, search.best.cost.slots)
        if scratch.nbytes > p.max_local_bytes:
            scratch = Scratch(self.block, scratch.slots, False)
        words = tuple(encode(selection, search.best, scratch))
        if len(words) != search.best.cost.instructions:
            raise InvalidIR("map instruction counts disagree")
        object.__setattr__(self, "operands", tuple(self.operands))
        object.__setattr__(self, "formula", formula)
        object.__setattr__(self, "selection", selection)
        object.__setattr__(self, "search", search)
        object.__setattr__(self, "scratch", scratch)
        object.__setattr__(self, "words", words)

    @property
    def allocation(self):
        return self.search.best

    @property
    def used_registers(self):
        return tuple(sorted({FREGS[action.register] for action in self.allocation.actions}))

    @property
    def items(self):
        return self.operation.type.numel

    @property
    def local_bytes(self):
        return self.scratch.nbytes

    @property
    def work(self):
        return len(self.words)*self.items

    @property
    def global_traffic(self):
        return (self.allocation.cost.loads+1)*4*self.items

    @property
    def local_traffic(self):
        cost = self.allocation.cost
        return (cost.spills+cost.reloads)*4*self.items

    def verify(self, entry, *, pc=0):
        return validate_entry(self.words, entry, pc)

    def describe(self, *, detail=False):
        winner = self.search.candidates[self.search.selected]
        result = {
            "policy": asdict(self.policy), "chosen": winner.describe(),
            "physical": self.used_registers, "removed": len(self.formula.steps)-len(self.selection.opcodes),
            "items": self.items, "program_words": len(self.words), "work": self.work,
            "scratch": asdict(self.scratch),
            "local_bytes": self.local_bytes, "global_traffic": self.global_traffic,
            "local_traffic": self.local_traffic,
        }
        if detail:
            result.update({
                "formula": self.formula.describe(), "selection": self.selection.describe(),
                "dependencies": Dependencies(self.allocation).describe(),
                "allocation": self.allocation.describe(), "search": self.search.describe(),
                "words": [w.describe() for w in self.words],
            })
        return result
