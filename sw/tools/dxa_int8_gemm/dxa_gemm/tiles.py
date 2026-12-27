# SPDX-License-Identifier: Apache-2.0
"""Checked matrix shapes, two-row TMEM images and exact-once host reduction."""

from dataclasses import dataclass
import struct
import zlib

from . import require

MAX_TILES = 512
INT32_MAX = 2**31 - 1
MAX_K = INT32_MAX // 16384
TILE_VALUES = struct.Struct("<16i")


@dataclass(frozen=True)
class Shape:
    m: int
    k: int
    n: int

    def __post_init__(self):
        require(all(type(x) is int and x > 0 for x in (self.m, self.k, self.n)),
                "all dimensions must be positive integers")
        require(self.k <= MAX_K, "K exceeds the signed INT32 range for worst-case INT8 inputs")
        require(self.count <= MAX_TILES, f"work exceeds {MAX_TILES} useful 4x16x4 tiles")
        require(self.m * self.k + self.k * self.n + 4 * self.m * self.n <= 192 * MAX_TILES,
                "input and result byte budget exceeded")

    @property
    def count(self):
        return ((self.m + 3) // 4) * ((self.n + 3) // 4) * ((self.k + 15) // 16)

    @property
    def pairs(self):
        return (self.count + 1) // 2

    def plan(self):
        for r in range(0, self.m, 4):
            for c in range(0, self.n, 4):
                for p in range(0, self.k, 16):
                    yield Tile(r, c, p)
        if self.count % 2:
            yield None


@dataclass(frozen=True)
class Tile:
    row: int
    col: int
    depth: int

    def extent(self, shape):
        return min(4, shape.m - self.row), min(16, shape.k - self.depth), min(4, shape.n - self.col)


def pack(shape, a, b, tile):
    image = bytearray(128)
    if tile is not None:
        rows, depth, cols = tile.extent(shape)
        for step in range(depth):
            segment, lane = divmod(step, 8)
            offset = 64 * segment + lane
            t = tile.depth + step
            for i in range(rows):
                image[offset + 8 * i] = a[(tile.row + i) * shape.k + t]
            for j in range(cols):
                image[offset + 32 + 8 * j] = b[t * shape.n + tile.col + j]
    return bytes(image)


def gzip_member(image, encoding):
    require(len(image) == 128, "a tile requires exactly two 64-byte rows")
    if encoding == "stored":
        block = b"\x01\x80\x00\x7f\xff" + image
    elif encoding == "tail":
        # Preserve very small streams (four aligned 64-bit words). Where
        # the upper segment is all zero, avoid bit-serial literal decoding
        # in the prefix but keep a backreference for the long zero run.
        fixed = gzip_member(image, "fixed")
        if len(fixed) <= 32:
            return fixed
        if any(image[64:]):
            return gzip_member(image, "stored")
        count = len(image.rstrip(b"\0")) + 1
        prefix = image[:count]
        # The dictionary is precisely the output of the preceding block
        # in this member. The decoder needs no external history.
        encoder = zlib.compressobj(level=9, wbits=-15, strategy=zlib.Z_FIXED, zdict=prefix)
        end = encoder.compress(image[count:]) + encoder.flush()
        require(end and end[0] & 7 == 3, "expected a final fixed zero-run block")
        block = struct.pack("<BHH", 0, count, count ^ 0xffff) + prefix + end
    elif encoding == "fixed":
        encoder = zlib.compressobj(level=9, wbits=-15, strategy=zlib.Z_FIXED)
        block = encoder.compress(image) + encoder.flush()
    else:
        raise ValueError("unsupported gzip encoder")
    header = bytes.fromhex("1f8b08000000000000ff")
    frame = header + block + struct.pack("<II", zlib.crc32(image), len(image))
    require(len(frame) <= 0x300 - 0x25f, "gzip member exceeds the first source window")
    return frame


class Reduction:
    """Accept only checked native records in the declared row, column, depth order."""

    def __init__(self, shape):
        self.shape = shape
        self.next_slot = 0
        self.cells = [0] * (shape.m * shape.n)

    def add(self, tile, values):
        shape = self.shape
        require(len(values) == 16, "expected one complete 4x4 record")
        if tile is None:
            require(self.next_slot == shape.count and shape.count % 2 and not any(values),
                    "missing, extra or nonzero padding record")
        else:
            rc, k = divmod(self.next_slot, (shape.k + 15) // 16)
            r, c = divmod(rc, (shape.n + 3) // 4)
            require(self.next_slot < shape.count and tile == Tile(4*r, 4*c, 16*k),
                    "duplicate, missing or reordered tile contribution")
            rows, _, cols = tile.extent(shape)
            for i in range(rows):
                for j in range(cols):
                    index = (tile.row + i) * shape.n + tile.col + j
                    self.cells[index] += values[i * 4 + j]
                    require(-2**31 <= self.cells[index] <= INT32_MAX, "INT32 partial sum overflow")
        self.next_slot += 1

    def finish(self):
        require(self.next_slot == 2 * self.shape.pairs, "incomplete reduction")
        return struct.pack(f"<{len(self.cells)}i", *self.cells)
