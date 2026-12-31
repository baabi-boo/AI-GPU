# SPDX-License-Identifier: Apache-2.0
"""Structured SIMT matrix regions with convergent collectives and explicit SSA fragments."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.fragments import Fragment
from ..rv64x.matrix import MatrixInstruction, MatrixType, Role
from ..tile.contraction import Contraction
from ..tile.pipeline import Action, Command, Pipeline, make_pipeline
from .grid import Grid
from .placement import Allocation
from .planner import Search, WarpPolicy, search


class Opcode(str, Enum):
    CLEAR = "clear"
    PACK = "pack_local"
    BARRIER = "barrier"
    GLOBAL = "load_global"
    LOCAL = "load_local"
    MMA = "wmma_sync"
    BIAS = "add_bias"
    RELU = "relu"
    SILU = "silu"
    GELU = "gelu"
    STORE = "store"


class Scope(str, Enum):
    CTA = "cta"
    WARP = "warp"
    LANE = "lane"


class Region(str, Enum):
    BEGIN = "begin"
    LOOP = "reduce"
    END = "end"


@dataclass(frozen=True, slots=True)
class Value:
    id: int
    fragment: Fragment

    def __post_init__(self):
        integer(self.id, "fragment value", 0, 63)
        if type(self.fragment) is not Fragment:
            raise InvalidIR("expected a checked WMMA fragment")

    @property
    def role(self) -> Role:
        return self.fragment.role

    def describe(self) -> dict:
        return {"id": self.id, "type": self.fragment.kind.value, "role": self.role.value}


@dataclass(frozen=True, slots=True)
class Operation:
    code: Opcode
    operands: tuple[int, ...] = ()
    result: Value | None = None
    panel: Role | None = None
    ahead: int = 0

    def __post_init__(self):
        if type(self.code) is not Opcode:
            raise InvalidIR("invalid SIMT opcode")
        if type(self.operands) is not tuple or len(self.operands) > 3:
            raise InvalidIR("invalid SIMT operand list")
        for ident in self.operands:
            integer(ident, "fragment use", 0, 63)
        if self.result is not None and type(self.result) is not Value:
            raise InvalidIR("invalid SIMT result")
        integer(self.ahead, "prefetch distance", 0, 1)
        if self.code is Opcode.PACK:
            if type(self.panel) is not Role or self.panel is Role.C:
                raise InvalidIR("packing must specify a matrix input")
        elif self.panel is not None or self.ahead:
            raise InvalidIR("only a cooperative pack can designate a panel or prefetch")

    @property
    def scope(self) -> Scope:
        if self.code in (Opcode.PACK, Opcode.BARRIER):
            return Scope.CTA
        if self.code in (Opcode.MMA, Opcode.GLOBAL, Opcode.LOCAL, Opcode.CLEAR):
            return Scope.WARP
        return Scope.LANE

    def describe(self) -> dict:
        item = {"op": self.code.value, "scope": self.scope.value, "inputs": self.operands}
        if self.result is not None:
            item["result"] = self.result.describe()
        if self.panel is not None:
            item["panel"] = self.panel.value
            item["ahead"] = self.ahead
        return item


@dataclass(frozen=True, slots=True)
class Block:
    region: Region
    argument: Value | None
    instructions: tuple[Operation, ...]
    output: int | None

    def __post_init__(self):
        if type(self.region) is not Region:
            raise InvalidIR("invalid SIMT region")
        if type(self.instructions) is not tuple or not 0 < len(self.instructions) <= 24:
            raise InvalidIR("empty or oversized SIMT region")
        if self.argument is not None and type(self.argument) is not Value:
            raise InvalidIR("expected an optional fragment parameter")
        if self.output is not None:
            integer(self.output, "SIMT block return", 0, 63)

    def verify(self, kind: MatrixType):
        """Type check SSA locally. Every computed fragment has exactly one successor."""
        declared = {}
        uses = {}

        def define(value):
            if value.id in declared:
                raise InvalidIR("duplicate SIMT SSA definition")
            if value.fragment.kind is not kind:
                raise InvalidIR("mixed-format SIMT fragment")
            declared[value.id] = value.role
            uses[value.id] = 0

        def require(ident, role):
            if declared.get(ident) is not role:
                raise InvalidIR(f"missing or mistyped {role.value} fragment %{ident}")
            uses[ident] += 1

        if self.region is Region.BEGIN:
            if self.argument is not None:
                raise InvalidIR("a SIMT begin block has no parameter")
        else:
            if self.argument is None or self.argument.role is not Role.C:
                raise InvalidIR("a reduction or epilogue needs one accumulator")
            define(self.argument)
        for op in self.instructions:
            if type(op) is not Operation:
                raise InvalidIR("unknown SIMT operation")
            if (op.scope is Scope.LANE) != (self.region is Region.END):
                raise InvalidIR("collective instructions must execute outside the output mask")
            expected = ()
            target = None
            if op.code is Opcode.CLEAR:
                target = Role.C
            elif op.code in (Opcode.GLOBAL, Opcode.LOCAL):
                if op.result is None or op.result.role not in (Role.A, Role.B):
                    raise InvalidIR("a panel read must yield an operand fragment")
                target = op.result.role
            elif op.code is Opcode.MMA:
                target = Role.C
                expected = (Role.A, Role.B, Role.C)
            elif op.code is Opcode.STORE:
                expected = (Role.C,)
            elif op.code in (Opcode.BIAS, Opcode.RELU, Opcode.SILU, Opcode.GELU):
                target = Role.C
                expected = (Role.C,)
            elif op.code not in (Opcode.PACK, Opcode.BARRIER):
                raise InvalidIR("unhandled SIMT instruction")
            if len(expected) != len(op.operands):
                raise InvalidIR(f"incorrect arity for {op.code.value}")
            for ident, role in zip(op.operands, expected):
                require(ident, role)
            if (op.result.role if op.result else None) is not target:
                raise InvalidIR(f"incorrect result type for {op.code.value}")
            if op.result is not None:
                define(op.result)
        if self.region is Region.END:
            if self.output is not None:
                raise InvalidIR("an epilogue cannot return a fragment")
        else:
            require(self.output, Role.C)
        if not all(count == 1 for count in uses.values()):
            raise InvalidIR("fragment is dead or consumed more than once")

    def describe(self) -> dict:
        return {
            "region": self.region.value,
            "parameter": None if self.argument is None else self.argument.describe(),
            "instructions": [op.describe() for op in self.instructions],
            "output": self.output,
        }


def _commands(block: Block, allocation: Allocation) -> tuple[Command, ...]:
    """Recover the shared pipeline from a verified global/local fragment schedule."""
    staged = {operand.role for operand in allocation.staged}
    result = []
    pending = set()
    fetches = set()
    ahead = None
    for op in block.instructions:
        if op.code is Opcode.PACK:
            if op.panel not in staged or op.panel in pending:
                raise InvalidIR("unallocated or repeated local pack")
            if ahead is not None and ahead != op.ahead:
                raise InvalidIR("cooperative operand prefetch distances differ")
            ahead = op.ahead
            pending.add(op.panel)
            if pending == staged:
                result.append(Command(Action.COPY, ahead))
                pending.clear()
                ahead = None
        elif pending:
            raise InvalidIR("incomplete packed operand pair")
        elif op.code is Opcode.BARRIER:
            if fetches:
                raise InvalidIR("synchronization splits two fragment reads")
            result.append(Command(Action.FENCE))
        elif op.code in (Opcode.GLOBAL, Opcode.LOCAL):
            role = op.result.role
            if role in fetches or (role in staged) != (op.code is Opcode.LOCAL):
                raise InvalidIR("fragment read conflicts with the panel allocation")
            fetches.add(role)
        elif op.code is Opcode.MMA:
            if fetches != {Role.A, Role.B}:
                raise InvalidIR("WMMA requires both input fragments for the current step")
            result.append(Command(Action.COMPUTE))
            fetches.clear()
        else:
            raise InvalidIR("invalid reduction instruction in a collective schedule")
    if pending or fetches:
        raise InvalidIR("unfinished cooperative pack or fragment read")
    return tuple(result)


def _epilogue(product: Contraction) -> tuple[Opcode, ...]:
    result = []
    if product.bias is not None:
        result.append(Opcode.BIAS)
    activation = product.operation.options["activation"]
    if activation != "none":
        result.append(Opcode(activation))
    result.append(Opcode.STORE)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class Program:
    selection: Search
    begin: Block
    loop: Block
    end: Block

    def __post_init__(self):
        if type(self.selection) is not Search:
            raise InvalidIR("expected a WMMA candidate selection")
        self.verify()

    @property
    def grid(self) -> Grid:
        return self.selection.best.grid

    @property
    def allocation(self) -> Allocation:
        return self.selection.best.allocation

    @property
    def product(self) -> Contraction:
        return self.grid.product

    @property
    def instruction(self) -> MatrixInstruction:
        return MatrixInstruction(self.grid.kind)

    @property
    def warp_schedule(self):
        from .convergence import converge
        return converge(self)

    @property
    def pipeline(self) -> Pipeline | None:
        # CLEAR is not a shared-memory action.
        initial = tuple(op for op in self.begin.instructions if op.code is not Opcode.CLEAR)
        initial_commands = ()
        if initial:
            block = Block(Region.BEGIN, None, initial, None)
            initial_commands = _commands(block, self.allocation)
        body = _commands(self.loop, self.allocation)
        if not self.allocation.slots:
            if initial_commands or body != (Command(Action.COMPUTE),):
                raise InvalidIR("direct WMMA contains cooperative steps")
            return None
        return Pipeline(self.grid.depth.count, self.allocation.slots, initial_commands, body)

    def verify(self):
        self.selection.best.verify()
        for block, region in zip((self.begin, self.loop, self.end), Region):
            if type(block) is not Block or block.region is not region:
                raise InvalidIR("incorrect SIMT block order")
            block.verify(self.grid.kind)
        if sum(op.code is Opcode.CLEAR for op in self.begin.instructions) != 1:
            raise InvalidIR("each tile must initialize its accumulator once")
        if sum(op.code is Opcode.MMA for op in self.loop.instructions) != 1:
            raise InvalidIR("each reduction step must contain one matrix instruction")
        if tuple(op.code for op in self.end.instructions) != _epilogue(self.product):
            raise InvalidIR("SIMT epilogue differs from TensorIR")
        pipeline = self.pipeline
        fences = pipeline.fences * self.grid.tiles if pipeline else 0
        if fences != self.selection.best.geometry.fences:
            raise InvalidIR("SIMT fence count differs from selected schedule")
        # This also checks that masked copies cannot interrupt the reads
        # feeding a convergent WMMA and that all producers see every fence.
        _ = self.warp_schedule

    def describe(self) -> dict:
        pipeline = self.pipeline
        return {
            "selection": self.selection.describe(),
            "instruction": self.instruction.describe(),
            "fragments": [Fragment(self.grid.kind, role).describe() for role in Role],
            "begin": self.begin.describe(),
            "loop": self.loop.describe(),
            "end": self.end.describe(),
            "pipeline": None if pipeline is None else pipeline.describe(),
            "warp_schedule": self.warp_schedule.describe(),
        }


def schedule(selection: Search) -> Program:
    candidate = selection.best
    grid = candidate.grid
    allocation = candidate.allocation

    def value(ident, role=Role.C):
        return Value(ident, Fragment(grid.kind, role))

    def expand(commands):
        operations = []
        for command in commands:
            if command.action is Action.COPY:
                for operand in allocation.staged:
                    operations.append(Operation(Opcode.PACK, panel=operand.role, ahead=command.ahead))
            elif command.action is Action.FENCE:
                operations.append(Operation(Opcode.BARRIER))
            elif command.action is Action.COMPUTE:
                for operand in allocation.operands:
                    code = Opcode.LOCAL if operand.staged else Opcode.GLOBAL
                    operations.append(Operation(code, result=value(operand.binding.source + 1, operand.role)))
                operations.append(Operation(Opcode.MMA, (1, 2, 0), value(3)))
        return tuple(operations)

    if allocation.slots:
        pipeline = make_pipeline(grid.depth.count, allocation.slots)
        initial = expand(pipeline.prologue)
        repeat = expand(pipeline.body)
    else:
        initial = ()
        repeat = expand((Command(Action.COMPUTE),))
    begin = Block(Region.BEGIN, None, (Operation(Opcode.CLEAR, result=value(0)), *initial), 0)
    loop = Block(Region.LOOP, value(0), repeat, 3)
    end = []
    for i, code in enumerate(_epilogue(grid.product)):
        target = value(i + 1) if code is not Opcode.STORE else None
        end.append(Operation(code, (i,), target))
    return Program(selection, begin, loop, Block(Region.END, value(0), tuple(end), None))


def lower(product: Contraction, block: int, policy: WarpPolicy = WarpPolicy(), *,
          max_blocks: int = 32, max_work: int = (1 << 63) - 1) -> Program:
    return schedule(search(product, block, policy, max_blocks=max_blocks, max_work=max_work))
