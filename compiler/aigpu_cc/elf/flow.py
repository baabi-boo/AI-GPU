# SPDX-License-Identifier: Apache-2.0
"""Basic blocks, direct control dependencies and natural loops of one compiler entry.

The graph models scalar program counters. A Vortex mask split, join or
barrier remains an instruction in its surrounding block. Calls retain a
return continuation. Unknown indirect and out-of-entry destinations are
visible exits. No edge claims that its condition is feasible at runtime.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import asdict, dataclass
from struct import iter_unpack

from ..ir.types import integer
from ..rv64.audit import category, relative_jump
from .encoding import require
from .program import Program


@dataclass(frozen=True, slots=True)
class AnalysisLimits:
    words: int = 1 << 18
    blocks: int = 1 << 15
    steps: int = 1 << 22
    memberships: int = 1 << 18

    def __post_init__(self):
        integer(self.words, "instruction quota", 1, 1 << 21)
        integer(self.blocks, "basic block quota", 1, 1 << 18)
        integer(self.steps, "analysis step quota", 1, 1 << 28)
        integer(self.memberships, "loop membership quota", 1, 1 << 21)


class _Counter:
    """Bound fixed point iteration on paths with large strongly connected regions."""

    def __init__(self, limits):
        self.limits = limits
        self.visits = 0
        self.members = 0

    def charge(self, count=1):
        self.visits += count
        require(self.visits <= self.limits.steps, "control-flow step quota exceeded")

    def retain(self):
        self.members += 1
        require(self.members <= self.limits.memberships, "loop membership quota exceeded")


@dataclass(frozen=True, slots=True)
class Edge:
    kind: str
    pc: int | None
    block: int | None

    @property
    def through(self):
        return self.block is not None


@dataclass(frozen=True, slots=True)
class Block:
    index: int
    pc: int
    words: tuple[int, ...]
    exits: tuple[Edge, ...]

    @property
    def end(self):
        return self.pc+4*len(self.words)

    @property
    def successors(self):
        return tuple(dict.fromkeys(edge.block for edge in self.exits if edge.through))

    @property
    def mix(self):
        return Counter(category(word) for word in self.words)

    def describe(self):
        return {
            "index": self.index, "pc": self.pc, "end": self.end,
            "instructions": len(self.words), "mix": dict(sorted(self.mix.items())),
            "edges": [asdict(edge) for edge in self.exits],
        }


@dataclass(frozen=True, slots=True)
class Loop:
    header: int
    latches: tuple[int, ...]
    members: tuple[int, ...]
    exits: tuple[int, ...]
    instructions: int
    barriers: int
    matrix_sites: int
    dxa_sites: int

    def describe(self):
        return asdict(self)


def _control(pc, word):
    kind = category(word)
    rd = word >> 7 & 31
    if kind == "branch":
        return (("taken", pc+relative_jump(word)), ("not_taken", pc+4))
    if kind == "direct":
        target = pc+relative_jump(word)
        if rd in (1, 5):
            return (("call", target), ("resume", pc+4))
        return (("jump", target),)
    if kind == "indirect":
        if rd in (1, 5):
            return (("indirect_call", None), ("resume", pc+4))
        if rd == 0 and word >> 15 & 31 in (1, 5) and word >> 20 == 0:
            return (("return", None),)
        return (("indirect_jump", None),)
    return ()


def _blocks(start, data, limits):
    """Split at local branch targets and after any control transfer, including returns."""
    require(type(data) is bytes and 0 < len(data) <= limits.words*4 and len(data) % 4 == 0,
            "expected nonempty aligned instruction words within quota")
    integer(start, "entry PC", 0, (1 << 64)-len(data))
    require(start % 4 == 0, "unaligned entry PC")
    end = start+len(data)
    targets = {start}
    transfers = {}
    words = []
    for pos, (word,) in enumerate(iter_unpack("<I", data)):
        pc = start+4*pos
        words.append(word)
        edges = _control(pc, word)
        if edges:
            transfers[pc] = edges
            if pc+4 != end:
                targets.add(pc+4)
            for kind, target in edges:
                require(target is None or target % 4 == 0, f"unaligned control target at {pc:#x}")
                if kind != "call" and target is not None and start <= target < end:
                    targets.add(target)
            require(len(targets) <= limits.blocks, "basic block quota exceeded")
    ordered = sorted(targets)
    mapping = {pc: i for i, pc in enumerate(ordered)}
    result = []
    for i, pc in enumerate(ordered):
        stop = ordered[i+1] if i+1 < len(ordered) else end
        body = tuple(words[(pc-start)//4:(stop-start)//4])
        raw = transfers.get(stop-4, (("next", stop),))
        exits = tuple(Edge(kind, addr, None if kind == "call" else mapping.get(addr))
                      for kind, addr in raw)
        result.append(Block(i, pc, body, exits))
    return tuple(result)


def _predecessors(blocks):
    result = [[] for _ in blocks]
    for src in blocks:
        for dst in src.successors:
            result[dst].append(src.index)
    return tuple(tuple(links) for links in result)


def _rpo(blocks):
    """Nonrecursive reverse postorder of the direct entry graph."""
    seen = {0}
    stack = [(0, iter(blocks[0].successors))]
    result = []
    while stack:
        here, edges = stack[-1]
        child = next(edges, None)
        if child is None:
            stack.pop()
            result.append(here)
        elif child not in seen:
            stack.append((child, iter(blocks[child].successors)))
            seen.add(child)
    return tuple(reversed(result))


def _immediate(order, incoming, work):
    """Iterate dominator intersections over reachable predecessors only."""
    parents = [None]*len(incoming)
    parents[0] = 0
    rank = {block: i for i, block in enumerate(order)}

    def intersect(a, b):
        while a != b:
            work.charge()
            if rank[a] < rank[b]:
                b = parents[b]
            else:
                a = parents[a]
        return a

    changed = True
    while changed:
        changed = False
        for i in order[1:]:
            current = None
            for prev in incoming[i]:
                work.charge()
                if parents[prev] is not None:
                    current = prev if current is None else intersect(current, prev)
            require(current is not None, "reachable block has no predecessor")
            if parents[i] != current:
                parents[i] = current
                changed = True
    parents[0] = None
    return tuple(parents)


def _intervals(parents):
    """Euler timestamps for constant-time dominance queries."""
    children = [[] for _ in parents]
    for child, parent in enumerate(parents):
        if parent is not None:
            children[parent].append(child)
    start = [-1]*len(parents)
    end = [-1]*len(parents)
    stack = [(0, False)]
    time = 0
    while stack:
        node, closing = stack.pop()
        if closing:
            end[node] = time
        else:
            start[node] = time
            stack.append((node, True))
            stack.extend((child, False) for child in reversed(children[node]))
        time += 1
    return tuple(zip(start, end, strict=True))


def _dominates(spans, ancestor, node):
    left, right = spans[ancestor]
    begin, finish = spans[node]
    return 0 <= left <= begin <= finish <= right


def _loops(blocks, incoming, spans, order, work):
    # Backedges sharing a header are one natural loop. Reverse
    # reachability from all tails closes its body at that header.
    latches = {}
    for idx in order:
        for dst in blocks[idx].successors:
            if _dominates(spans, dst, idx):
                latches.setdefault(dst, set()).add(idx)
    for header in sorted(latches):
        tails = latches[header]
        members = {header}
        work.retain()
        queue = list(tails)
        while queue:
            idx = queue.pop()
            work.charge()
            if idx in members or spans[idx][0] < 0:
                continue
            require(_dominates(spans, header, idx), "incomplete dominator tree")
            members.add(idx)
            work.retain()
            work.charge(len(incoming[idx]))
            queue.extend(incoming[idx])
        exits = []
        mix = Counter()
        for idx in sorted(members):
            block = blocks[idx]
            if any(e.kind not in ("call", "indirect_call") and e.block not in members for e in block.exits):
                exits.append(idx)
            work.charge(len(block.words))
            mix.update(block.mix)
        yield Loop(header, tuple(sorted(tails)), tuple(sorted(members)), tuple(exits),
                   sum(mix.values()), mix["barrier"], mix["wmma"]+mix["wgmma"], mix["dxa"])


def _reducible(blocks, order, spans):
    """A reachable cycle surviving removal of all natural backedges is irreducible."""
    predecessors = [0]*len(blocks)
    for src in order:
        for dst in blocks[src].successors:
            if not _dominates(spans, dst, src):
                predecessors[dst] += 1
    ready = deque(i for i in order if predecessors[i] == 0)
    count = 0
    while ready:
        src = ready.popleft()
        count += 1
        for dst in blocks[src].successors:
            if not _dominates(spans, dst, src):
                predecessors[dst] -= 1
                if predecessors[dst] == 0:
                    ready.append(dst)
    return count == len(order)


@dataclass(frozen=True, slots=True, init=False)
class Flow:
    """A bounded direct-control graph. Block zero is the entry, ordered by increasing PC."""

    blocks: tuple[Block, ...]
    order: tuple[int, ...]
    incoming: tuple[tuple[int, ...], ...]
    parents: tuple[int | None, ...]
    intervals: tuple[tuple[int, int], ...]
    loops: tuple[Loop, ...]
    reducible: bool
    steps: int

    def __init__(self, start, data, *, limits=AnalysisLimits()):
        require(type(limits) is AnalysisLimits, "expected analysis budgets")
        work = _Counter(limits)
        blocks = _blocks(start, data, limits)
        incoming = _predecessors(blocks)
        order = _rpo(blocks)
        parents = _immediate(order, incoming, work)
        spans = _intervals(parents)
        loops = tuple(_loops(blocks, incoming, spans, order, work))
        object.__setattr__(self, "blocks", blocks)
        object.__setattr__(self, "order", order)
        object.__setattr__(self, "incoming", incoming)
        object.__setattr__(self, "parents", parents)
        object.__setattr__(self, "intervals", spans)
        object.__setattr__(self, "loops", loops)
        object.__setattr__(self, "reducible", _reducible(blocks, order, spans))
        object.__setattr__(self, "steps", work.visits)

    @classmethod
    def stage(cls, program: Program, ordinal, *, limits=AnalysisLimits()):
        require(type(program) is Program and type(limits) is AnalysisLimits,
                "expected a deployment executable and analysis limits")
        module = program.module
        index = integer(ordinal, "stage ordinal", 1, len(module.image.entries))-1
        entry = module.image.entries[index]
        require(entry.size <= limits.words*4, "entry exceeds instruction quota")
        pos = 16 + entry.pc-module.image.entry_pc
        result = cls(entry.pc, module.vxbin[pos:pos+entry.size], limits=limits)
        require(result.instructions == module.inventories[index].instructions,
                "instruction inventory differs from stage extent")
        return result

    @property
    def instructions(self):
        return sum(len(block.words) for block in self.blocks)

    @property
    def opaque_exits(self):
        """Exits whose successors are outside the modeled scalar graph."""
        return tuple((src.index, edge.kind, edge.pc) for src in self.blocks for edge in src.exits
                     if not edge.through and edge.kind not in ("call", "indirect_call", "return"))

    @property
    def unseen(self):
        return tuple(i for i, item in enumerate(self.intervals) if item[0] < 0)

    def dominates(self, ancestor, node):
        for i in (ancestor, node):
            integer(i, "control block", 0, len(self.blocks)-1)
        return _dominates(self.intervals, ancestor, node)

    def describe(self, *, blocks=True):
        result = {
            "instructions": self.instructions,
            "block_count": len(self.blocks),
            "reverse_postorder": self.order,
            "unseen_blocks": self.unseen,
            "immediate_dominators": self.parents,
            "opaque_exits": self.opaque_exits,
            "reducible": self.reducible,
            "loops": [loop.describe() for loop in self.loops],
            "analysis_steps": self.steps,
        }
        if blocks:
            result["blocks"] = [block.describe() for block in self.blocks]
        return result
