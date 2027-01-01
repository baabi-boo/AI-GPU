# SPDX-License-Identifier: Apache-2.0
"""Instruction inventory directly from kernel words, cross-checked against llvm-objdump."""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import asdict, dataclass
from io import BytesIO
import re

from ..ir import InvalidIR
from ..mx import Instruction, Load, Sequence
from ..rv64x import MatrixInstruction
from ..sparse import Instruction as SparseInstruction, Load as SparseLoad
from ..wgmma import Instruction as GroupInstruction
from .dxa import instruction as dxa_instruction
from .elf import Entry, Image


MAX_DUMP = 64 << 20
_INSTRUCTION = re.compile(rb"^[ \t]*([0-9a-f]{1,16}):[ \t]+([0-9a-f]{8})[ \t]+\S+")
_CATEGORIES = {
    0x03: "load",
    0x07: "float_load",
    0x0F: "fence",
    0x13: "integer",
    0x17: "address",
    0x1B: "integer",
    0x23: "store",
    0x27: "float_store",
    0x2F: "atomic",
    0x33: "integer",
    0x37: "integer",
    0x3B: "integer",
    0x43: "fma",
    0x47: "fma",
    0x4B: "fma",
    0x4F: "fma",
    0x53: "float",
    0x63: "branch",
    0x67: "indirect",
    0x6F: "direct",
    0x73: "system",
}


@dataclass(frozen=True, slots=True)
class Site:
    pc: int
    instruction: MatrixInstruction | Instruction | GroupInstruction | SparseInstruction | Load | SparseLoad

    def describe(self) -> dict:
        return {"pc": self.pc, **self.instruction.describe()}


