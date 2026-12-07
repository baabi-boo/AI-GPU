#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Create independent AF4S reference frames and literal hostile-format cases."""

import argparse
from dataclasses import dataclass
from pathlib import Path
import random
import struct

MAX_BLOCKS = 1024
MAGIC = b"AF4S\x01\x00"
Block = tuple[int, tuple[int, ...]]


@dataclass(frozen=True)
class Fixture:
    name: str
    error: int
    input_bytes: int
    blocks: int
    payload: bytes
    expected: tuple[Block, ...]


def pack_nibbles(values):
    return bytes(values[i] | (values[i + 1] if i + 1 < len(values) else 0) << 4
                 for i in range(0, len(values), 2))


def pack_frame(blocks):
    packets = [MAGIC, struct.pack("<H", len(blocks))]
    for scale, weights in blocks:
        if len(weights) != 32 or any(not 0 <= value <= 15 for value in weights):
            raise ValueError("invalid reference MXFP4 bit pattern")
        positions = [i for i, value in enumerate(weights) if value != 0]
        if not positions:
            packets.append(bytes((2, scale)))
        elif len(positions) <= 22:
            mask = sum(1 << i for i in positions)
            packed = pack_nibbles([weights[i] for i in positions])
            packets.append(bytes((1, scale)) + mask.to_bytes(4, "little") + packed)
        else:
            packets.append(bytes((0, scale)) + pack_nibbles(weights))
    return b"".join(packets)


