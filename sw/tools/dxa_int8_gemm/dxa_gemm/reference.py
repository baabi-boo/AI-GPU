# SPDX-License-Identifier: Apache-2.0
"""Scalar truth from original signed row-major operands, independent of the wire layout."""

from random import Random
import struct


class Mismatch(ValueError):
    def __init__(self, row, col, depth, expected, observed):
        super().__init__(f"cell [{row},{col}], K {depth}: expected {expected}, observed {observed}")
        self.detail = dict(row=row, column=col, depth=depth, expected=expected, observed=observed)


def generate(shape, seed):
    rng = Random(seed)

    def operand(size):
        return bytes(rng.randrange(-128, 128) & 255 for _ in range(size))

    return operand(shape.m * shape.k), operand(shape.k * shape.n)


def check_tile(shape, a, b, tile, values):
    if len(values) != 16:
        raise ValueError("expected 16 signed cells")
    lhs = memoryview(a).cast("b")
    rhs = memoryview(b).cast("b")
    for index, observed in enumerate(values):
        i, j = divmod(index, 4)
        expected = 0
        if tile:
            row = tile.row + i
            col = tile.col + j
            depth = [tile.depth, min(tile.depth + 16, shape.k)]
            if row < shape.m and col < shape.n:
                for t in range(*depth):
                    expected += lhs[row * shape.k + t] * rhs[t * shape.n + col]
        else:
            row, col, depth = i, j, None
        if observed != expected:
            raise Mismatch(row, col, depth, expected, observed)


def check_dense(shape, a, b, output):
    if len(output) != 4 * shape.m * shape.n:
        raise ValueError("expected M*N little-endian INT32 cells")
    lhs = memoryview(a).cast("b")
    rhs = memoryview(b).cast("b")
    for index, (observed,) in enumerate(struct.iter_unpack("<i", output)):
        r, c = divmod(index, shape.n)
        row = lhs[r * shape.k:(r + 1) * shape.k]
        column = rhs[c::shape.n]
        expected = sum(x * y for x, y in zip(row, column, strict=True))
        if observed != expected:
            raise Mismatch(r, c, [0, shape.k], expected, observed)
