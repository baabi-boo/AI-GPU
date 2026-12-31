# SPDX-License-Identifier: Apache-2.0
"""Account for literal, copy and header bits in the cold tile's bounded gzip subset."""

from __future__ import annotations

from dataclasses import dataclass
import struct
import zlib

from .records import ProfileError, check, same

HEADER = bytes.fromhex("1f8b08000000000000ff")
TILE_BYTES = 128
MAX_MEMBER = 0x300 - 0x25F


@dataclass(frozen=True)
class Copy:
    bit: int
    code_bits: int
    output: int
    length: int
    distance: int

    @property
    def overlap(self) -> int:
        return max(0, self.length - self.distance)


@dataclass(frozen=True)
class Block:
    kind: str
    first_bit: int
    end_bit: int
    start_byte: int
    end_byte: int
    literal_bytes: int
    literal_bits: int
    copies: tuple[Copy, ...]

    @property
    def copy_bits(self) -> int:
        return sum(c.code_bits for c in self.copies)

    @property
    def overhead_bits(self) -> int:
        return self.end_bit - self.first_bit - self.literal_bits - self.copy_bits


@dataclass(frozen=True)
class Member:
    image: bytes
    blocks: tuple[Block, ...]
    alignment: int

    @property
    def layout(self) -> tuple[str, ...]:
        return tuple(block.kind for block in self.blocks)

    @property
    def references(self) -> tuple[Copy, ...]:
        return tuple(c for block in self.blocks for c in block.copies)

    @property
    def literal_bits(self) -> int:
        return sum(b.literal_bits for b in self.blocks)

    @property
    def copy_bits(self) -> int:
        return sum(b.copy_bits for b in self.blocks)

    @property
    def framing_bits(self) -> int:
        return 144 + self.alignment + sum(b.overhead_bits for b in self.blocks)


class _Bits:
    def __init__(self, payload: bytes):
        self.value = int.from_bytes(payload, "little")
        self.end = len(payload) * 8
        self.at = 0

    def read(self, width: int) -> int:
        check(self.at + width <= self.end, "truncated DEFLATE field")
        value = (self.value >> self.at) & ((1 << width) - 1)
        self.at += width
        return value

    def code(self, width: int) -> int:
        # Huffman codes alone are serialized most significant bit first.
        value = 0
        for _ in range(width):
            value = (value << 1) | self.read(1)
        return value

    def align(self) -> int:
        n = -self.at % 8
        self.read(n)
        return n

    def symbol(self) -> int:
        prefix = self.code(7)
        if prefix <= 23:
            return 256 + prefix
        value = (prefix << 1) | self.read(1)
        if value <= 191:
            return value - 48
        if value <= 199:
            return 280 + value - 192
        return 144 + ((value << 1) | self.read(1)) - 400

    def length(self, symbol: int) -> int:
        if symbol < 265:
            return symbol - 254
        if symbol == 285:
            return 258
        check(symbol <= 284, "reserved DEFLATE length")
        group, index = divmod(symbol - 265, 4)
        width = group + 1
        return 3 + ((4 + index) << width) + self.read(width)

    def distance(self) -> int:
        symbol = self.code(5)
        if symbol < 4:
            return symbol + 1
        check(symbol <= 29, "reserved DEFLATE distance")
        width = symbol // 2 - 1
        return 1 + ((2 + symbol % 2) << width) + self.read(width)


def _stored(bits: _Bits, output: bytearray, start: int) -> Block:
    origin = len(output)
    bits.align()
    size = bits.read(16)
    check(bits.read(16) == size ^ 0xFFFF, "stored length complement mismatch")
    check(origin + size <= TILE_BYTES, "stored data exceeds the tile")
    for _ in range(size):
        output.append(bits.read(8))
    return Block("stored", start, bits.at, origin, len(output), size, 8 * size, ())


def _fixed(bits: _Bits, output: bytearray, start: int) -> Block:
    origin = len(output)
    literals = 0
    literal_bits = 0
    copies = []
    while True:
        offset = bits.at
        symbol = bits.symbol()
        if symbol == 256:
            break
        if symbol < 256:
            check(len(output) < TILE_BYTES, "literal exceeds the tile")
            output.append(symbol)
            literals += 1
            literal_bits += bits.at - offset
            continue
        length = bits.length(symbol)
        distance = bits.distance()
        check(distance <= len(output), "backreference precedes the tile")
        check(len(output) + length <= TILE_BYTES, "backreference exceeds the tile")
        copies.append(Copy(offset, bits.at - offset, len(output), length, distance))
        for _ in range(length):
            output.append(output[-distance])
    return Block("fixed", start, bits.at, origin, len(output), literals, literal_bits, tuple(copies))


def inspect(member: bytes) -> Member:
    """Decode the single-member subset exercised by the INT8 host's three encoders."""
    check(20 <= len(member) <= MAX_MEMBER, "compressed member outside the source window")
    check(member.startswith(HEADER), "unexpected gzip header")
    checksum, size = struct.unpack_from("<II", member, len(member) - 8)
    check(size == TILE_BYTES, "gzip output size is not a tile")
    payload = member[10:-8]
    bits = _Bits(payload)
    blocks = []
    output = bytearray()
    last = False
    while not last:
        start = bits.at
        last = bool(bits.read(1))
        kind = bits.read(2)
        if kind == 0:
            block = _stored(bits, output, start)
        elif kind == 1:
            block = _fixed(bits, output, start)
        else:
            raise ProfileError("dynamic and reserved blocks are outside the INT8 transport subset")
        blocks.append(block)
        check(len(blocks) <= 2, "excess blocks in the INT8 stream")
    alignment = bits.align()
    same(bits.at, bits.end, "compressed body length")
    same(len(output), TILE_BYTES, "tile output length")
    same(zlib.crc32(output), checksum, "tile CRC")
    result = Member(bytes(output), tuple(blocks), alignment)
    check(result.layout in (("fixed",), ("stored",), ("stored", "fixed")), "unexpected block order")
    same(result.literal_bits + result.copy_bits + result.framing_bits, len(member) * 8, "compressed bit ledger")
    try:
        native = zlib.decompress(member, wbits=31)
    except zlib.error as error:
        raise ProfileError(f"gzip decode failed: {error}") from error
    same(native, result.image, "independent gzip decode")
    return result
