# SPDX-License-Identifier: Apache-2.0
"""Select a whole-warp pipeline while accounting for real spatial reads and masks."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace

from .. import simt
from ..ir import InvalidIR, Layout
from ..ir.types import integer
from ..passes import CapacityError
from ..rv64x.matrix import Role
from ..simt.assembly import listing
from ..simt.grid import Destination
from ..simt.packing import Fetch, Position, Read
from ..simt.planner import Estimate
from ..tile.block import ceil_div
from .mapping import Mapping, Order
from .signature import Direction, Problem


@dataclass(frozen=True, slots=True)
class Policy:
    warp: simt.WarpPolicy = simt.WarpPolicy()
    order: Order = Order.SPATIAL

    def __post_init__(self):
        if type(self.warp) is not simt.WarpPolicy:
            raise InvalidIR("expected a warp policy for implicit convolution")
        try:
            object.__setattr__(self, "order", Order(self.order))
        except (TypeError, ValueError) as exc:
            raise InvalidIR("unknown convolution reduction order") from exc

    @classmethod
    def parse(cls, record):
        if type(record) is not dict or set(record) != {"order", "warp"}:
            raise InvalidIR("expected a convolution policy")
        return cls(simt.WarpPolicy.parse(record["warp"]), record["order"])


def _vectorized(mapping, packing):
    """Whether every complete A word is aligned, contiguous and on the same spatial plane."""
    p = mapping.problem
    if p.inputs[mapping.left_port].layout is not Layout.ROW:
        return False
    outer, height, width = mapping.reduction
    if mapping.order is Order.OUTER and outer != 1:
        return False
    span = height*width
    if p.direction is Direction.FORWARD:
        span *= outer
    return span % packing == 0


@dataclass(frozen=True, slots=True)
class Cost:
    vector_a: bool
    reads_a: int
    reads_b: int
    bias_reads: int
    global_bytes: int
    output_bytes: int
    masked: int
    padded_spatial: int
    packed: int
    barriers: int
    local_bytes: int
    local_reads: int
    local_writes: int
    matrices: int
    work: int
    score: int

    @property
    def global_reads(self):
        return self.reads_a+self.reads_b+self.bias_reads

    @classmethod
    def project(cls, mapping: Mapping, choice: simt.Candidate):
        p = mapping.problem
        grid = choice.grid
        pack = grid.kind.packing
        left, right = choice.allocation.operands
        vector_a = _vectorized(mapping, pack)
        geometry = choice.geometry
        real_a = left.binding.elements * left.repeats
        real_b = (p.valid_products//p.m)*right.binding.blocks_reading*right.repeats
        omitted = right.binding.elements*right.repeats-real_b
        masked = geometry.packed_words*pack-real_a-real_b
        if omitted < 0 or masked != geometry.masked_scalars+omitted:
            raise InvalidIR("spatial packing counts disagree with the warp domain")
        if vector_a and real_a % pack:
            raise InvalidIR("vectorized filter panel has a ragged final word")
        a = real_a//pack if vector_a else real_a
        b = real_b
        bias = geometry.bias_bytes//4
        size = (real_a+real_b)*grid.kind.input.bytes
        # Use the existing occupancy and conflict model with the actual
        # spatial gathers. Account separately for indexing and predicates.
        adjusted = replace(geometry, input_bytes=size, global_reads=a+b+bias, masked_scalars=masked)
        estimate = Estimate.compute_for(grid, adjusted)
        test_cost = 5 if p.direction is Direction.DATA else 3
        indices = (a+right.packed_words*pack*test_cost)
        work = geometry.estimated_work+indices
        return cls(vector_a, a, b, bias, size+geometry.bias_bytes, geometry.output_bytes, masked,
                   omitted, geometry.packed_words, geometry.fences, geometry.local_bytes,
                   geometry.reductions*64*len(choice.allocation.staged),
                   sum(op.binding.copies for op in choice.allocation.staged),
                   geometry.reductions, work, estimate.score+ceil_div(indices, 8))

    def describe(self):
        return {**asdict(self), "global_reads": self.global_reads}


@dataclass(frozen=True, slots=True)
class Candidate:
    mapping: Mapping
    choice: simt.Candidate
    cost: Cost = field(init=False)

    def __post_init__(self):
        if type(self.mapping) is not Mapping or type(self.choice) is not simt.Candidate:
            raise InvalidIR("expected a convolution mapping and warp selection")
        if self.choice.grid.product != self.mapping.virtual():
            raise InvalidIR("warp domain does not match the convolution")
        object.__setattr__(self, "cost", Cost.project(self.mapping, self.choice))

    @property
    def rank(self):
        return (self.cost.score, self.cost.global_bytes, *self.choice.rank[1:])

    def describe(self):
        grid = self.choice.grid
        return {
            "rectangle": asdict(grid.rectangle), "mode": self.choice.allocation.mode.value,
            "slots": self.choice.allocation.slots, "producers": grid.producers,
            "resident": self.choice.geometry.resident, "cost": self.cost.describe(),
        }

    def schedule(self):
        return Program(self.mapping, simt.schedule(simt.Search(self.choice, ())))


@dataclass(frozen=True, slots=True)
class Program:
    mapping: Mapping
    warp: simt.Program
    cost: Cost = field(init=False)

    def __post_init__(self):
        if type(self.mapping) is not Mapping or type(self.warp) is not simt.Program:
            raise InvalidIR("expected an implicit access map and SIMT schedule")
        candidate = Candidate(self.mapping, self.warp.selection.best)
        object.__setattr__(self, "cost", candidate.cost)

    @property
    def problem(self):
        return self.mapping.problem

    @property
    def grid(self):
        return self.warp.grid

    @property
    def instruction(self):
        return self.warp.instruction

    @property
    def allocation(self):
        return self.warp.allocation

    def destination(self, dest: Destination):
        point = self.mapping.destination(*dest.coordinates)
        address = self.problem.operation.type.byte_offset(point)
        if dest.bias_byte is not None and dest.bias_byte != self.problem.bias.byte_offset((point[1],)):
            raise InvalidIR("per-channel bias address differs from implicit map")
        return replace(dest, coordinates=point, output_byte=address)

    def task(self, item):
        """Map all active writes in this lane back to the caller's layout."""
        task = self.grid.task(item)
        return replace(task, destinations=tuple(map(self.destination, task.destinations)))

    def owner(self, point):
        group, row, column = self.mapping.cell(point)
        logical, value = self.grid.owner(dict(b0=group, m=row, n=column))
        physical = self.destination(value)
        task = self.task(logical.item)
        if physical.coordinates != point or physical not in task.destinations:
            raise InvalidIR("implicit owner does not write the requested point")
        return task, physical

    def may_read(self, task):
        """Conservative input-fault attribution before spatial masking."""
        area = self.grid.window(task.tile)
        for op in self.allocation.operands:
            if op.staged:
                if task.thread not in self.allocation.writers(op.role).threads:
                    continue
                positions = self.allocation.copies_by(op.role, task.thread)
            elif task.consumer:
                positions = (op.binding.position(task.warp, task.lane, i) for i in range(8))
            else:
                continue
            bound = area.height if op.role is Role.A else area.width
            for pos in positions:
                if pos.line < bound and pos.group*self.grid.kind.packing < self.problem.k:
                    return True
        return False

    def read(self, role: Role, tile: int, step: int, position: Position):
        """Resolve each slot in a packed word without building the dense panel."""
        port = self.mapping.port(role)
        binding = self.allocation.operand(role).binding
        if type(position) is not Position:
            raise InvalidIR("expected a packed operand position")
        integer(position.group, "packed word", 0, 7)
        integer(position.line, "operand line", 0, binding.lines-1)
        area = self.grid.window(tile)
        line = (area.row if role is Role.A else area.column)+position.line
        pack = self.grid.kind.packing
        first = self.grid.depth.start(step)+position.group*pack
        limit = min(pack, self.problem.k-first) if line < binding.extent else 0
        source = self.mapping.left if role is Role.A else self.mapping.right
        spec = self.problem.inputs[port]
        offsets = []
        for slot in range(pack):
            point = source(area.batch, line, first+slot) if slot < limit else None
            offsets.append(spec.byte_offset(point) if point is not None else None)
        vector = role is Role.A and self.cost.vector_a
        if vector and any(x is not None for x in offsets):
            start = offsets[0]
            if (start is None or start % 4
                    or any(address != start+i*spec.dtype.bytes for i, address in enumerate(offsets))):
                raise InvalidIR("implicit vector load crosses a spatial plane")
        return Read(position, line, first, tuple(offsets), Fetch.WORD if vector else Fetch.GATHER)

    def text(self):
        p = self.problem
        fields = self.mapping.describe()
        return "\n".join((
            f"implicit.{p.direction.value} %{p.operation.name} groups={p.groups} m={p.m} n={p.n} k={p.k}",
            f"  %implicit_a = map %{fields['a']} axes={','.join(self.mapping.axes)} "
            f"fetch={'word' if self.cost.vector_a else 'gather'}",
            f"  %implicit_b = gather %{fields['b']} zeros={fields['zero_b_elements']}",
            f"  result = scatter {p.operation.type} real_products={p.valid_products}",
            listing(self.warp).replace("fetch=", "virtual_fetch="),
        ))

    def describe(self):
        virtual = self.warp.describe()
        # The virtual matmul has no arena allocations. Its nominal
        # contiguous reads and byte estimates are not the executed costs.
        del virtual["selection"]
        return {
            "problem": self.problem.describe(), "mapping": self.mapping.describe(),
            "grid": self.grid.describe(), "cost": self.cost.describe(),
            "warp": virtual, "virtual_allocation": self.allocation.describe(),
        }


def search(problem: Problem, block: int, policy: Policy = Policy(), *, max_blocks=32,
           max_work=(1 << 63)-1):
    if type(policy) is not Policy:
        raise InvalidIR("expected a convolution policy")
    integer(max_work, "convolution work limit", 1, (1 << 63)-1)
    mapping = Mapping(problem, policy.order)
    product = mapping.virtual()
    choices = []
    reasons = set()
    for option in simt.candidates(product, block, policy.warp, max_blocks=max_blocks):
        rejection = option.rejected(policy.warp, max_work)
        if rejection:
            reasons.add(rejection)
            continue
        candidate = Candidate(mapping, option)
        if candidate.cost.work > max_work:
            reasons.add("spatial gather work")
        else:
            choices.append(candidate)
    if not choices:
        raise CapacityError("no eligible implicit convolution schedule ("+", ".join(sorted(reasons))+")")
    return tuple(sorted(choices, key=lambda candidate: candidate.rank))


def lower(problem: Problem, block: int, policy: Policy = Policy(), *, max_blocks=32,
          max_work=(1 << 63)-1):
    return search(problem, block, policy, max_blocks=max_blocks, max_work=max_work)[0].schedule()
