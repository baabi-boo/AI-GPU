# SPDX-License-Identifier: Apache-2.0
"""Backward live-variable analysis over the physical operands of a linked tile entry.

Each bit denotes an integer or floating-point register. A live bit
means a scalar path can read the register before overwriting it. This
counts values in the instruction stream, including implicit WMMA
operands. It does not predict how many threads are active on a path.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from ..ir.types import integer
from ..rv64.audit import category
from ..rv64x.matrix import Role
from ..sparse import Instruction as Sparse
from ..wgmma import Instruction as Group
from .encoding import require
from .flow import Flow


_X = (1 << 32)-2
_F = ((1 << 32)-1) << 32
_ALL = _X | _F
_NAMES = tuple(f"x{i}" for i in range(32)) + tuple(f"f{i}" for i in range(32))


def _x(register):
    return (1 << register) & _X


def _f(register):
    return 1 << (register+32)


def _float_group(first, length):
    return ((1 << length)-1) << (32+first)


def names(mask):
    """Convert a bitset into architectural names, excluding the zero register."""
    integer(mask, "physical register mask", 0, (1 << 64)-1)
    require(mask & 1 == 0, "constant x0 cannot be live")
    return tuple(name for bit, name in enumerate(_NAMES) if mask & (1 << bit))


@dataclass(frozen=True, slots=True)
class Access:
    reads: int
    writes: int
    opaque: bool = False

    def before(self, after):
        return self.reads | (after & ~self.writes)

    def describe(self):
        return {"inputs": names(self.reads), "outputs": names(self.writes), "opaque": self.opaque}


_UNKNOWN = Access(_ALL, 0, True)
_NONE = Access(0, 0)


def _float(word, a, b, d):
    kind = word >> 27
    if kind in (0, 1, 2, 3, 4, 5):
        return Access(_f(a) | _f(b), _f(d))
    if kind in (8, 11):   # precision change, square root
        return Access(_f(a), _f(d))
    if kind == 20:        # compare
        return Access(_f(a) | _f(b), _x(d))
    if kind in (24, 28):  # numeric conversion, move to x or classify
        return Access(_f(a), _x(d))
    if kind in (26, 30):  # conversion or bitwise copy from x
        return Access(_x(a), _f(d))
    return _UNKNOWN


def _custom(word, a, b, d):
    kind = category(word)
    if kind == "wmma":
        # Operand fields carry format codes. The matrix unit implicitly
        # consumes the same physical fragment files as the inline asm.
        left = _float_group(Role.A.first_register, 4 if Sparse.matches(word) else 8)
        right = _float_group(Role.B.first_register, 8)
        sums = _float_group(Role.C.first_register, 8)
        return Access(left | right | sums, sums)
    if kind == "wgmma":
        matrix = Group.decode(word)
        left = _float_group(24, 4) if matrix.register_left else _x(10)
        sums = _float_group(0, matrix.accumulators)
        return Access(left | _x(11) | sums, sums)
    if kind in ("scale_load", "selector_load"):
        return Access(_x(a), 0)
    if kind == "dxa":
        return Access(_x(a) | _x(b), 0)
    if kind == "butterfly":
        return Access(_x(a) | _x(b), _x(d))
    if word >> 25 == 0:
        if kind == "split":
            return Access(_x(a), _x(d))
        if kind == "join":
            return Access(_x(a), 0)
        if kind in ("barrier", "predicate"):
            return Access(_x(a) | _x(b), 0)
        subop = word >> 12 & 7
        if subop == 6:    # asynchronous barrier arrive, expect or wait
            return Access(_x(a) | _x(b), _x(d))
        if subop == 0:    # set active thread mask
            return Access(_x(a), 0)
    return _UNKNOWN


def operands(word: int) -> Access:
    """Decode a linked RV64 I/M/A/F/D or targeted Vortex instruction.

    For calls, indirect effects of the callee are unavailable. Keep
    all inputs live and omit kills. Register names for a zero-immediate
    return are explicit because exported device stages return void.
    """
    integer(word, "instruction word", 0, 0xffffffff)
    op = word & 127
    a, b, d = word >> 15 & 31, word >> 20 & 31, word >> 7 & 31
    if op in (0x67, 0x6F) and d in (1, 5):
        return _UNKNOWN
    if op in (0x03, 0x13, 0x1B, 0x67):
        return Access(_x(a), _x(d))
    if op in (0x17, 0x37, 0x6F):
        return Access(0, _x(d))
    if op in (0x23, 0x63):
        return Access(_x(a) | _x(b), 0)
    if op in (0x2F, 0x33, 0x3B):
        return Access(_x(a) | _x(b), _x(d))
    if op == 0x0F:
        return _NONE
    if op == 0x73:
        subop = word >> 12 & 7
        if subop in (1, 2, 3):
            return Access(_x(a), _x(d))
        if subop in (5, 6, 7):
            return Access(0, _x(d))
        return _UNKNOWN
    if op == 0x07:
        return Access(_x(a), _f(d))
    if op == 0x27:
        return Access(_x(a) | _f(b), 0)
    if op in (0x43, 0x47, 0x4B, 0x4F):
        return Access(_f(a) | _f(b) | _f(word >> 27), _f(d))
    if op == 0x53:
        return _float(word, a, b, d)
    if op == 0x0B:
        return _custom(word, a, b, d)
    return _UNKNOWN


@dataclass(frozen=True, slots=True)
class Summary:
    """Reads before a block's first write and all definite scalar writes."""

    uses: int
    definitions: int
    opaque: tuple[int, ...]
    external: bool

    @classmethod
    def of(cls, block):
        uses = writes = 0
        unknown = []
        for i, word in enumerate(block.words):
            access = operands(word)
            if access.opaque:
                unknown.append(block.pc + 4*i)
            uses |= access.reads & ~writes
            writes |= access.writes
        escaped = any(not edge.through and edge.kind not in ("return", "call", "indirect_call")
                      for edge in block.exits)
        return cls(uses, writes, tuple(unknown), escaped)


