# SPDX-License-Identifier: Apache-2.0
"""Stream logical warp requests from a tile program before native instruction selection."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from itertools import islice
from typing import Iterator, Mapping

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from .banks import Banks, Operation, Service
from .block import LANES, ceil_div
from .ir import Program
from .pipeline import Action, Tick, schedule
from .routes import TileRoutes
from .shared import LINE_BYTES, Side, read_groups


class Operand(str, Enum):
    A = "a"
    B = "b"
    SCALE_A = "scale_a"
    SCALE_B = "scale_b"
    VALIDATE_A = "validate_a"
    VALIDATE_B = "validate_b"
    BIAS = "bias"
    RESULT = "result"
    QUERY = "query"
    KEY = "key"
    VALUE = "value"
    MASK = "mask"
    INPUT = "input"
    SEED = "seed"
    RESIDUAL = "residual"
    WEIGHT = "weight"
    SCALE = "scale"
    ZERO = "zero"
    EXCHANGE = "exchange"
    EXPERT_ID = "expert_id"
    EXPERT_MAP = "expert_map"
    LOGIT = "logit"
    UP = "up"
    GATE = "gate"
    DOWN = "down"
    FEATURE = "feature"


class Direction(str, Enum):
    FETCH = "global_load"
    FILL = "local_write"
    READ = "local_read"
    WRITE = "global_store"


@dataclass(frozen=True, slots=True)
class Addresses:
    """Absolute global addresses or offsets relative to a cache-line aligned arena."""

    a: int
    b: int
    bias: int | None
    result: int

    @classmethod
    def bind(cls, program: Program, addresses: Mapping[str, int]) -> Addresses:
        names = program.product.operation.inputs
        result = program.product.operation.name
        try:
            bias = addresses[names[2]] if len(names) == 3 else None
            bases = cls(addresses[names[0]], addresses[names[1]], bias, addresses[result])
        except KeyError as exc:
            raise InvalidIR(f"missing tensor base address {exc}") from exc
        bases.verify(program)
        return bases

    @classmethod
    def dense(cls, program: Program) -> Addresses:
        """Assign deterministic nonoverlapping ranges for a standalone product."""
        bases = {}
        offset = 0
        operation = program.product.operation
        names = operation.inputs + (operation.name,)
        specs = program.product.inputs + (operation.type,)
        for name, spec in zip(names, specs):
            if name in bases:
                continue
            bases[name] = offset
            offset += ceil_div(spec.nbytes, LINE_BYTES) * LINE_BYTES
        return cls.bind(program, bases)

    def verify(self, program: Program):
        product = program.product
        if (self.bias is None) != (product.bias is None):
            raise InvalidIR("bias base and matrix signature disagree")
        pointers = (self.a, self.b) if self.bias is None else (self.a, self.b, self.bias)
        for ptr, spec in zip((*pointers, self.result), (*product.inputs, product.operation.type)):
            integer(ptr, "trace base address", 0, MAX_ADDRESS - spec.nbytes + 1)
            if ptr % spec.dtype.bytes:
                raise InvalidIR("trace base is not scalar-aligned")
        for i, name in enumerate(product.operation.inputs):
            for j in range(i):
                if name == product.operation.inputs[j] and pointers[i] != pointers[j]:
                    raise InvalidIR("one tensor has two different trace addresses")


@dataclass(frozen=True, slots=True)
class Request:
    """One logical, possibly all-masked, warp memory operation."""

    tile: int
    warp: int
    step: int | None
    operand: Operand
    direction: Direction
    width: int
    addresses: tuple[int | None, ...]

    def __post_init__(self):
        integer(self.tile, "trace tile", 0, MAX_ADDRESS)
        integer(self.warp, "warp", 0, 7)
        if self.step is not None:
            integer(self.step, "trace reduction step", 0, MAX_ADDRESS)
        if type(self.operand) is not Operand or type(self.direction) is not Direction:
            raise InvalidIR("invalid memory request")
        integer(self.width, "request width", 1, 4)
        if self.width == 3 or (self.local and self.width != 4):
            raise InvalidIR("invalid operand width")
        if type(self.addresses) is not tuple or len(self.addresses) != LANES:
            raise InvalidIR("expected a complete logical warp")
        for byte in self.addresses:
            if byte is not None:
                integer(byte, "memory request address", 0, MAX_ADDRESS - self.width + 1)
                if byte % self.width:
                    raise InvalidIR("unaligned scalar request")

    @property
    def local(self) -> bool:
        return self.direction in (Direction.FILL, Direction.READ)

    @property
    def reading(self) -> bool:
        return self.direction in (Direction.FETCH, Direction.READ)

    @property
    def active(self) -> int:
        return sum(byte is not None for byte in self.addresses)

    @property
    def lane_mask(self) -> int:
        return sum(1 << i for i, byte in enumerate(self.addresses) if byte is not None)

    @property
    def useful_bytes(self) -> int:
        return len(set(self.addresses) - {None}) * self.width

    def service(self) -> Service:
        if not self.local:
            raise InvalidIR("only local requests use the bank conflict model")
        kind = Operation.LOAD if self.reading else Operation.STORE
        return Banks().grant(self.addresses, access_bytes=self.width, operation=kind)

    def cache_lines(self, line_bytes: int = LINE_BYTES) -> tuple[int, ...]:
        if self.local:
            raise InvalidIR("local access has no global lines")
        integer(line_bytes, "cache line size", 4, 65536)
        if line_bytes & (line_bytes - 1):
            raise InvalidIR("cache line size must be a power of two")
        return tuple(dict.fromkeys(addr // line_bytes for addr in self.addresses if addr is not None))

    def describe(self) -> dict:
        data = {**asdict(self), "lane_mask": self.lane_mask, "active": self.active,
                "distinct_bytes": self.useful_bytes}
        if self.local:
            data["banks"] = asdict(self.service())
        else:
            data["cache_lines"] = self.cache_lines()
        return data


@dataclass(frozen=True, slots=True)
class Range:
    """Bound the work of a diagnostic independently of compiler admission limits."""

    first: int = 0
    count: int | None = None
    limit: int = 100_000

    def __post_init__(self):
        integer(self.first, "first diagnostic tile", 0, MAX_ADDRESS)
        if self.count is not None:
            integer(self.count, "diagnostic tile count", 1, MAX_ADDRESS)
        integer(self.limit, "trace request budget", 1, (1 << 31) - 1)

    def resolve(self, program: Program, *, local: bool) -> range:
        candidate = program.candidate
        tiles = candidate.grid.tiles
        count = tiles - self.first if self.count is None else self.count
        integer(count, "diagnostic tile count", 1, tiles - self.first)
        geometry = candidate.geometry
        per_tile = (geometry.global_warp_loads + geometry.global_warp_stores) // tiles
        if local:
            per_tile += candidate.cost.bank_groups
        if count * per_tile > self.limit:
            raise InvalidIR(f"trace requires {count * per_tile} requests, limit is {self.limit}")
        return range(self.first, self.first + count)


def _pad(values: tuple[int | None, ...]) -> tuple[int | None, ...]:
    return values + (None,) * (LANES - len(values))


class _Emitter:
    def __init__(self, program: Program, ordinal: int, bases: Addresses):
        self.routes = TileRoutes(program, ordinal)
        self.tile = ordinal
        self.bases = bases
        self.pipeline = schedule(program)

    def _copy(self, event: Tick, local: bool) -> Iterator[Request]:
        routes = self.routes
        width = routes.product.operand_dtype.bytes
        for side in routes.program.copy_order:
            left = side == Side.LEFT
            operand = Operand.A if left else Operand.B
            base = self.bases.a if left else self.bases.b
            panel = routes.product.left if left else routes.product.right
            placement = routes.shared.left if left else routes.shared.right
            start = routes.grid.depth.start(event.step)
            rows = routes.output.height if left else routes.grid.depth.valid(event.step)
            cols = routes.grid.depth.valid(event.step) if left else routes.output.width
            origin = {
                **routes.product.batch_point(routes.output.batch),
                "m": routes.output.row, "n": routes.output.column, "k": start,
            }
            first = base + panel.access.byte_offset(origin)
            address = routes.shared.offset(side, event.step)
            for index, group in enumerate(placement.pattern.groups()):
                warp = index % routes.shape.warps
                global_bytes = tuple(
                    first + panel.element(r, c) * width if r < rows and c < cols else None
                    for r, c in group
                )
                yield Request(self.tile, warp, event.step, operand, Direction.FETCH, width, _pad(global_bytes))
                if local:
                    offsets = tuple(address + placement.layout.address(*pos) for pos in group)
                    yield Request(self.tile, warp, event.step, operand, Direction.FILL, 4, _pad(offsets))

    def _compute(self, event: Tick) -> Iterator[Request]:
        routes = self.routes
        for k in range(routes.grid.depth.valid(event.step)):
            for operand, panel, slots in (
                    (Operand.A, routes.shared.left, routes.shape.thread_rows),
                    (Operand.B, routes.shared.right, routes.shape.thread_columns)):
                base = routes.shared.offset(panel.side, event.step)
                for i, group in enumerate(read_groups(panel.side, routes.shape, k)):
                    offsets = tuple(base + panel.layout.address(*pos) for pos in group)
                    yield Request(self.tile, i // slots, event.step, operand, Direction.READ, 4, offsets)

    def _finish(self) -> Iterator[Request]:
        routes = self.routes
        stores = routes.stores()
        for i in range(routes.shape.registers * routes.shape.warps):
            group = tuple(islice(stores, LANES))
            warp = i % routes.shape.warps
            if self.bases.bias is not None:
                offsets = tuple(None if s.masked else self.bases.bias + s.bias_byte for s in group)
                yield Request(self.tile, warp, None, Operand.BIAS, Direction.FETCH, 4, offsets)
            offsets = tuple(None if s.masked else self.bases.result + s.output_byte for s in group)
            yield Request(self.tile, warp, None, Operand.RESULT, Direction.WRITE, 4, offsets)

    def requests(self, local: bool) -> Iterator[Request]:
        for event in self.pipeline.trace(limit=self.pipeline.steps):
            if event.action is Action.COPY:
                yield from self._copy(event, local)
            if local and event.action is Action.COMPUTE:
                yield from self._compute(event)
        yield from self._finish()


def requests(program: Program, *, bases: Addresses | None = None, scope: Range = Range(),
             local: bool = True) -> Iterator[Request]:
    """Logical tile order. Within each copy round warps are shown from lowest to highest."""
    if type(program) is not Program or type(scope) is not Range or type(local) is not bool:
        raise InvalidIR("invalid request trace options")
    if bases is None:
        bases = Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("invalid trace base addresses")
    bases.verify(program)
    for ordinal in scope.resolve(program, local=local):
        yield from _Emitter(program, ordinal, bases).requests(local)
