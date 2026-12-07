#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate deterministic raw DE vectors using external codec implementations.

Python zlib supplies RFC 1951 reference compression/inflation. The LZ4 and
Snappy C ABIs are loaded from the local system library; no Python extension
or network fetch is needed. Directed successful corner cases are also sent
through the external decoder before their bytes are exported for RTL.
"""

import argparse
import ctypes as C
import ctypes.util
from dataclasses import dataclass
from pathlib import Path
import random
import struct
import zlib


@dataclass(frozen=True)
class Vector:
    name: str
    codec: int
    error: int
    limit: int
    expected: bytes
    packed: bytes


class Libraries:
    def __init__(self):
        def library(name):
            path = ctypes.util.find_library(name)
            if not path:
                raise RuntimeError(f"missing native lib{name}; install the local runtime library")
            return C.CDLL(path)

        self.lz = library("lz4")
        self.sn = library("snappy")
        self.lz.LZ4_compressBound.argtypes = [C.c_int]
        self.lz.LZ4_compress_default.argtypes = [C.c_char_p, C.c_void_p, C.c_int, C.c_int]
        self.lz.LZ4_decompress_safe.argtypes = [C.c_char_p, C.c_void_p, C.c_int, C.c_int]
        self.sn.snappy_max_compressed_length.argtypes = [C.c_size_t]
        self.sn.snappy_max_compressed_length.restype = C.c_size_t
        self.sn.snappy_compress.argtypes = [C.c_char_p, C.c_size_t, C.c_void_p, C.POINTER(C.c_size_t)]
        self.sn.snappy_uncompress.argtypes = self.sn.snappy_compress.argtypes

    def encode(self, codec, plain):
        if codec == 0:
            cap = self.lz.LZ4_compressBound(len(plain))
            dest = C.create_string_buffer(cap)
            made = self.lz.LZ4_compress_default(plain, dest, len(plain), cap)
            if made <= 0:
                raise ValueError("LZ4 reference compression failed")
            return dest.raw[:made]
        cap = C.c_size_t(self.sn.snappy_max_compressed_length(len(plain)))
        dest = C.create_string_buffer(cap.value)
        if self.sn.snappy_compress(plain, len(plain), dest, C.byref(cap)) != 0:
            raise ValueError("Snappy reference compression failed")
        return dest.raw[:cap.value]

    def decode(self, codec, packed, size):
        dest = C.create_string_buffer(max(1, size))
        if codec == 0:
            result = self.lz.LZ4_decompress_safe(packed, dest, len(packed), size)
            if result != size:
                raise ValueError(f"LZ4 reference returned {result}, expected {size}")
        else:
            cap = C.c_size_t(size)
            result = self.sn.snappy_uncompress(packed, len(packed), dest, C.byref(cap))
            if result != 0 or cap.value != size:
                raise ValueError(f"Snappy reference returned status {result}, length {cap.value}")
        return dest.raw[:size]


def varint(n):
    bits = bytearray()
    while n >= 0x80:
        bits.append(0x80 | (n & 0x7f))
        n >>= 7
    bits.append(n)
    return bytes(bits)


def sn_literal(data):
    assert data
    n = len(data) - 1
    if n < 60:
        return bytes([n << 2]) + data
    width = (n.bit_length() + 7) // 8
    return bytes([(59 + width) << 2]) + n.to_bytes(width, "little") + data


def lz_ext(n):
    return b"\xff" * (n // 255) + bytes([n % 255])


class Bits:
    def __init__(self):
        self.buf = bytearray()
        self.pos = 0

    def lsb(self, value, width):
        for shift in range(width):
            if self.pos % 8 == 0:
                self.buf.append(0)
            self.buf[-1] |= ((value >> shift) & 1) << (self.pos % 8)
            self.pos += 1

    def huff(self, code, width):
        for shift in reversed(range(width)):
            self.lsb((code >> shift) & 1, 1)

    def data(self):
        return bytes(self.buf)


def canonical(lengths):
    symbols = sorted((width, sym) for sym, width in enumerate(lengths) if width)
    previous = code = 0
    table = {}
    for width, sym in symbols:
        code <<= width - previous
        table[sym] = (code, width)
        code += 1
        previous = width
    return table


def fixed_lit(word, symbol):
    widths = [8] * 144 + [9] * 112 + [7] * 24 + [8] * 8
    word.huff(*canonical(widths)[symbol])


CL_ORDER = (16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15)


def dynamic_header(nlit, ndist, meta_lengths):
    bits = Bits()
    bits.lsb(5, 3)  # Final dynamic block.
    bits.lsb(nlit - 257, 5)
    bits.lsb(ndist - 1, 5)
    widths = [meta_lengths.get(symbol, 0) for symbol in CL_ORDER]
    count = max(4, 1 + max((i for i, width in enumerate(widths) if width), default=0))
    bits.lsb(count - 4, 4)
    for width in widths[:count]:
        bits.lsb(width, 3)
    meta = canonical([meta_lengths.get(i, 0) for i in range(19)])
    return bits, meta


def dynamic_zeros(bits, meta, count):
    while count >= 11:
        chunk = min(count, 138)
        bits.huff(*meta[18])
        bits.lsb(chunk - 11, 7)
        count -= chunk
    while count:
        bits.huff(*meta[0])
        count -= 1


def raw_deflate(plain, level=6, strategy=zlib.Z_DEFAULT_STRATEGY):
    comp = zlib.compressobj(level, zlib.DEFLATED, -15, 8, strategy)
    return comp.compress(plain) + comp.flush()


def fixtures():
    oracle = Libraries()
    rng = random.Random(0x195104)
    vectors = []

    def good(name, codec, plain, packed):
        got = zlib.decompress(packed, -15) if codec == 2 else oracle.decode(codec, packed, len(plain))
        if got != plain:
            raise ValueError(f"{name}: external decoder disagrees with directed expected bytes")
        vectors.append(Vector(name, codec, 0, len(plain), plain, packed))

    def bad(name, codec, packed, limit, error, prefix=b""):
        vectors.append(Vector(name, codec, error, limit, prefix, packed))

    # Independent implementation encoders, plus literal-heavy, near/far
    # matches, incompressible data and output longer than a history wrap.
    base = [b"", b"a", b"abcde", b"xyz\0" * 400, bytes(range(256)) * 300, rng.randbytes(8191)]
    base.extend(rng.randbytes(rng.randrange(1, 180)) * rng.randrange(1, 22) +
                rng.randbytes(rng.randrange(0, 290)) for _ in range(29))
    for i, plain in enumerate(base):
        for codec in (0, 1):
            good(f"native_{codec}_{i}", codec, plain, oracle.encode(codec, plain))
        for name, level, strategy in (("stored", 0, zlib.Z_DEFAULT_STRATEGY),
                                      ("fixed", 6, zlib.Z_FIXED),
                                      ("adaptive", 6, zlib.Z_DEFAULT_STRATEGY)):
            good(f"zlib_{name}_{i}", 2, plain, raw_deflate(plain, level, strategy))

    wide = bytes((i ^ (i >> 8)) & 255 for i in range(65537))
    prefix = wide[:65535]
    tail = b"ENDLZ4!!"
    good("lz4_long_literals_max_distance", 0, prefix + prefix[:4] + tail,
         b"\xf0" + lz_ext(len(prefix) - 15) + prefix + b"\xff\xff\x80" + tail)
    good("lz4_extended_match_run", 0, b"Q" * 702 + b"12345",
         b"\x1fQ\x01\x00" + lz_ext(701 - 19) + b"\x5012345")
    p = wide[:400]
    good("snappy_copy1_high_offset", 1, p + p[100:111],
         varint(len(p) + 11) + sn_literal(p) + bytes([0x3d, 44]))
    p = wide[:65536]
    good("snappy_copy4_full_window", 1, p + p[:64],
         varint(len(p) + 64) + sn_literal(p) + b"\xff" + struct.pack("<I", 65536))
    good("snappy_literal_width_three", 1, wide, varint(len(wide)) + sn_literal(wide))

    sample = (b"river delta, river bank; rocks, water, air.\n" * 320 +
              bytes([0, 1, 2, 3, 5, 8, 13, 21]) * 120 + rng.randbytes(40))
    dynamic = raw_deflate(sample)
    if (dynamic[0] >> 1) & 3 != 2:
        raise ValueError("zlib did not generate the mandatory dynamic case")
    good("deflate_zlib_dynamic", 2, sample, dynamic)
    good("deflate_huffman_only", 2, sample, raw_deflate(sample, 6, zlib.Z_HUFFMAN_ONLY))

    # Stored -> fixed transition, with a valid maximum-distance backreference
    # into the previous block. zlib's default compressor rarely emits 32768.
    p = wide[:32768]
    w = Bits()
    w.lsb(3, 3)
    fixed_lit(w, 257)
    w.huff(29, 5)
    w.lsb(8191, 13)
    fixed_lit(w, 256)
    good("deflate_max_distance_across_blocks", 2, p + p[:3],
         b"\0" + struct.pack("<HH", len(p), len(p) ^ 0xffff) + p + w.data())

    # Dynamic length repeat 16 crosses the literal/distance boundary.
    w, m = dynamic_header(258, 4, {0: 2, 2: 2, 16: 2, 18: 2})
    dynamic_zeros(w, m, 65)
    w.huff(*m[2])
    dynamic_zeros(w, m, 189)
    w.huff(*m[2])
    for _ in range(2):
        w.huff(*m[16])
        w.lsb(0, 2)
    w.huff(0, 2)  # literal A
    w.huff(3, 2)  # length 3
    w.huff(0, 2)  # distance 1
    w.huff(2, 2)  # end of block
    good("deflate_dynamic_cross_tree_repeat", 2, b"AAAA", w.data())

    # Full prefix depth 15 and an all-literal stream with empty distances.
    w, m = dynamic_header(257, 1, {i: 4 if i < 13 else 5 for i in range(19)})
    ll = [0] * 257
    ll[:14] = range(1, 15)
    ll[90] = ll[256] = 15
    for width in ll + [0]:
        w.huff(*m[width])
    code = canonical(ll)
    w.huff(*code[90])
    w.huff(*code[256])
    good("deflate_dynamic_length15_no_distance", 2, b"Z", w.data())

    bad("lz4_missing_token", 0, b"", 0, 1)
    bad("lz4_missing_literal_extension", 0, b"\xf0\xff", 300, 1)
    bad("lz4_truncated_literal", 0, b"\x40X", 4, 1)
    bad("lz4_truncated_offset", 0, b"\x10A\x01", 20, 1, b"A")
    bad("lz4_zero_offset", 0, b"\x10A\0\0\x8012345678", 13, 3, b"A")
    bad("lz4_offset_before_start", 0, b"\x10A\x02\0\x8012345678", 13, 3, b"A")
    bad("lz4_match_as_final_sequence", 0, b"\x18A\x01\0", 13, 1, b"A" * 13)
    bad("lz4_short_final_literals", 0, b"\x18A\x01\0\x40abcd", 17, 1, b"A" * 13)
    bad("lz4_declared_output_too_small", 0, b"\x20AB", 1, 2)
    bad("lz4_declared_output_too_large", 0, b"\x20AB", 3, 2, b"AB")

    bad("snappy_varint_overflow", 1, b"\x80\x80\x80\x80\x10\x00", 0, 1)
    bad("snappy_varint_unterminated", 1, b"\x80\x80\x80\x80\x80", 0, 1)
    bad("snappy_declared_output_mismatch", 1, b"\x02\x04AB", 3, 2)
    bad("snappy_truncated_copy2", 1, b"\x04\x00A\x0a\x01", 4, 1, b"A")
    bad("snappy_zero_distance", 1, b"\x04\x00A\x0a\0\0", 4, 3, b"A")
    bad("snappy_oversize_copy", 1, b"\x04\x00A\x0e\x01\0", 4, 2, b"A")
    bad("snappy_copy_beyond_window", 1, varint(len(wide) + 1) + sn_literal(wide) +
        b"\x03" + struct.pack("<I", 65537), len(wide) + 1, 3, wide)
    bad("snappy_literal_length_overflow", 1, b"\x01\xfc" + b"\xff" * 4, 1, 2)
    bad("snappy_truncated_literal", 1, b"\x04\x0cA", 4, 1)

    bad("deflate_missing_header", 2, b"", 0, 1)
    bad("deflate_reserved_type", 2, b"\x07\xff", 1, 1)
    bad("deflate_bad_stored_complement", 2, b"\x01\x01\0\xff\xffQ", 1, 1)
    bad("deflate_truncated_stored", 2, b"\x01\x04\0\xfb\xff\x11", 4, 1, b"\x11")
    bad("deflate_stored_over_budget", 2, b"\x01\x01\0\xfe\xffQ", 0, 2)
    bad("deflate_trailing_byte", 2, raw_deflate(b"tail") + b"\xa7", 4, 2, b"tail")
    bad("deflate_truncated_eob", 2, b"\x03", 0, 1)

    w = Bits()
    w.lsb(3, 3)
    fixed_lit(w, 286)
    bad("deflate_reserved_length", 2, w.data(), 5, 1)
    for dist, error in ((30, 1), (0, 3)):
        w = Bits()
        w.lsb(3, 3)
        fixed_lit(w, 257)
        w.huff(dist, 5)
        bad(f"deflate_bad_distance_{dist}", 2, w.data(), 3, error)
    w, m = dynamic_header(257, 1, {0: 2, 1: 2, 16: 2, 18: 2})
    w.huff(*m[16])
    bad("deflate_repeat_without_predecessor", 2, w.data(), 1, 1)
    w, m = dynamic_header(257, 1, {0: 2, 1: 2, 16: 2, 18: 2})
    for _ in range(2):
        w.huff(*m[18])
        w.lsb(127, 7)
    bad("deflate_repeat_overflow", 2, w.data(), 1, 1)
    w, _ = dynamic_header(257, 1, {16: 1, 17: 1, 18: 1})
    bad("deflate_oversubscribed_meta", 2, w.data(), 0, 1)
    w, _ = dynamic_header(257, 1, {16: 1})
    bad("deflate_incomplete_meta", 2, w.data(), 0, 1)
    w, m = dynamic_header(257, 1, {0: 2, 1: 2, 16: 2, 18: 2})
    dynamic_zeros(w, m, 65)
    w.huff(*m[1])
    dynamic_zeros(w, m, 192)
    bad("deflate_dynamic_missing_eob", 2, w.data(), 1, 1)
    bad("reserved_codec_drain", 3, b"abcd", 4, 4)
    # A valid retry after all malformed cases detects leaked per-job state.
    good("after_all_errors_recovery", 2, sample, dynamic)
    return vectors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    vectors = fixtures()
    with args.output.open("w", encoding="ascii") as f:
        for v in vectors:
            f.write(f"{v.name} {v.codec} {v.error} {v.limit} "
                    f"{v.expected.hex() or '-'} {v.packed.hex() or '-'}\n")
    print(f"DE vectors: {len(vectors)} transactions, "
          f"{sum(len(v.packed) for v in vectors)} source bytes, "
          f"{sum(len(v.expected) for v in vectors)} checked output bytes")


if __name__ == "__main__":
    main()
