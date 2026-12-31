# SPDX-License-Identifier: Apache-2.0
"""Follow one convolution multiply through the forward graph and both adjoints."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from ..ir import InvalidIR
from ..rv64x.matrix import Role
from ..simt.grid import Destination, Task
from ..simt.routes import Source, Term as Broadcast, explain as explain_virtual
from .mapping import Mapping, Term
from .schedule import Program
from .signature import Direction


@dataclass(frozen=True, slots=True)
class Edge:
    """A triple x[n,c,y,x], w[o,c',r,s], y[n,o,p,q] with no padding."""

    image: tuple[int, ...]
    kernel: tuple[int, ...]
    output: tuple[int, ...]

    @classmethod
    def recover(cls, direction: Direction, term: Term):
        if type(term) is not Term or type(direction) is not Direction:
            raise InvalidIR("expected a directed spatial term")
        if term.padding:
            return None
        if direction is Direction.DATA:
            return cls(term.result, term.left, term.right)
        if direction is Direction.FILTER:
            return cls(term.right, term.result, term.left)
        return cls(term.right, term.left, term.result)

    def locate(self, mapping: Mapping):
        """Map a real edge to one output and one reduction position in any direction."""
        if type(mapping) is not Mapping:
            raise InvalidIR("expected a convolution mapping")
        p = mapping.problem
        p.x.byte_offset(self.image)
        p.w.byte_offset(self.kernel)
        p.y.byte_offset(self.output)
        if p.direction is Direction.FORWARD:
            point = self.output
            terms = self.kernel[1:]
        elif p.direction is Direction.DATA:
            point = self.image
            terms = self.kernel[0] % p.filters, *self.kernel[2:]
        else:
            point = self.kernel
            terms = self.output[0], *self.output[2:]
        term = mapping.term(point, mapping.combine(*terms))
        if Edge.recover(p.direction, term) != self:
            raise InvalidIR(f"spatial edge disagrees with {p.direction.value} geometry")
        return term


@dataclass(frozen=True, slots=True)
class Contribution:
    source: Term
    edge: Edge | None
    broadcast: Broadcast

    def describe(self):
        return {
            "source": self.source.describe(),
            "edge": None if self.edge is None else asdict(self.edge),
            "broadcast": self.broadcast.describe(),
        }


@dataclass(frozen=True, slots=True)
class Route:
    task: Task
    destination: Destination
    contributions: tuple[Contribution, ...]

    def describe(self):
        return {
            "task": self.task.describe(), "destination": asdict(self.destination),
            "contributions": [entry.describe() for entry in self.contributions],
            "real_terms": sum(item.edge is not None for item in self.contributions),
        }


def _remap(program: Program, source: Source, tile, step, expected):
    transfer = program.read(source.role, tile, step, source.transfer.position)
    if transfer.k != source.transfer.k or transfer.line != source.transfer.line:
        raise InvalidIR("implicit fetch differs from warp register coordinates")
    actual = replace(source, transfer=transfer)
    if actual.global_byte != expected:
        raise InvalidIR("physical gather differs from the spatial projection")
    return actual


def explain(program: Program, point, *, start=0, count=None, limit=512):
    """Recover physical lanes, word slots and image offsets at every selected depth."""
    if type(program) is not Program:
        raise InvalidIR("expected an implicit convolution program")
    task, dest = program.owner(point)
    group, row, column = program.mapping.cell(point)
    route = explain_virtual(program.warp, {"b0": group, "m": row, "n": column},
                            start=start, count=count, limit=limit)
    terms = []
    for op in route.terms:
        term = program.mapping.term(point, op.k)
        left = _remap(program, op.left, task.tile, op.step, term.left_byte)
        right = _remap(program, op.right, task.tile, op.step, term.right_byte)
        broadcast = replace(op, left=left, right=right)
        edge = Edge.recover(program.problem.direction, term)
        if edge is not None and edge.locate(program.mapping) != term:
            raise InvalidIR("failed reverse mapping for a convolution term")
        terms.append(Contribution(term, edge, broadcast))
    return Route(task, dest, tuple(terms))


def cross_reference(programs: tuple[Program, ...], edge: Edge):
    """Map one contribution to the linked stages that can consume it."""
    if (type(programs) is not tuple or not programs or type(edge) is not Edge
            or any(type(program) is not Program for program in programs)):
        raise InvalidIR("expected convolution programs and a real contribution")
    result = {}
    for program in programs:
        p = program.problem
        if p.operation.name in result:
            raise InvalidIR("duplicate spatial program name")
        term = edge.locate(program.mapping)
        point = explain(program, term.result, start=term.step, count=1)
        result[p.operation.name] = {
            "op": p.direction.value, "owner": point.task.item, "destination": asdict(point.destination),
            "contribution": point.contributions[0].describe(),
        }
    return result


def output_terms(program: Program, point):
    """Count valid terms without generating the complete data path."""
    if type(program) is not Program:
        raise InvalidIR("expected an implicit convolution program")
    program.mapping.cell(point)
    p = program.problem
    h, w = p.height, p.width
    i, j = point[-2:]
    if p.direction is Direction.FORWARD:
        return p.channels*len(h.window(i))*len(w.window(j))
    if p.direction is Direction.DATA:
        return p.filters*h.count(pixels=(i, i+1))*w.count(pixels=(j, j+1))
    return p.batch*len(h.positions(i))*len(w.positions(j))


def packed_input(program: Program, tile, step, warp, lane, fpr, slot, role: Role):
    """Decode an arbitrary input register, including wholly or partially masked words."""
    port = program.mapping.port(role)
    binding = program.allocation.operand(role).binding
    logical = role.logical(fpr)
    piece = binding.fragment.piece(lane, logical, slot)
    position = binding.position(warp, lane, logical)
    transfer = program.read(role, tile, step, position)
    byte = transfer.offsets[piece.slot]
    if byte is None:
        source = None
    else:
        group = program.grid.window(tile).batch
        source = program.mapping.source(role, group, transfer.line, transfer.k+slot)
        if program.problem.inputs[port].byte_offset(source) != byte:
            raise InvalidIR("register address differs from original tensor indexing")
    return {
        "operand": program.problem.operation.inputs[port], "port": port, "point": source,
        "byte": byte, "packed": asdict(transfer), "register": asdict(piece),
    }
