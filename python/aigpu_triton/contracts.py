# SPDX-License-Identifier: Apache-2.0
"""Launch geometry, compilation quotas and source-level diagnostics."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import math

from aigpu_cc.ir import DType, InvalidIR
from aigpu_cc.ir.types import MAX_DIM, integer, shape_tuple


class LanguageError(InvalidIR):
    """Invalid kernel declaration, program expression or argument binding."""


class ResourceError(LanguageError):
    """Compilation exceeded a declared static resource limit."""


class MemoryConflict(LanguageError):
    """Two programs can race on a buffer, or one vector store aliases itself."""


@dataclass(frozen=True, slots=True)
class Site:
    filename: str
    line: int
    column: int
    text: str

    def format(self, message: str) -> str:
        return f"{self.filename}:{self.line}:{self.column}: {message}\n    {self.text.strip()}"


class Diagnostic(LanguageError):
    def __init__(self, site: Site, message: str, stack: tuple[tuple[str, int], ...] = (),
                 calls: tuple[tuple[str, Site], ...] = ()):
        self.site = site
        self.issue = message
        self.stack = stack
        self.calls = calls
        suffix = ""
        if stack:
            suffix = "\n    in " + ", ".join(f"{name}={value}" for name, value in stack)
        for name, call in reversed(calls):
            suffix += f"\n    called {name} at {call.filename}:{call.line}:{call.column}"
        super().__init__(site.format(message) + suffix)


def require(condition: bool, message: str):
    if not condition:
        raise LanguageError(message)


def flag(value, name: str) -> bool:
    require(type(value) is bool, f"{name} must be a compile-time boolean")
    return value


def dtype(value, name: str = "dtype") -> DType:
    require(type(value) is DType, f"{name} must be a language element type")
    return value


def integral(value, name: str = "value") -> int:
    return integer(value, name, *DType.I32.bounds)


def positive(value, name: str) -> int:
    return integer(value, name, 1, MAX_DIM)


def axes(values, rank: int, name: str, *, ordered: bool = False) -> tuple[int, ...]:
    if type(values) is int:
        values = (values,)
    require(type(values) is tuple, f"{name} must be an integer or tuple of axes")
    sequence = tuple(integer(i, name, -rank, rank - 1) % rank for i in values)
    require(len(set(sequence)) == len(sequence), f"{name} contains a repeated axis")
    return sequence if ordered else tuple(sorted(sequence))


@dataclass(frozen=True, slots=True)
class Grid:
    """Up to three compile-time launch dimensions, X fastest."""

    x: int
    y: int = 1
    z: int = 1

    def __post_init__(self):
        positive(self.x, "grid x")
        positive(self.y, "grid y")
        positive(self.z, "grid z")
        positive(self.size, "program count")

    @classmethod
    def parse(cls, value) -> Grid:
        if type(value) is Grid:
            return value
        if type(value) is int:
            return cls(value)
        require(type(value) in (tuple, list) and 1 <= len(value) <= 3,
                "a launch grid needs one to three positive dimensions")
        return cls(*value)

    @property
    def shape(self) -> tuple[int, int, int]:
        return self.x, self.y, self.z

    @property
    def size(self) -> int:
        return self.x * self.y * self.z

    def count(self, axis: int) -> int:
        return self.shape[integer(axis, "program axis", 0, 2)]

    def pitch(self, axis: int) -> int:
        return math.prod(self.shape[:integer(axis, "program axis", 0, 2)])

    def coordinates(self, number: int) -> tuple[int, int, int]:
        value = integer(number, "linear program id", 0, self.size - 1)
        row, x = divmod(value, self.x)
        z, y = divmod(row, self.y)
        return x, y, z

    def linear(self, x: int, y: int = 0, z: int = 0) -> int:
        coords = (x, y, z)
        result = 0
        for axis, value in enumerate(coords):
            result += self.pitch(axis) * integer(value, "program coordinate", 0, self.count(axis) - 1)
        return result


@dataclass(frozen=True, slots=True)
class Limits:
    """Limits apply during AST specialization, before target-specific planning."""

    source_bytes: int = 1 << 18
    syntax_nodes: int = 8192
    syntax_depth: int = 64
    programs: int = 65536
    block_elements: int = 1 << 16
    tensor_elements: int = 1 << 22
    index_elements: int = 1 << 26
    constant_bytes: int = 16 << 20
    argument_bytes: int = 128 << 20
    memory_sites: int = 1024
    loop_iterations: int = 4096
    expressions: int = 131072
    definitions: int = 8192
    inline_depth: int = 12
    inline_calls: int = 4096
    inline_values: int = 65536

    def __post_init__(self):
        for field in fields(self):
            positive(getattr(self, field.name), field.name)
        if self.syntax_depth > 128:
            raise LanguageError("the kernel syntax depth cannot exceed 128")
        if self.inline_depth > 32:
            raise LanguageError("the inline function depth cannot exceed 32")


@dataclass(frozen=True, slots=True)
class Usage:
    index_elements: int
    constant_bytes: int
    argument_bytes: int
    memory_sites: int
    loop_iterations: int
    expressions: int
    definitions: int

    def describe(self) -> dict:
        return asdict(self)


class Budget:
    def __init__(self, limits: Limits, grid: Grid):
        require(type(limits) is Limits and type(grid) is Grid, "expected kernel limits and grid")
        self.limits = limits
        self.grid = grid
        self._counters = {f.name: 0 for f in fields(Usage)}
        self.check("programs", grid.size)

    def check(self, name: str, value: int):
        maximum = getattr(self.limits, name)
        if value > maximum:
            raise ResourceError(f"{name} needs {value}, limit is {maximum}")

    def take(self, name: str, amount: int = 1):
        total = self._counters[name] + amount
        self.check(name, total)
        self._counters[name] = total

    def block(self, shape: tuple[int, ...]) -> tuple[int, ...]:
        """Validate the language block and the leading TensorIR program dimension."""
        full = shape_tuple((self.grid.size, *shape))
        self.check("block_elements", math.prod(shape))
        self.check("tensor_elements", math.prod(full))
        return full

    def index(self, shape: tuple[int, ...]) -> tuple[int, ...]:
        full = self.block(shape)
        self.take("index_elements", math.prod(full))
        return full

    def usage(self) -> Usage:
        return Usage(**self._counters)
