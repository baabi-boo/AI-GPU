# SPDX-License-Identifier: Apache-2.0
"""Inspect a single retained file-runner exchange without a matrix job report."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat
import struct

from sw.tools.dxa_int8_gemm.dxa_gemm.monitor import check_events
from sw.tools.dxa_int8_gemm.dxa_gemm.wire import decode_frame

from .deflate import Member, inspect
from .dxa import stages
from .dxa_job import Instrumentation
from .dxa_schedule import timeline
from .profile import Capture, Measures
from .records import ProfileError, check, digest, json_bytes, same

PROFILES = {
    "host": Instrumentation(False, False, False, False),
    "retire": Instrumentation(True, False, False, False),
    "windows": Instrumentation(True, True, False, False),
    "read-failure": Instrumentation(True, True, True, False),
    "error-revoke": Instrumentation(True, True, True, True),
}


@dataclass(frozen=True)
class Product:
    row: int
    column: int
    terms: tuple[int, ...]

    @property
    def result(self) -> int:
        return sum(self.terms)

    @property
    def absolute(self) -> int:
        return sum(abs(term) for term in self.terms)

    @property
    def cancelled(self) -> int:
        return self.absolute - abs(self.result)


@dataclass(frozen=True)
class TileData:
    rows: tuple[tuple[int, ...], ...]
    columns: tuple[tuple[int, ...], ...]
    products: tuple[Product, ...]

    @classmethod
    def decode(cls, image: bytes) -> TileData:
        same(len(image), 128, "packed image length")
        values = struct.unpack("<128b", image)

        def vector(index: int) -> tuple[int, ...]:
            offset = index * 8
            return values[offset:offset + 8] + values[offset + 64:offset + 72]

        rows = tuple(vector(i) for i in range(4))
        columns = tuple(vector(i + 4) for i in range(4))
        cells = []
        for i, row in enumerate(rows):
            for j, column in enumerate(columns):
                terms = tuple(a * b for a, b in zip(row, column, strict=True))
                cells.append(Product(i, j, terms))
        return cls(rows, columns, tuple(cells))

    def verify(self, values: tuple, ordinal: int) -> None:
        same(len(values), len(self.products), "result count")
        for product, value in zip(self.products, values, strict=True):
            if product.result != value:
                raise ProfileError(f"slot {ordinal} cell [{product.row},{product.column}] "
                                   f"expected {product.result}, received {value}, terms {product.terms}")


def _read(directory: int, name: str, maximum: int) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        before = os.fstat(fd)
        check(stat.S_ISREG(before.st_mode) and before.st_size <= maximum, f"invalid stream file {name}")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(maximum + 1)
        after = os.fstat(fd)
        check(len(data) == before.st_size and before.st_mtime_ns == after.st_mtime_ns
              and before.st_ctime_ns == after.st_ctime_ns, f"stream changed while reading {name}")
        return data
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Stream:
    members: tuple[bytes, bytes]
    stdout: bytes
    stderr: bytes

    @classmethod
    def load(cls, folder: Path) -> Stream:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            first = _read(fd, "first.gz", 161)
            second = _read(fd, "second.gz", 161)
            stdout = _read(fd, "stdout.bin", 200)
            stderr = _read(fd, "stderr.log", 65536)
        finally:
            os.close(fd)
        return cls((first, second), stdout, stderr)

    @property
    def identity(self) -> dict:
        return dict(first_sha256=digest(self.members[0]), second_sha256=digest(self.members[1]),
                    stdout_sha256=digest(self.stdout), stderr_sha256=digest(self.stderr))


@dataclass(frozen=True)
class Exchange:
    raw: Stream
    decoded: tuple[Member, Member]
    tiles: tuple[TileData, TileData]
    events: dict[str, dict]
    failed: bool
    profile: str

    @property
    def cycles(self) -> int:
        return self.events["SIM"]["cycles"]

    @property
    def second_size(self) -> int:
        return len(self.raw.members[1])

    @classmethod
    def parse(cls, raw: Stream, profile: str) -> Exchange:
        check(profile in PROFILES, "unknown stream instrumentation profile")
        check(len(raw.members) == 2, "two source members are required")
        first, second = (inspect(member) for member in raw.members)
        tiles = TileData.decode(first.image), TileData.decode(second.image)
        failed = not raw.stdout
        try:
            if not failed:
                for i, values in enumerate(decode_frame(raw.stdout)):
                    tiles[i].verify(values, i + 1)
            payload = None if failed else raw.stdout[136:]
            events = check_events(raw.stderr, PROFILES[profile], raw.members, second.image, payload, failed)
            if failed:
                diagnostic = bytes.fromhex(events["SECOND_WRITEBACK"]["tile"])
                tiles[1].verify(struct.unpack("<16i", diagnostic), 2)
        except (KeyError, TypeError, ValueError, IndexError, struct.error) as error:
            raise ProfileError(f"invalid paired streams: {error}") from error
        return cls(raw, (first, second), tiles, events, failed, profile)


def _compression(metrics: Measures, key: str, member: Member, size: int) -> None:
    group = key.capitalize() + " compression"
    refs = member.references
    metrics.add(key + ".bytes", size, "B", group, "Size of the complete gzip member")
    metrics.add(key + ".blocks", len(member.blocks), "blocks", group, "DEFLATE blocks in the member")
    metrics.add(key + ".literals", sum(b.literal_bytes for b in member.blocks), "B", group,
                "Stored and literal output bytes")
    metrics.add(key + ".copy_bytes", sum(c.length for c in refs), "B", group,
                "Bytes expanded from dictionary references")
    metrics.add(key + ".copies", len(refs), "references", group, "Length and distance codes")
    metrics.add(key + ".overlap", sum(c.overlap for c in refs), "B", group,
                "Output bytes copied from data produced within the same match")
    metrics.add(key + ".literal_bits", member.literal_bits, "bits", group, "Stored and literal bits")
    metrics.add(key + ".copy_bits", member.copy_bits, "bits", group, "Match codes including extra bits")
    metrics.add(key + ".framing_bits", member.framing_bits, "bits", group,
                "Headers, length fields, end symbols, alignment and trailer")
    metrics.ratio(key + ".compression", len(member.image), size, "×", group,
                  "Decoded bytes divided by submitted bytes")
    metrics.distribution(key + ".distance", (c.distance for c in refs), "B", group, "copy distance")
    metrics.distribution(key + ".length", (c.length for c in refs), "B", group, "copy length")
    for index, block in enumerate(member.blocks):
        metrics.add(f"{key}.block{index}_bits", block.end_bit - block.first_bit, "bits", group,
                    f"{block.kind} block at compressed bit {block.first_bit}")
        metrics.add(f"{key}.block{index}_bytes", block.end_byte - block.start_byte, "B", group,
                    f"Decoded bytes in {block.kind} block {index}")


def _arithmetic(metrics: Measures, name: str, tile: TileData, checked: bool) -> None:
    group = name.capitalize() + " packed arithmetic"
    for key, vectors in (("a", tile.rows), ("b", tile.columns)):
        values = [x for vector in vectors for x in vector]
        metrics.add(f"{name}.{key}_zero", values.count(0), "B", group,
                    f"Zero bytes in packed operand {key.upper()}, including any padding")
        metrics.add(f"{name}.{key}_unique_vectors", len(set(vectors)), "vectors", group,
                    f"Distinct 16-byte operand {key.upper()} vectors")
        metrics.add(f"{name}.{key}_min", min(values), "INT8", group, "Minimum signed operand")
        metrics.add(f"{name}.{key}_max", max(values), "INT8", group, "Maximum signed operand")
    products = tile.products
    nonzero = sum(v != 0 for product in products for v in product.terms)
    absolute = sum(product.absolute for product in products)
    cancelled = sum(product.cancelled for product in products)
    metrics.add(name + ".nonzero_products", nonzero, "products", group, "Nonzero scalar multiply terms")
    metrics.add(name + ".zero_products", 256 - nonzero, "products", group, "Zero scalar multiply terms")
    metrics.add(name + ".zero_cells", sum(p.result == 0 for p in products), "cells", group,
                "Zero results of packed dot products")
    metrics.ratio(name + ".cancellation", cancelled, absolute, "%", group,
                  "Magnitude lost to opposite-signed terms relative to sum of term magnitudes", scale=100)
    metrics.add(name + ".peak_magnitude", max(abs(p.result) for p in products), "INT32", group,
                "Largest magnitude of a packed dot product")
    metrics.add(name + ".checked_cells", 16 if checked else 0, "cells", group,
                "Cells compared with a frame or diagnostic write")


def capture(exchange: Exchange) -> Capture:
    m = Measures()
    events = exchange.events
    summary = events["SIM"]
    members = exchange.raw.members
    submitted = sum(map(len, members))
    output_bytes = len(exchange.raw.stdout)
    label = "device_failure" if exchange.failed else "complete"
    m.add("cycles", exchange.cycles, "cycles", "Exchange", "Reset-local cycles reported in the diagnostic")
    m.add("submitted", submitted, "B", "Exchange", "Combined member bytes")
    m.add("frame_bytes", output_bytes, "B", "Exchange", "Bytes returned through binary stdout")
    m.ratio("compression", 256, submitted, "×", "Exchange", "Combined decoded bytes per compressed byte")
    m.add("commands", summary["commands"], "commands", "Exchange", "Command count including setup")
    m.add("phy_reads", summary["phy_reads"], "beats", "Exchange", "All reads including boot and verification")
    m.add("phy_writes", summary["phy_writes"], "beats", "Exchange", "All writes including setup")
    m.add("physical_traffic", summary["phy_paid"] * 72, "B", "Exchange",
          "Nominal transfers including protection bytes")
    for i, name in enumerate(("first", "second")):
        _compression(m, name, exchange.decoded[i], len(members[i]))
        _arithmetic(m, name, exchange.tiles[i], checked=i == 1 or not exchange.failed)
    track = timeline(exchange, "File exchange", {
        "outcome": label,
        "profile": exchange.profile,
        "submitted_bytes": submitted,
    })
    stages((track,), m)
    identity = exchange.raw.identity
    attributes = dict(**identity, instrumentation=exchange.profile,
                      first_layout="+".join(exchange.decoded[0].layout),
                      second_layout="+".join(exchange.decoded[1].layout))
    notes = [
        "Direct stream inspection checks recorded bytes only. No client, build receipt or model identity is inferred.",
        "Each member is interpreted as a full packed tile. Logical shape, padding and useful operation count are unknown.",
    ]
    if exchange.failed:
        notes.append("No host frame was returned. Only the second diagnostic write was checked against packed arithmetic.")
    if PROFILES[exchange.profile].windows:
        notes.append("The final two load markers are earliest possible times. Other loads are inferred from reissue.")
    return Capture("dxa-stream", "INT8 file exchange", digest(json_bytes(identity)),
                   "Single retained cold-pair exchange, independent of matrix job reports",
                   label, attributes, m.finish(), (track,), tuple(notes))
