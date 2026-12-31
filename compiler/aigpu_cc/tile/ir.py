# SPDX-License-Identifier: Apache-2.0
"""Typed tile regions for global, shared and distributed accumulator storage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import hashlib

from ..ir import DType, InvalidIR, TensorType
from ..ir.codec import encode_json
from ..ir.types import integer, shape_tuple
from .block import Shape
from .contraction import Contraction
from .planner import Candidate, Search, TilePolicy, search
from .shared import Side


class Space(str, Enum):
    GLOBAL = "global"
    LOCAL = "local"
    REGISTERS = "registers"
    FENCE = "fence"


@dataclass(frozen=True, slots=True)
class Type:
    space: Space
    shape: tuple[int, ...]
    dtype: DType | None

    def __post_init__(self):
        if type(self.space) is not Space or type(self.shape) is not tuple:
            raise InvalidIR("malformed tile type")
        if self.space is Space.FENCE:
            if self.shape or self.dtype is not None:
                raise InvalidIR("a fence token has no data type or dimensions")
        else:
            if type(self.dtype) is not DType:
                raise InvalidIR("expected a scalar element type")
            shape_tuple(self.shape)

    @classmethod
    def global_value(cls, spec: TensorType) -> Type:
        return cls(Space.GLOBAL, spec.shape, spec.dtype)

    def __str__(self):
        if self.space is Space.FENCE:
            return "!tile.fence"
        dims = "x".join(map(str, self.shape))
        return f"!tile.{self.space.value}<{dims + 'x' if dims else ''}{self.dtype.value}>"


class Opcode(str, Enum):
    CLEAR = "clear"
    READ_A = "load_a"
    READ_B = "load_b"
    PUBLISH = "publish"
    CONTRACT = "contract"
    RETIRE = "retire"
    READ_BIAS = "read_bias"
    ADD = "add_bias"
    RELU = "relu"
    GELU = "gelu"
    SILU = "silu"
    STORE = "store"


class Phase(str, Enum):
    BEGIN = "begin"
    REDUCE = "reduce"
    END = "end"


@dataclass(frozen=True, slots=True)
class Definition:
    id: int
    type: Type

    def __post_init__(self):
        integer(self.id, "SSA definition", 0, 65535)
        if type(self.type) is not Type:
            raise InvalidIR("expected a checked tile type")


@dataclass(frozen=True, slots=True)
class Instruction:
    code: Opcode
    operands: tuple[int, ...]
    result: Definition

    def __post_init__(self):
        if type(self.code) is not Opcode or type(self.result) is not Definition:
            raise InvalidIR("malformed tile instruction")
        if type(self.operands) is not tuple or len(self.operands) > 8:
            raise InvalidIR("expected a tile operand tuple")
        for value in self.operands:
            integer(value, "SSA use", 0, 65535)

    def describe(self) -> dict:
        return {"op": self.code.value, "inputs": self.operands, "result": asdict(self.result)}


@dataclass(frozen=True, slots=True)
class Region:
    phase: Phase
    arguments: tuple[Definition, ...]
    instructions: tuple[Instruction, ...]
    output: int

    def __post_init__(self):
        if (type(self.phase) is not Phase or type(self.arguments) is not tuple
                or any(type(x) is not Definition for x in self.arguments)
                or type(self.instructions) is not tuple or not self.instructions
                or any(type(x) is not Instruction for x in self.instructions)):
            raise InvalidIR("malformed tile region")
        integer(self.output, "region result", 0, 65535)
        declarations = {}
        used = {self.output}
        for arg in self.arguments:
            if arg.id in declarations:
                raise InvalidIR(f"repeated block argument %{arg.id}")
            declarations[arg.id] = arg.type
        for instruction in self.instructions:
            for operand in instruction.operands:
                if operand not in declarations:
                    raise InvalidIR(f"use of undefined tile %{operand}")
                used.add(operand)
            result = instruction.result
            if result.id in declarations:
                raise InvalidIR(f"redefinition of tile %{result.id}")
            declarations[result.id] = result.type
        if self.output not in declarations:
            raise InvalidIR(f"yield of undefined tile %{self.output}")
        if set(declarations) != used:
            raise InvalidIR("tile region contains unused definitions")

    def describe(self) -> dict:
        return {
            "phase": self.phase.value,
            "arguments": [asdict(a) for a in self.arguments],
            "instructions": [i.describe() for i in self.instructions],
            "yield": self.output,
        }

    def lines(self) -> list[str]:
        args = ", ".join(f"%{a.id}: {a.type}" for a in self.arguments)
        result = [f"  ^{self.phase.value}({args}):"]
        for ins in self.instructions:
            values = ", ".join(f"%{n}" for n in ins.operands)
            result.append(f"    %{ins.result.id} = tile.{ins.code.value}({values}) : {ins.result.type}")
        result.append(f"    tile.yield %{self.output}")
        return result


@dataclass(frozen=True, slots=True)
class Signature:
    product: Contraction
    shape: Shape

    @property
    def accumulator(self) -> Type:
        return Type(Space.REGISTERS, (self.shape.rows, self.shape.columns), self.product.accumulator)

    def panel(self, side: Side) -> Type:
        return Type(Space.LOCAL, side.dimensions(self.shape), self.product.accumulator)

    def arguments(self, phase: Phase) -> tuple[Type, ...]:
        if phase is Phase.BEGIN:
            return ()
        if phase is Phase.REDUCE:
            return (self.accumulator, Type.global_value(self.product.inputs[0]),
                    Type.global_value(self.product.inputs[1]))
        if self.product.bias is not None:
            return self.accumulator, Type.global_value(self.product.bias.spec)
        return (self.accumulator,)

    def infer(self, phase: Phase, code: Opcode, args: tuple[Type, ...]) -> Type:
        fence = Type(Space.FENCE, (), None)
        left = self.panel(Side.LEFT)
        right = self.panel(Side.RIGHT)
        acc = self.accumulator
        if phase is Phase.BEGIN:
            if code == Opcode.CLEAR and not args:
                return acc
        elif phase is Phase.REDUCE:
            if code == Opcode.READ_A and args == (Type.global_value(self.product.inputs[0]),):
                return left
            if code == Opcode.READ_B and args == (Type.global_value(self.product.inputs[1]),):
                return right
            if code == Opcode.PUBLISH and args == (left, right):
                return fence
            if code == Opcode.CONTRACT and args == (acc, left, right, fence):
                return acc
            if code == Opcode.RETIRE and args == (acc, fence):
                return acc
        else:
            if code == Opcode.READ_BIAS and self.product.bias:
                if args == (Type.global_value(self.product.bias.spec),):
                    return acc
            if code == Opcode.ADD and args == (acc, acc):
                return acc
            if code.value == self.product.operation.options["activation"] and args == (acc,):
                return acc
            if code == Opcode.STORE and args == (acc,):
                return Type.global_value(self.product.operation.type)
        raise InvalidIR(f"tile.{code.value}: invalid signature in {phase.value}")

    def verify(self, region: Region):
        if tuple(a.type for a in region.arguments) != self.arguments(region.phase):
            raise InvalidIR(f"invalid {region.phase.value} argument types")
        types = {arg.id: arg.type for arg in region.arguments}
        for instruction in region.instructions:
            args = tuple(types[n] for n in instruction.operands)
            expected = self.infer(region.phase, instruction.code, args)
            if expected != instruction.result.type:
                raise InvalidIR(f"tile.{instruction.code.value}: expected {expected}")
            types[instruction.result.id] = expected
        # A type check cannot distinguish exchanged equal-sized matrices,
        # omitted synchronization or an activation on the wrong side of bias.
        expected = _region(self, region.phase)
        self._check_flow(expected, region)

    @staticmethod
    def _check_flow(expected: Region, actual: Region):
        aliases = {a.id: b.id for a, b in zip(expected.arguments, actual.arguments)}
        remaining = {ins.code: ins for ins in expected.instructions}
        for ins in actual.instructions:
            canonical = remaining.pop(ins.code, None)
            if canonical is None:
                raise InvalidIR(f"unexpected tile.{ins.code.value} in {actual.phase.value}")
            source = tuple(aliases.get(n) for n in canonical.operands)
            if source != ins.operands:
                raise InvalidIR(f"tile.{ins.code.value}: wrong operand provenance")
            aliases[canonical.result.id] = ins.result.id
        if remaining or aliases.get(expected.output) != actual.output:
            raise InvalidIR("tile region does not yield the prescribed result")


class _Builder:
    def __init__(self, signature: Signature, phase: Phase):
        self.signature = signature
        self.phase = phase
        self.arguments = tuple(Definition(i, t) for i, t in enumerate(signature.arguments(phase)))
        self.instructions = []
        self.types = {argument.id: argument.type for argument in self.arguments}

    def emit(self, code: Opcode, *operands: int) -> int:
        inputs = tuple(self.types[n] for n in operands)
        spec = self.signature.infer(self.phase, code, inputs)
        result = Definition(len(self.types), spec)
        self.instructions.append(Instruction(code, operands, result))
        self.types[result.id] = spec
        return result.id

    def yield_value(self, result: int) -> Region:
        return Region(self.phase, self.arguments, tuple(self.instructions), result)


def _region(signature: Signature, phase: Phase) -> Region:
    b = _Builder(signature, phase)
    if phase is Phase.BEGIN:
        return b.yield_value(b.emit(Opcode.CLEAR))
    if phase is Phase.REDUCE:
        left = b.emit(Opcode.READ_A, 1)
        right = b.emit(Opcode.READ_B, 2)
        committed = b.emit(Opcode.PUBLISH, left, right)
        total = b.emit(Opcode.CONTRACT, 0, left, right, committed)
        return b.yield_value(b.emit(Opcode.RETIRE, total, committed))
    value = 0
    if signature.product.bias:
        bias = b.emit(Opcode.READ_BIAS, 1)
        value = b.emit(Opcode.ADD, value, bias)
    activation = signature.product.operation.options["activation"]
    if activation != "none":
        value = b.emit(Opcode(activation), value)
    return b.yield_value(b.emit(Opcode.STORE, value))


@dataclass(frozen=True, slots=True)
class Program:
    selection: Search
    policy: TilePolicy
    max_blocks: int
    begin: Region
    reduce: Region
    end: Region

    def __post_init__(self):
        if (type(self.selection) is not Search or type(self.policy) is not TilePolicy
                or type(self.selection.selected) is not Candidate):
            raise InvalidIR("invalid tile schedule")
        integer(self.max_blocks, "tile grid limit", 1, 1024)
        self.candidate.verify(self.policy, self.max_blocks)
        signature = Signature(self.product, self.shape)
        for phase, region in zip(Phase, (self.begin, self.reduce, self.end)):
            if type(region) is not Region or region.phase != phase:
                raise InvalidIR(f"expected the {phase.value} region")
            signature.verify(region)

    @property
    def candidate(self) -> Candidate:
        return self.selection.selected

    @property
    def product(self) -> Contraction:
        return self.candidate.grid.product

    @property
    def shape(self) -> Shape:
        return self.candidate.grid.shape

    @property
    def copy_order(self) -> tuple[Side, ...]:
        sides = {Opcode.READ_A: Side.LEFT, Opcode.READ_B: Side.RIGHT}
        return tuple(sides[ins.code] for ins in self.reduce.instructions if ins.code in sides)

    def describe(self) -> dict:
        return {
            "format": "aigpu.tile-ir.v1",
            "contraction": self.product.describe(),
            "schedule": self.selection.describe(),
            "regions": [region.describe() for region in (self.begin, self.reduce, self.end)],
        }

    def digest(self) -> str:
        return hashlib.sha256(encode_json(self.describe())).hexdigest()

    def assembly(self) -> str:
        shape = self.shape
        lines = [
            f"tile.matmul @{self.product.operation.name} "
            f"[{shape.rows}, {shape.columns}, {shape.depth}] "
            f"warps({shape.warp_rows}, {shape.warp_columns}) {{",
        ]
        lines.extend(self.begin.lines())
        lines.append(f"  tile.for %step in 0..{self.candidate.grid.depth.count} "
                     f"pipeline({self.candidate.shared.slots})")
        lines.extend(self.reduce.lines())
        lines.extend(self.end.lines())
        lines.append("}")
        return "\n".join(lines)


def lower(product: Contraction, threads: int, policy: TilePolicy = TilePolicy(), *,
          max_blocks: int = 32, max_work: int = (1 << 63) - 1) -> Program:
    selection = search(product, threads, policy, max_blocks=max_blocks, max_work=max_work)
    signature = Signature(product, selection.selected.grid.shape)
    regions = tuple(_region(signature, phase) for phase in Phase)
    return Program(selection, policy, max_blocks, *regions)
