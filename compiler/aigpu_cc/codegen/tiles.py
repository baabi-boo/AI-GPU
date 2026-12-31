# SPDX-License-Identifier: Apache-2.0
"""TileIR for bounded INT8 matrix launches on the paired cold DXA transport."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
from typing import Iterator

from ..ir import DType, Graph, InvalidIR, Node
from ..ir.neural import matrix_dimensions
from ..ir.types import MAX_DIM, integer
from ..passes.memory import CapacityError


def ceildiv(n: int, d: int) -> int:
    return (n + d - 1) // d


@dataclass(frozen=True, slots=True)
class DXAPolicy:
    encoding: str = "stored"
    tiles_per_call: int = 512
    max_calls: int = 128
    max_pairs: int = 256

    def __post_init__(self):
        if type(self.encoding) is not str or self.encoding not in ("stored", "fixed", "tail"):
            raise InvalidIR("DXA encoding must be stored, fixed or tail")
        integer(self.tiles_per_call, "DXA tiles per call", 1, 512)
        integer(self.max_calls, "DXA command budget", 1, 65_536)
        integer(self.max_pairs, "DXA process budget", 1, 1_048_576)


@dataclass(frozen=True, slots=True)
class Matrix:
    m: int
    k: int
    n: int

    def __post_init__(self):
        integer(self.m, "rows", 1, (1 << 47))
        integer(self.n, "columns", 1, MAX_DIM)
        integer(self.k, "reduction", 1, ((1 << 31) - 1) // 16384)

    @property
    def grid(self) -> tuple[int, int, int]:
        return ceildiv(self.m, 4), ceildiv(self.k, 16), ceildiv(self.n, 4)

    @property
    def tiles(self) -> int:
        return math.prod(self.grid)

    @property
    def pairs(self) -> int:
        return ceildiv(self.tiles, 2)

    @property
    def operations(self) -> int:
        return 2 * self.m * self.n * self.k

    @property
    def host_bytes(self) -> int:
        return self.m * self.k + self.k * self.n + 4 * self.m * self.n

    def validate_call(self, policy: DXAPolicy):
        if self.tiles > policy.tiles_per_call:
            raise CapacityError("matrix exceeds DXA tile budget per command")
        if self.host_bytes > 98_304:
            raise CapacityError("matrix exceeds DXA host file sizes")


@dataclass(frozen=True, slots=True)
class Launch:
    instance: int
    row: int
    depth: int
    col: int
    shape: Matrix

    @property
    def rows(self) -> slice:
        return slice(self.row, self.row + self.shape.m)

    @property
    def cols(self) -> slice:
        return slice(self.col, self.col + self.shape.n)

    @property
    def reduction(self) -> slice:
        return slice(self.depth, self.depth + self.shape.k)


def _odd_chunks(extent: int, width: int) -> int:
    count, last = divmod(extent, width)
    return count * (width % 2) + (last % 2)


def _metrics(matrix: Matrix, grid: tuple[int, int, int]) -> tuple[int, int, int, int]:
    rm, rk, rn = matrix.grid
    tm, tk, tn = grid
    a, b, c = ceildiv(rm, tm), ceildiv(rk, tk), ceildiv(rn, tn)
    # A Cartesian block needs a dummy exactly when all three tile counts are odd.
    dummy = _odd_chunks(rm, tm) * _odd_chunks(rk, tk) * _odd_chunks(rn, tn)
    m, k, n = matrix.m, matrix.k, matrix.n
    transferred = m * k * c + k * n * a + 4 * m * n * b
    return (matrix.tiles + dummy) // 2, a * b * c, transferred, b


@lru_cache(maxsize=512)
def _choose_grid(matrix: Matrix, max_tiles: int, max_calls: int) -> tuple[int, int, int]:
    rows, depth, cols = matrix.grid
    if matrix.tiles <= max_tiles:
        return matrix.grid
    best = None
    for tm in range(1, min(rows, max_tiles) + 1):
        for tn in range(1, min(cols, max_tiles // tm) + 1):
            for tk in range(1, min(depth, max_tiles // (tm * tn)) + 1):
                grid = (tm, tk, tn)
                key = (*_metrics(matrix, grid), -tk, -tn, -tm)
                if key[1] > max_calls:
                    continue
                if best is None or key < best[0]:
                    best = (key, grid)
    if best is None:
        raise CapacityError("no grid fits the DXA command budget")
    return best[1]


@dataclass(frozen=True, slots=True)
class TilePlan:
    output: str
    kind: str
    batch: tuple[int, ...]
    matrix: Matrix
    grid: tuple[int, int, int]
    policy: DXAPolicy

    def __post_init__(self):
        if self.kind not in ("matmul", "conv2d"):
            raise InvalidIR(f"no DXA lowering for {self.kind!r}")
        if type(self.batch) is not tuple or any(type(n) is not int or n < 1 for n in self.batch):
            raise InvalidIR("invalid batch dimensions")
        if type(self.grid) is not tuple or len(self.grid) != 3:
            raise InvalidIR("expected a 3-axis grid")
        for width, bound in zip(self.grid, self.matrix.grid):
            integer(width, "tile block size", 1, bound)
        if math.prod(self.grid) > self.policy.tiles_per_call:
            raise CapacityError("grid exceeds DXA call capacity")
        self.block.validate_call(self.policy)
        if self.pairs > self.policy.max_pairs or self.calls > self.policy.max_calls:
            raise CapacityError(
                f"{self.output}: plan requires {self.calls} commands and {self.pairs} pairs, "
                f"budget allows {self.policy.max_calls} commands and {self.policy.max_pairs} pairs"
            )

    @property
    def instances(self) -> int:
        return math.prod(self.batch)

    @property
    def block(self) -> Matrix:
        tm, tk, tn = self.grid
        return Matrix(min(self.matrix.m, tm * 4), min(self.matrix.k, tk * 16), min(self.matrix.n, tn * 4))

    @property
    def calls(self) -> int:
        return _metrics(self.matrix, self.grid)[1] * self.instances

    @property
    def pairs(self) -> int:
        return _metrics(self.matrix, self.grid)[0] * self.instances

    @property
    def operations(self) -> int:
        return self.matrix.operations * self.instances

    @property
    def host_bytes(self) -> int:
        return _metrics(self.matrix, self.grid)[2] * self.instances

    @property
    def splits(self) -> int:
        return _metrics(self.matrix, self.grid)[3]

    def launches(self) -> Iterator[Launch]:
        block = self.block
        m, k, n = self.matrix.m, self.matrix.k, self.matrix.n
        for instance in range(self.instances):
            for row in range(0, m, block.m):
                for col in range(0, n, block.n):
                    for depth in range(0, k, block.k):
                        size = Matrix(min(block.m, m - row), min(block.k, k - depth), min(block.n, n - col))
                        yield Launch(instance, row, depth, col, size)

    def describe(self) -> dict:
        return {
            "kind": self.kind,
            "output": self.output,
            "batch": list(self.batch),
            "shape_mkn": [self.matrix.m, self.matrix.k, self.matrix.n],
            "block_mkn": [self.block.m, self.block.k, self.block.n],
            "useful_tiles": self.matrix.tiles * self.instances,
            "dummy_tiles": 2 * self.pairs - self.matrix.tiles * self.instances,
            "calls": self.calls,
            "pairs": self.pairs,
            "host_bytes": self.host_bytes,
            "depth_splits": self.splits,
            "useful_ops": self.operations,
            "padding_ops": 1024 * self.pairs - self.operations,
            "encoding": self.policy.encoding,
        }


def tile_matrix(output: str, kind: str, batch: tuple[int, ...],
                matrix: Matrix, policy: DXAPolicy) -> TilePlan:
    count = math.prod(batch)
    if count < 1 or count > policy.max_calls:
        raise CapacityError(f"{output}: batch exceeds DXA command budget")
    if count * matrix.pairs > policy.max_pairs:
        raise CapacityError(f"{output}: shape exceeds DXA model process budget")
    grid = _choose_grid(matrix, policy.tiles_per_call, policy.max_calls // count)
    return TilePlan(output, kind, batch, matrix, grid, policy)


def lower_product(graph: Graph, node: Node, policy: DXAPolicy) -> TilePlan:
    if node.kind not in ("matmul", "conv2d"):
        raise InvalidIR(f"{node.name}: DXA requires a dense product")
    a, b = (graph.types[s] for s in node.inputs[:2])
    if a.dtype != DType.I8 or b.dtype != DType.I8 or node.type.dtype != DType.I32:
        raise InvalidIR(f"{node.name}: DXA requires i8 x i8 to i32")
    opts = node.options
    if node.kind == "matmul":
        batch, m, k, n = matrix_dimensions(a, b, opts["transpose_a"], opts["transpose_b"])
        return tile_matrix(node.name, node.kind, batch, Matrix(m, k, n), policy)
    groups = opts["groups"]
    samples, channels, height, width = node.type.shape
    matrix = Matrix(samples * height * width, math.prod(b.shape[1:]), channels // groups)
    return tile_matrix(node.name, node.kind, (groups,), matrix, policy)
