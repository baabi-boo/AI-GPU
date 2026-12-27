# SPDX-License-Identifier: Apache-2.0
"""The two-record DXARSLT1 wire protocol and its file-runner identities."""

from dataclasses import dataclass
import struct

from . import require
from .tiles import TILE_VALUES

HEADER = struct.Struct("<8sHHI")
RECORD = struct.Struct("<6BHIIQHH")
EPOCH = 0x15E09031
PREPARE = 0x1E2A0BEA


@dataclass(frozen=True)
class Identity:
    slot: int
    desc: int
    install: int
    write: int
    read: int
    close: int
    epoch: int
    prepare: int
    destination: int


# Each file-runner process restarts these same two identities.
FIRST = Identity(1, 0x72, 0, 0x9B, 0x87, 0, EPOCH, 0, 0x300)
SECOND = Identity(2, 0x24, 0xB5, 0x62, 0x55, 0xB5 ^ 0x3D, EPOCH + 1, PREPARE + 1, 0x340)


def decode_frame(data):
    require(len(data) == 200, "expected exactly 200 bytes on binary stdout")
    require(HEADER.unpack_from(data) == (b"DXARSLT1", 1, 2, 92), "invalid DXARSLT1 header")
    payloads = []
    for offset, identity in ((16, FIRST), (108, SECOND)):
        slot, desc, install, write, read, close, flags, epoch, prep, dst, size, reserved = (
            RECORD.unpack_from(data, offset))
        require((flags, size, reserved) == (0, 64, 0),
                f"invalid flags, size or reserved bits for slot {identity.slot}")
        require(Identity(slot, desc, install, write, read, close, epoch, prep, dst) == identity,
                f"unexpected result identity or order for slot {identity.slot}")
        payloads.append(TILE_VALUES.unpack_from(data, offset + RECORD.size))
    return tuple(payloads)


def check_codeword(encoded, data):
    require(len(encoded) == 72 and len(data) == 64, "invalid modeled beat size")
    for lane in range(8):
        word = int.from_bytes(encoded[9*lane:9*lane + 9], "little")
        syndrome = 0
        value = 0
        for bit in range(71, 0, -1):
            digit = (word >> (bit - 1)) & 1
            if digit:
                syndrome ^= bit
            if bit & (bit - 1):
                value = (value << 1) | digit
        require(not syndrome and word.bit_count() % 2 == 0, "unclean modeled SECDED beat")
        require(data[8*lane:8*lane + 8] == value.to_bytes(8, "little"),
                "modeled SECDED data differs from second result")
