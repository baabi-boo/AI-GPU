# SPDX-License-Identifier: Apache-2.0
"""Replay register transfers symbolically, independently of allocator heuristics."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..ir import InvalidIR
from ..ir.types import integer
from .liveness import MAX_VALUES, Liveness


ALLOCATORS = ("linear", "color")
KINDS = ("load", "eval", "spill", "reload", "write")


@dataclass(frozen=True, slots=True)
class Action:
    """Data movement or arithmetic for one field of a per-lane register frame."""

    kind: str
    value: int
    register: int
    sources: tuple[int, ...] = ()
    slot: int | None = None

    def __post_init__(self):
        if type(self.kind) is not str or self.kind not in KINDS:
            raise InvalidIR("unknown register action")
        integer(self.value, "virtual value", 0, MAX_VALUES-1)
        integer(self.register, "physical register", 0, 31)
        if type(self.sources) is not tuple or len(self.sources) > 2:
            raise InvalidIR("expected at most two physical operands")
        if bool(self.sources) != (self.kind == "eval"):
            raise InvalidIR("only evaluation needs register operands")
        for operand in self.sources:
            integer(operand, "operand register", 0, 31)
        if self.kind in ("spill", "reload"):
            integer(self.slot, "spill slot", 0, MAX_VALUES-1)
        elif self.slot is not None:
            raise InvalidIR("only local transfers address spill slots")

    def describe(self):
        record = {"kind": self.kind, "value": self.value, "register": self.register}
        if self.sources:
            record["sources"] = self.sources
        if self.slot is not None:
            record["slot"] = self.slot
        return record


@dataclass(frozen=True, slots=True)
class Frame:
    """Register and spill identities immediately after an action, including stale locations."""

    index: int
    action: Action
    registers: tuple[int | None, ...]
    slots: tuple[int | None, ...]


@dataclass(frozen=True, slots=True)
class Cost:
    """Static per-result instruction and data movement counts."""

    registers_used: int
    slots: int
    loads: int
    reloads: int
    spills: int
    operations: int
    repeated_loads: int

    @property
    def instructions(self):
        return self.loads+self.reloads+self.spills+self.operations+1

    @property
    def traffic(self):
        """Global and local scalar transfers, with the final output included."""
        return self.loads+self.reloads+self.spills+1

    def describe(self):
        return {**asdict(self), "instructions": self.instructions, "traffic": self.traffic}


def _cost(actions, arity):
    n = len({item.register for item in actions})
    slots = {item.slot for item in actions if item.slot is not None}
    if slots != set(range(len(slots))):
        raise InvalidIR("spill slots must form a compact address range")
    loads = sum(a.kind == "load" for a in actions)
    reloads = sum(a.kind == "reload" for a in actions)
    spills = sum(a.kind == "spill" for a in actions)
    operations = sum(a.kind == "eval" for a in actions)
    return Cost(n, len(slots), loads, reloads, spills, operations, loads-arity)


def _replay(live, registers, slots, actions):
    """Check every source and destination as if all registers and slots were initially empty."""
    block = live.block
    bank = [None]*registers
    local = [None]*slots
    expected = 0
    for index, item in enumerate(actions):
        number = integer(item.value, "virtual register", 0, block.result)
        reg = integer(item.register, "physical register", 0, registers-1)
        if item.kind == "load":
            if number >= block.arity:
                raise InvalidIR("global load of a computed temporary")
            bank[reg] = number
        elif item.kind == "eval":
            if expected >= len(live.sequence) or live.sequence[expected] != number:
                raise InvalidIR("unexpected evaluation order")
            operands = tuple(bank[integer(i, "physical source", 0, registers-1)] for i in item.sources)
            if operands != block.args(number):
                raise InvalidIR(f"action {index}: wrong operand identities {operands} for value {number}")
            bank[reg] = number
            expected += 1
        elif item.kind == "spill":
            if number < block.arity or bank[reg] != number:
                raise InvalidIR(f"action {index}: invalid spilled value")
            local[item.slot] = number
        elif item.kind == "reload":
            if local[item.slot] != number:
                raise InvalidIR(f"action {index}: spill slot does not hold value {number}")
            bank[reg] = number
        else:
            if index != len(actions)-1 or number != block.result or bank[reg] != block.result:
                raise InvalidIR(f"action {index}: wrong register or position for output write")
        yield Frame(index, item, tuple(bank), tuple(local))
    if expected != len(live.sequence) or actions[-1].kind != "write":
        raise InvalidIR("register stream did not finish with the computed output")


@dataclass(frozen=True, slots=True)
class Allocation:
    """A fully checked mapping from a particular SSA order to bounded physical registers."""

    live: Liveness
    algorithm: str
    registers: int
    actions: tuple[Action, ...]
    cost: Cost = field(init=False)

    def __post_init__(self):
        if (type(self.live) is not Liveness or type(self.algorithm) is not str
                or self.algorithm not in ALLOCATORS):
            raise InvalidIR("expected a liveness analysis and an allocation algorithm")
        integer(self.registers, "available registers", 2, 32)
        if (type(self.actions) not in (tuple, list) or not 1 <= len(self.actions) <= MAX_VALUES*8
                or not all(type(a) is Action for a in self.actions)):
            raise InvalidIR("expected a bounded register action stream")
        actions = tuple(self.actions)
        count = _cost(actions, self.live.block.arity)
        for _ in _replay(self.live, self.registers, count.slots, actions):
            pass
        object.__setattr__(self, "actions", actions)
        object.__setattr__(self, "cost", count)

    def trace(self):
        """Inspect physical storage after each action in execution order."""
        return _replay(self.live, self.registers, self.cost.slots, self.actions)

    def describe(self):
        return {
            "algorithm": self.algorithm, "registers": self.registers, "cost": self.cost.describe(),
            "liveness": self.live.describe(), "actions": [action.describe() for action in self.actions],
        }


class Slots:
    """Assign one stable local home per saved live value, reusing the lowest free location."""

    def __init__(self):
        self.locations = {}
        self._unused = set()
        self._count = 0

    def assign(self, value):
        if value in self.locations:
            raise InvalidIR("virtual value is already saved")
        if self._unused:
            slot = min(self._unused)
            self._unused.remove(slot)
        else:
            slot = self._count
            self._count += 1
        self.locations[value] = slot
        return slot

    def release(self, value):
        if value in self.locations:
            self._unused.add(self.locations.pop(value))