def _solve(flow, summaries, steps):
    """Least fixed point by predecessor propagation over the reachable graph."""
    count = len(flow.blocks)
    entering = [0]*count
    leaving = [_ALL if item.external else 0 for item in summaries]
    queue = deque(reversed(flow.order))
    pending = set(queue)
    visits = 0
    while queue:
        src = queue.popleft()
        pending.remove(src)
        item = summaries[src]
        visits += 1
        require(visits <= steps, "register analysis step quota exceeded")
        value = item.uses | (leaving[src] & ~item.definitions)
        if entering[src] == value:
            continue
        entering[src] = value
        for prev in flow.incoming[src]:
            visits += 1
            require(visits <= steps, "register analysis step quota exceeded")
            if flow.intervals[prev][0] >= 0 and value & ~leaving[prev]:
                leaving[prev] |= value
                if prev not in pending:
                    queue.append(prev)
                    pending.add(prev)
    return tuple(entering), tuple(leaving), visits


@dataclass(frozen=True, slots=True)
class Peak:
    """Maximum pressure at an instruction boundary with a reproducible witness."""

    pc: int
    mask: int

    @property
    def count(self):
        return self.mask.bit_count()

    def describe(self):
        return {"pc": self.pc, "count": self.count, "live": names(self.mask)}


@dataclass(frozen=True, slots=True)
class Live:
    block: int
    entering: int
    leaving: int
    integer: Peak
    floating: Peak
    combined: Peak

    def describe(self):
        return {
            "block": self.block, "entering": names(self.entering), "leaving": names(self.leaving),
            "integer": self.integer.describe(), "floating": self.floating.describe(),
            "combined": self.combined.describe(),
        }


def _peak(block, before, after):
    """Recover per-instruction pressure using only the two block boundary states."""
    # Visit boundaries from high to low addresses. An equal peak thus
    # retains the first address, even when several paths meet there.
    peaks = [Peak(block.end, after & mask) for mask in (_X, _F, _ALL)]
    live = after
    for i in range(len(block.words)-1, -1, -1):
        live = operands(block.words[i]).before(live)
        for j, mask in enumerate((_X, _F, _ALL)):
            value = live & mask
            if value.bit_count() >= peaks[j].count:
                peaks[j] = Peak(block.pc + 4*i, value)
    require(live == before, "live register transfer disagrees with fixed point")
    return Live(block.index, before, after, *peaks)


@dataclass(frozen=True, slots=True, init=False)
class Pressure:
    """Static register pressure, skipping unreachable blocks and marking conservative joins."""

    live: tuple[Live, ...]
    unknown: tuple[int, ...]
    external: tuple[int, ...]
    steps: int

    def __init__(self, flow, *, steps=1 << 23):
        require(type(flow) is Flow, "expected a scalar control graph")
        integer(steps, "liveness quota", 1, 1 << 28)
        summaries = tuple(Summary.of(block) for block in flow.blocks)
        entering, leaving, visits = _solve(flow, summaries, steps)
        reachable = sorted(flow.order)
        live = tuple(_peak(flow.blocks[i], entering[i], leaving[i]) for i in reachable)
        unknown = tuple(pc for i in reachable for pc in summaries[i].opaque)
        external = tuple(i for i in reachable if summaries[i].external)
        object.__setattr__(self, "live", live)
        object.__setattr__(self, "unknown", unknown)
        object.__setattr__(self, "external", external)
        object.__setattr__(self, "steps", visits)

    def peak(self, kind="combined"):
        require(kind in ("integer", "floating", "combined"), "invalid register class")
        return max((getattr(item, kind) for item in self.live), key=lambda p: (p.count, -p.pc))

    def describe(self, *, blocks=True):
        result = {
            "entry_inputs": names(self.live[0].entering),
            "integer": self.peak("integer").describe(),
            "floating": self.peak("floating").describe(),
            "combined": self.peak().describe(),
            "opaque_sites": self.unknown, "external_blocks": self.external,
            "analysis_steps": self.steps,
        }
        if blocks:
            result["blocks"] = [item.describe() for item in self.live]
        return result
