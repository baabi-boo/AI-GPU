#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build container tests from system compressors and checksums."""

import argparse
import ctypes as c
import ctypes.util
import gzip
from pathlib import Path
import random
import struct
import sys
import zlib


def le(value):
    return struct.pack("<I", value)


def flip(data, offset):
    position = offset % len(data)
    return data[:position] + bytes([data[position] ^ 1]) + data[position + 1:]


def snappy_checksum(data):
    crc = 0xFFFFFFFF
    for value in data:
        crc ^= value
        for bit in range(8):
            crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
    crc ^= 0xFFFFFFFF
    return le((((crc >> 15) | (crc << 17)) + 0xA282EAD8) & 0xFFFFFFFF)


def chunk(tag, data):
    return bytes([tag]) + len(data).to_bytes(3, "little") + data


IDENTIFIER = chunk(255, b"sNaPpY")


def snappy(libraries, data):
    output = bytearray(IDENTIFIER)
    output.extend(chunk(128, b"ignore"))
    for i, start in enumerate(range(0, len(data), 65536)):
        plain = data[start:start + 65536]
        if i % 2 == 0:
            packed = libraries.encode(1, plain)
            assert libraries.decode(1, packed, len(plain)) == plain
            output.extend(chunk(0, snappy_checksum(plain) + packed))
        else:
            output.extend(chunk(1, snappy_checksum(plain) + plain))
        output.extend(IDENTIFIER)
    output.extend(chunk(254, b""))
    return bytes(output)


def read_lz4(lib, data, expected):
    # Independently check custom block flags, block lengths and trailers
    # using the actual LZ4 Frame streaming decompressor.
    pointer = c.c_void_p
    size = c.c_size_t
    lib.LZ4F_createDecompressionContext.argtypes = [c.POINTER(pointer), c.c_uint]
    lib.LZ4F_createDecompressionContext.restype = size
    lib.LZ4F_freeDecompressionContext.argtypes = [pointer]
    lib.LZ4F_freeDecompressionContext.restype = size
    lib.LZ4F_decompress.argtypes = [
        pointer, pointer, c.POINTER(size), c.c_char_p, c.POINTER(size), pointer,
    ]
    lib.LZ4F_decompress.restype = size
    context = pointer()
    assert lib.LZ4F_createDecompressionContext(c.byref(context), 100) == 0
    try:
        dest = c.create_string_buffer(len(expected) + 1)
        used = size(len(data))
        made = size(len(dest))
        status = lib.LZ4F_decompress(context, dest, c.byref(made), data, c.byref(used), None)
        assert status == 0 and used.value == len(data) and made.value == len(expected)
        assert dest.raw[:made.value] == expected
    finally:
        lib.LZ4F_freeDecompressionContext(context)


def lz4(libraries, xxh, data, flags, code):
    descriptor = bytes([flags, code << 4])
    if flags & 8:
        descriptor += struct.pack("<Q", len(data))
    packed = bytearray(le(0x184D2204) + descriptor)
    packed.append((xxh(descriptor) >> 8) & 255)
    for i, start in enumerate(range(0, len(data), 65536)):
        plain = data[start:start + 65536]
        encoded = libraries.encode(0, plain)
        stored = len(encoded) >= len(plain) or i % 2 == 1
        payload = plain if stored else encoded
        packed.extend(le(len(payload) | (int(stored) << 31)))
        packed.extend(payload)
        if flags & 16:
            packed.extend(le(xxh(payload)))
    packed.extend(le(0))
    if flags & 4:
        packed.extend(le(xxh(data)))
    result = bytes(packed)
    read_lz4(libraries.lz, result, data)
    return result


def annotated_gzip(plain):
    payload = gzip.compress(plain, mtime=0)
    header = payload[:3] + bytes([31]) + payload[4:10]
    header += b"\x06\x00ab\x02\x00xyname.bin\0note\0"
    header += le(zlib.crc32(header))[:2]
    encoded = header + payload[10:]
    assert zlib.decompress(encoded, 31) == plain
    return encoded