@dataclass(frozen=True, slots=True)
class Inventory:
    """Static counts in the entry body. Out-of-line calls are counted once at each call site."""

    name: str
    mix: tuple[tuple[str, int], ...]
    stack_accesses: int
    direct_calls: int
    back_edges: int
    external_jumps: int
    longest_branch: int
    matrix_sites: tuple[Site, ...] = ()
    dxa_sites: tuple[tuple[int, int], ...] = ()
    scale_sites: tuple[Site, ...] = ()
    butterfly_sites: tuple[tuple[int, int], ...] = ()
    selector_sites: tuple[Site, ...] = ()
    scan_sites: tuple[tuple[int, int], ...] = ()

    @property
    def instructions(self) -> int:
        return sum(number for _, number in self.mix)

    def describe(self) -> dict:
        record = {**asdict(self), "mix": dict(self.mix), "instructions": self.instructions}
        if self.matrix_sites:
            record["matrix_sites"] = [site.describe() for site in self.matrix_sites]
        else:
            del record["matrix_sites"]
        if not self.dxa_sites:
            del record["dxa_sites"]
        if not self.butterfly_sites:
            del record["butterfly_sites"]
        if not self.scan_sites:
            del record["scan_sites"]
        if self.scale_sites:
            record["scale_sites"] = [site.describe() for site in self.scale_sites]
        else:
            del record["scale_sites"]
        if self.selector_sites:
            record["selector_sites"] = [site.describe() for site in self.selector_sites]
        else:
            del record["selector_sites"]
        return record

    def check_attention(self):
        """One reduction needs three exchanges for a complete eight-lane warp."""
        self.check_collectives("online attention", 3, 2)

    def check_collectives(self, operator: str, shuffles: int, barriers: int):
        if len(self.butterfly_sites) < shuffles:
            raise InvalidIR(f"{self.name}: missing {operator} shuffle reduction")
        mix = dict(self.mix)
        if mix.get("butterfly", 0) != len(self.butterfly_sites) or mix.get("barrier", 0) < barriers:
            raise InvalidIR(f"{self.name}: inconsistent {operator} collectives")
        for pc, word in self.butterfly_sites:
            if category(word) != "butterfly":
                raise InvalidIR(f"{self.name} at {pc:#x}: unexpected shuffle encoding")

    def check_scan(self, up: int, index: int):
        """Check the linked scan network as well as the category totals."""
        counts = Counter(category(word) for _, word in self.scan_sites)
        mix = dict(self.mix)
        if (counts != Counter(shift_up=up, shuffle_index=index)
                or mix.get("shift_up", 0) != up or mix.get("shuffle_index", 0) != index
                or any(mix.get(k) for k in ("barrier", "butterfly", "shift_down"))):
            raise InvalidIR(f"{self.name}: inconsistent linked cooperative scan network")

    def check_dxa(self, rank: int | None):
        if rank is not None and not self.dxa_sites:
            raise InvalidIR(f"{self.name}: expected DXA issue missing from linked entry")
        if len(self.dxa_sites) != dict(self.mix).get("dxa", 0):
            raise InvalidIR(f"{self.name}: inconsistent DXA issue count")
        for pc, word in self.dxa_sites:
            if rank is None or word != dxa_instruction(rank):
                raise InvalidIR(f"{self.name} at {pc:#x}: unexpected DXA encoding")

    def check_matrix(self, required: MatrixInstruction | Instruction | GroupInstruction | SparseInstruction | None):
        """Match the expected collective to the bytes in this entry, independent of labels."""
        if required is not None and not self.matrix_sites:
            raise InvalidIR(f"{self.name}: expected WMMA missing from linked entry")
        expected_group = len(self.matrix_sites) if type(required) is GroupInstruction else 0
        if dict(self.mix).get("wgmma", 0) != expected_group:
            raise InvalidIR(f"{self.name}: inconsistent WGMMA site count")
        if len(self.matrix_sites) - expected_group != dict(self.mix).get("wmma", 0):
            raise InvalidIR(f"{self.name}: inconsistent WMMA site count")
        count = 2*len(self.matrix_sites) if type(required) is Instruction else 0
        if len(self.scale_sites) != count or dict(self.mix).get("scale_load", 0) != count:
            raise InvalidIR(f"{self.name}: unexpected WMMA scale load count")
        selectors = len(self.matrix_sites) if type(required) is SparseInstruction else 0
        if len(self.selector_sites) != selectors or dict(self.mix).get("selector_load", 0) != selectors:
            raise InvalidIR(f"{self.name}: unexpected sparse selector load count")
        for i, site in enumerate(self.matrix_sites):
            if site.instruction != required:
                raise InvalidIR(f"{self.name} at {site.pc:#x}: unexpected WMMA encoding")
            if selectors:
                load = self.selector_sites[i]
                if (load.pc != site.pc-4 or type(load.instruction) is not SparseLoad
                        or load.instruction.matrix != required):
                    raise InvalidIR(f"{self.name} at {site.pc:#x}: invalid sparse metadata bundle")
            if count:
                a, b = self.scale_sites[2*i:2*i+2]
                if (a.pc, b.pc) != (site.pc-8, site.pc-4):
                    raise InvalidIR(f"{self.name} at {site.pc:#x}: nonadjacent MX load bundle")
                Sequence(required, a.instruction, b.instruction)


def category(word: int) -> str:
    """Decode the major opcode, including multiply/divide and Vortex split/join."""
    opcode = word & 127
    if opcode in (0x33, 0x3B) and word >> 25 == 1:
        return "division" if word & (1 << 14) else "multiply"
    if opcode == 0x0B:
        if word >> 25 == 1 and word & (1 << 14):
            return ("shift_up", "shift_down", "butterfly", "shuffle_index")[word >> 12 & 3]
        if word >> 25 == 3 and (word >> 12 & 7) == 0:
            return "dxa"
        if MatrixInstruction.matches(word):
            return "wmma"
        if GroupInstruction.matches(word):
            return "wgmma"
        if Load.matches(word):
            return "scale_load"
        if SparseLoad.matches(word):
            return "selector_load"
        name = {2: "split", 3: "join", 4: "barrier", 5: "predicate"}
        return name.get(word >> 12 & 7, "custom0")
    if opcode in (0x2B, 0x5B, 0x7B):
        return {0x2B: "custom1", 0x5B: "custom2", 0x7B: "custom3"}[opcode]
    if opcode not in _CATEGORIES:
        raise InvalidIR(f"unsupported instruction encoding {word:#010x}")
    return _CATEGORIES[opcode]