def scalar_reference(payload):
    """Independently interpret whole records; no cycle model or RTL registers."""
    if len(payload) < 8 or payload[:6] != MAGIC:
        raise ValueError("bad header")
    count = int.from_bytes(payload[6:8], "little")
    if not 1 <= count <= MAX_BLOCKS:
        raise ValueError("bad count")
    pos = 8
    blocks = []

    def take(size):
        nonlocal pos
        if pos + size > len(payload):
            raise ValueError("late EOF")
        result = payload[pos:pos + size]
        pos += size
        return result

    def unpack(data):
        return [part for byte in data for part in (byte & 15, byte >> 4)]

    for _ in range(count):
        mode, scale = take(2)
        weights = [0] * 32
        if mode == 0:
            weights = unpack(take(16))
        elif mode == 1:
            bitmap = int.from_bytes(take(4), "little")
            used = bitmap.bit_count()
            if not 1 <= used <= 22:
                raise ValueError("sparse count outside format")
            values = unpack(take((used + 1) // 2))
            if not all(values[:used]) or any(values[used:]):
                raise ValueError("bad sparse literal or odd padding")
            ranks = [((bitmap & ((1 << i) - 1)).bit_count()) for i in range(32)]
            weights = [values[ranks[i]] if bitmap & (1 << i) else 0 for i in range(32)]
        elif mode != 2:
            raise ValueError("bad mode")
        blocks.append((scale, tuple(weights)))
    if pos != len(payload):
        raise ValueError("trailing bytes")
    return tuple(blocks)


def build_fixtures():
    rng = random.Random(0x4634155)
    fixtures = []

    def good(name, blocks, known=None):
        blocks = tuple(blocks)
        payload = pack_frame(blocks)
        if known is not None and bytes.fromhex(known) != payload:
            raise ValueError(f"reference encoder disagrees with literal golden vector {name}")
        if scalar_reference(payload) != blocks:
            raise ValueError(f"independent scalar decoder disagrees on {name}")
        fixtures.append(Fixture(name, 0, len(payload), len(blocks), payload, blocks))

    def bad(name, err, blocks, payload, expected=(), size=None):
        if err != 3:
            try:
                scalar_reference(payload)
            except ValueError:
                pass
            else:
                # A fully legal frame can still disagree with the descriptor.
                if err != 2 or int.from_bytes(payload[6:8], "little") == blocks:
                    raise ValueError(f"malformed {name} not rejected by scalar reference")
        fixtures.append(Fixture(name, err, len(payload) if size is None else size, blocks,
                                payload, tuple(expected)))

    zero = (0x7f, (0,) * 32)
    dense = (0x80, tuple(range(16)) * 2)
    sparse = (0xff, tuple({0: 3, 13: 8, 31: 15}.get(i, 0) for i in range(32)))
    good("gold_zero", [zero], "4146345301000100027f")
    good("gold_raw_full_nibble_domain", [dense],
         "414634530100010000801032547698badcfe1032547698badcfe")
    good("gold_sparse_signed_zero", [sparse], "414634530100010001ff01200080830f")
    good("gold_mixed_modes", [dense, zero, sparse, dense])

    # Exercise all scale byte values without quantizing or discarding
    # negative-zero weight patterns in any record class.
    good("all_scales", [(scale, sparse[1] if scale % 2 else zero[1])
                        for scale in range(256)])
    good("all_single_present_positions", [
        (i, tuple(8 if j == i else 0 for j in range(32))) for i in range(32)
    ])
    good("sparse_thresholds", [
        (n, tuple((i % 15 + 1) if i < n else 0 for i in range(32)))
        for n in range(20, 26)
    ])
    good("max_blocks", [(i % 256, dense[1] if i % 97 == 0 else zero[1]) for i in range(MAX_BLOCKS)])
    for case in range(61):
        tile = []
        for _ in range(rng.randrange(1, 25)):
            values = [0] * 32
            for i in rng.sample(range(32), rng.randrange(33)):
                values[i] = rng.randrange(1, 16)
            tile.append((rng.randrange(256), tuple(values)))
        good(f"random_{case}", tile)

    one = MAGIC + b"\x01\x00"
    two = MAGIC + b"\x02\x00"
    bad("bad_magic", 1, 1, b"BF4S\x01\x00\x01\x00\x02\x7f")
    bad("bad_version", 1, 1, b"AF4S\x02\x00\x01\x00\x02\x7f")
    bad("bad_flags", 1, 1, b"AF4S\x01\x01\x01\x00\x02\x7f")
    bad("count_mismatch_zero", 2, 1, MAGIC + b"\x00\x00\x02\x7f")
    bad("count_mismatch_high", 2, 1, MAGIC + b"\xff\xff\x02\x7f")
    bad("count_mismatch_legal", 2, 2, one + b"\x00\x80" + bytes(16))
    bad("unknown_record_mode", 1, 1, one + b"\x03\x7f")
    bad("raw_truncated_before_payload_complete", 1, 1, one + b"\x00\x80" + bytes(15))
    bad("sparse_bitmap_truncated", 1, 1, one + b"\x01\x80\x01\x00\x08")
    bad("sparse_payload_truncated", 1, 1, one + b"\x01\x33\x1f\x00\x00\x00\x33\x43")
    bad("sparse_zero_bitmap", 1, 1, one + b"\x01\x33" + bytes(4))
    bad("sparse_bitmap_count_23", 1, 1, one + b"\x01\x33\xff\xff\x7f\x00")
    bad("sparse_zero_literal", 1, 1, one + b"\x01\x33\x01\x00\x00\x00\x00")
    bad("bad_sparse_odd_padding", 1, 1, one + b"\x01\x33\x01\x00\x00\x00\x83")
    bad("trailing_octets_are_not_second_frame", 2, 1, one + b"\x02\x7f" + MAGIC, [zero])
    bad("malformed_second_block_after_provisional_output", 1, 2, two + b"\x02\x7f\x03\x11", [zero])
    bad("missing_second_block", 1, 2, two + b"\x00\x80" + bytes(16), [(0x80, (0,) * 32)])
    bad("descriptor_too_short", 3, 1, one + b"\x02")
    bad("descriptor_too_long", 3, 1, one + b"\x02\x7f" + bytes(17))
    bad("descriptor_input_uint32_max", 3, 1, one + b"\x02\x7f", size=0xffffffff)
    bad("descriptor_zero_blocks", 3, 0, one + b"\x02\x7f")
    large_hint = MAGIC + struct.pack("<H", MAX_BLOCKS + 1) + b"\x02\x7f"
    bad("descriptor_above_max_blocks", 3, MAX_BLOCKS + 1, large_hint, size=8 + 2 * (MAX_BLOCKS + 1))
    bad("descriptor_max_uint16_blocks", 3, 65535, large_hint, size=8 + 2 * 65535)
    good("recover_after_all_rejections", [sparse, zero, dense])
    return fixtures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    fixtures = build_fixtures()
    with args.output.open("w", encoding="ascii") as f:
        for case in fixtures:
            expected = b"".join(bytes([scale]) + pack_nibbles(weights) for scale, weights in case.expected)
            f.write(f"{case.name} {case.error} {case.input_bytes} {case.blocks} "
                    f"{case.payload.hex() or '-'} {expected.hex() or '-'}\n")
    print(f"AF4S vector jobs={len(fixtures)} expected_blocks={sum(len(c.expected) for c in fixtures)}")


if __name__ == "__main__":
    main()