def corpus(libraries, xxh):
    rng = random.Random(9041)
    records = []

    def add(name, codec, data, expected, error=0, limit=None):
        output = expected if error == 0 else b""
        records.append((name, codec, error, len(expected) if limit is None else limit, output, data))

    inputs = [
        b"", b"z", b"x" * 257, b"bin\0multibyte\xff\r\n" * 13,
        bytes(range(256)) * 17, rng.randbytes(4097),
        b"abcd" * 16384 + rng.randbytes(65536) + b"pair" * 2000,
    ]
    for i, plain in enumerate(inputs):
        encodings = [
            (3, annotated_gzip(plain)),
            (3, gzip.compress(plain, compresslevel=0, mtime=0)),
            (4, zlib.compress(plain, 1)),
            (4, zlib.compress(plain, 9)),
            (5, snappy(libraries, plain)),
            (6, lz4(libraries, xxh, plain, 0x7C, 4)),
            (6, lz4(libraries, xxh, plain, 0x60, 4 + i % 4)),
        ]
        for kind, (codec, data) in enumerate(encodings):
            key = f"framed_{i}_{kind}"
            add(key, codec, data, plain)
            add(key + "_small", codec, data, plain, 1, len(plain) + 1)
            add(key + "_short", codec, data[:-1], plain, 1)
            add(key + "_bad_magic", codec, flip(data, 0), plain, 1)
            add(key + "_extra", codec, data + b"!", plain, 1)
            if codec in {3, 4} or kind == 5:
                add(key + "_checksum", codec, flip(data, -8 if codec == 3 else -1), plain, 5)

    plain = inputs[2]
    frame = lz4(libraries, xxh, plain, 0x7C, 4)
    add("bad_lz4_header_checksum", 6, flip(frame, 14), plain, 5)
    add("bad_lz4_block_checksum", 6, flip(frame, -9), plain, 5)
    add("bad_lz4_block_size", 6, frame[:15] + le(65537) + frame[19:], plain, 1)
    add("bad_lz4_version", 6, frame[:4] + b"\xfc" + frame[5:], plain, 1)
    add("dependent_lz4", 6, frame[:4] + b"\x5c" + frame[5:], plain, 4)
    add("dictionary_lz4", 6, flip(frame, 4), plain, 4)
    add("two_lz4", 6, frame + frame, plain, 1)
    stream = snappy(libraries, plain)
    add("bad_snappy_checksum", 5, flip(stream, 24), plain, 5)
    add("bad_snappy_unknown", 5, IDENTIFIER + chunk(48, b""), plain, 4)
    add("bad_snappy_size", 5, IDENTIFIER + chunk(1, bytes(65541)), b"", 1, 65537)
    add("snappy_empty", 5, IDENTIFIER, b"")
    member = annotated_gzip(plain)
    add("bad_gzip_fhcrc", 3, flip(member, 18), plain, 5)
    add("two_gzip", 3, member + member, plain, 1)
    add("bad_gzip_flags", 3, member[:3] + b"\xff" + member[4:], plain, 1)
    add("bad_gzip_comment", 3, member[:27] + b"missing terminator", plain, 1)
    dictionary = zlib.compressobj(wbits=15, zdict=plain)
    add("zlib_dictionary", 4, dictionary.compress(plain) + dictionary.flush(), plain, 4)
    small = zlib.compressobj(wbits=12)
    add("zlib_small_window", 4, small.compress(plain) + small.flush(), plain, 4)
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "hw/dv/hbm_de"))
    from de_vectors import Libraries

    library = ctypes.util.find_library("xxhash")
    if not library:
        raise RuntimeError("the libxxhash runtime is required for independent LZ4 frame checks")
    function = c.CDLL(library).XXH32
    function.argtypes = [c.c_char_p, c.c_size_t, c.c_uint32]
    function.restype = c.c_uint32
    records = corpus(Libraries(), lambda payload: function(payload, len(payload), 0))
    with args.output.open("w", encoding="ascii") as output:
        for name, codec, error, size, expected, packed in records:
            output.write(f"{name} {codec} {error} {size} "
                         f"{expected.hex() or '-'} {packed.hex() or '-'}\n")
    print(f"frames: {len(records)} records")


if __name__ == "__main__":
    main()