def relative_jump(word: int) -> int:
    """Reconstruct a signed B- or J-immediate in byte units."""
    opcode = word & 127
    sign = -(word >> 31)
    if opcode == 0x63:
        return ((sign << 12) | ((word >> 7 & 1) << 11) | ((word >> 25 & 63) << 5)
                | ((word >> 8 & 15) << 1))
    if opcode == 0x6F:
        return ((sign << 20) | (word & 0xFF000) | ((word >> 20 & 1) << 11)
                | ((word >> 21 & 1023) << 1))
    raise InvalidIR("expected a direct jump or branch")


class _Function:
    def __init__(self, entry: Entry):
        self.entry = entry
        self.next = entry.pc
        self.stack = self.calls = self.back = self.external = self.longest = 0
        self.mix = Counter()
        self.matrix_sites = []
        self.dxa_sites = []
        self.scale_sites = []
        self.selector_sites = []
        self.butterfly_sites = []
        self.scan_sites = []

    def add(self, image: Image, pc: int, word: int, vxbin: bytes):
        offset = 16 + pc - image.entry_pc
        if self.next != pc or int.from_bytes(vxbin[offset:offset + 4], "little") != word:
            raise InvalidIR(f"{self.entry.name} at {pc:#x}: disassembly instruction mismatch")
        self.next += 4
        kind = category(word)
        self.mix[kind] += 1
        if kind == "wmma":
            decoder = Instruction if Instruction.matches(word) else MatrixInstruction
            if SparseInstruction.matches(word):
                decoder = SparseInstruction
            self.matrix_sites.append(Site(pc, decoder.decode(word)))
        if kind == "wgmma":
            self.matrix_sites.append(Site(pc, GroupInstruction.decode(word)))
        if kind == "scale_load":
            self.scale_sites.append(Site(pc, Load.decode(word)))
        if kind == "selector_load":
            self.selector_sites.append(Site(pc, SparseLoad.decode(word)))
        if kind == "dxa":
            self.dxa_sites.append((pc, word))
        if kind == "butterfly":
            self.butterfly_sites.append((pc, word))
        if kind in ("shift_up", "shuffle_index"):
            self.scan_sites.append((pc, word))
        if kind in ("load", "store", "float_load", "float_store") and (word >> 15 & 31) == 2:
            self.stack += 1
        if kind not in ("direct", "branch"):
            return
        delta = relative_jump(word)
        target = pc + delta
        if target % 4 or not any(seg.flags & 1 and seg.address <= target < seg.address + seg.file_bytes
                                 for seg in image.segments):
            raise InvalidIR(f"{self.entry.name} at {pc:#x}: jump outside executable storage")
        self.longest = max(self.longest, abs(delta))
        if kind == "direct" and word >> 7 & 31 in (1, 5):
            self.calls += 1
        elif not self.entry.pc <= target < self.entry.pc + self.entry.size:
            self.external += 1
        elif delta <= 0:
            self.back += 1

    def finish(self) -> Inventory:
        if self.next != self.entry.pc + self.entry.size:
            raise InvalidIR(f"{self.entry.name}: incomplete disassembly")
        return Inventory(self.entry.name, tuple(sorted(self.mix.items())), self.stack,
                         self.calls, self.back, self.external, self.longest, tuple(self.matrix_sites),
                         tuple(self.dxa_sites), tuple(self.scale_sites), tuple(self.butterfly_sites),
                         tuple(self.selector_sites), tuple(self.scan_sites))


def audit(image: Image, vxbin: bytes, dump: bytes) -> tuple[Inventory, ...]:
    """Require every four-byte instruction in every launch entry exactly once."""
    if type(dump) is not bytes or not 0 < len(dump) <= MAX_DUMP:
        raise InvalidIR("bad disassembly size")
    functions = {entry.pc: _Function(entry) for entry in image.entries}
    starts = sorted(functions)
    for line in BytesIO(dump):
        if len(line) > 8192:
            raise InvalidIR("overlong disassembly record")
        match = _INSTRUCTION.match(line)
        if not match:
            continue
        pc = int(match[1], 16)
        index = bisect_right(starts, pc) - 1
        if index < 0:
            continue
        fn = functions[starts[index]]
        if pc < fn.entry.pc + fn.entry.size:
            fn.add(image, pc, int(match[2], 16), vxbin)
    return tuple(functions[pc].finish() for pc in image.entry_points)
