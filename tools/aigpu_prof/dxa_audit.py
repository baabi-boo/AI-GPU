# SPDX-License-Identifier: Apache-2.0
"""Bind profiler samples to retained pair streams, packed operands and signed outputs."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat

from sw.tools.dxa_int8_gemm.dxa_gemm.monitor import check_events
from sw.tools.dxa_int8_gemm.dxa_gemm.reference import check_dense, check_tile
from sw.tools.dxa_int8_gemm.dxa_gemm.tiles import Reduction, TILE_VALUES
from sw.tools.dxa_int8_gemm.dxa_gemm.wire import decode_frame

from .deflate import inspect
from .dxa_job import Job, Launch, Slot
from .records import ProfileError, check, digest, read_bytes, same


@dataclass(frozen=True)
class Audit:
    members: int
    decoded_bytes: int
    frame_cells: int
    diagnostic_cells: int
    unique_a_bytes: int
    unique_b_bytes: int
    output_cells: int
    published_checked: bool


def _read(directory: int, name: str, size: int, sha256: str) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode) and info.st_size == size, f"wrong type or size for {name}")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(size + 1)
        check(len(data) == size and digest(data) == sha256, f"changed capture: {name}")
        return data
    finally:
        os.close(fd)


def _inflate(slot: Slot, member: bytes) -> bytes:
    info = inspect(member)
    same(int(info.layout[0] == "fixed"), slot.deflate_type, "initial DEFLATE block")
    if slot.tail_blocks:
        same(info.layout, slot.tail_blocks, "tail layout")
    else:
        check(len(info.layout) == 1, "unexpected nonfinal initial block")
    check(digest(info.image) == slot.image_sha256, "decoded tile differs from input digest")
    return info.image


class _Operand:
    def __init__(self, name: str, size: int, sha256: str):
        self.name = name
        self.data = bytearray(size)
        self.seen = bytearray(size)
        self.sha256 = sha256

    def put(self, index: int, value: int) -> None:
        if self.seen[index] and self.data[index] != value:
            raise ProfileError(f"contradictory copies of {self.name} byte {index}")
        self.seen[index] = 1
        self.data[index] = value

    def check_hash(self, require_complete: bool) -> int:
        total = sum(self.seen)
        if total == len(self.seen):
            same(digest(self.data), self.sha256, f"reconstructed operand {self.name}")
        else:
            check(not require_complete, f"missing operand {self.name} bytes")
        return total


def _unpack(job: Job, slot: Slot, image: bytes, a: _Operand, b: _Operand) -> None:
    tile = slot.tile
    if tile is None:
        check(not any(image), "dummy tile carries nonzero bytes")
        return
    for offset, value in enumerate(image):
        segment, column = divmod(offset, 64)
        vector, lane = divmod(column, 8)
        local_k = segment * 8 + lane
        k = tile.depth + local_k
        if vector < 4 and vector < slot.rows and local_k < slot.depth:
            a.put((tile.row + vector) * job.shape.k + k, value)
        elif 4 <= vector < 4 + slot.columns and local_k < slot.depth:
            b.put(k * job.shape.n + tile.col + vector - 4, value)
        else:
            check(value == 0, f"nonzero edge padding at input offset {offset}")


def _check_pair(directory: int, job: Job, launch: Launch, a: _Operand, b: _Operand,
                reduction: Reduction) -> None:
    members = tuple(_read(directory, name, slot.size, slot.gzip_sha256)
                    for name, slot in zip(("first.gz", "second.gz"), launch.slots, strict=True))
    images = tuple(_inflate(slot, member) for slot, member in zip(launch.slots, members, strict=True))
    for slot, image in zip(launch.slots, images, strict=True):
        _unpack(job, slot, image, a, b)
    stdout = _read(directory, "stdout.bin", launch.received, launch.stdout_sha256)
    stderr = _read(directory, "stderr.log", launch.stderr_size, launch.stderr_sha256)
    payload = None if launch.failed else stdout[136:]
    events = check_events(stderr, job.flags, members, images[1], payload, launch.failed)
    same(launch.events, events, "diagnostics")
    if launch.failed:
        raw = bytes.fromhex(events["SECOND_WRITEBACK"]["tile"])
        same(digest(raw), launch.audit_sha256, "failed write audit")
        check_tile(job.shape, a.data, b.data, launch.slots[1].tile, TILE_VALUES.unpack(raw))
        return
    for slot, values in zip(launch.slots, decode_frame(stdout), strict=True):
        same(digest(TILE_VALUES.pack(*values)), slot.payload_sha256, "result payload")
        check_tile(job.shape, a.data, b.data, slot.tile, values)
        reduction.add(slot.tile, values)


def check_output(job: Job, output: Path) -> None:
    check(not job.failed, "a failed job cannot authenticate any output file")
    size = 4 * job.shape.m * job.shape.n
    data = read_bytes(output, size)
    check(len(data) == size and digest(data) == job.output_sha256, "published result differs from report")


def audit(job: Job, traces: Path, output: Path | None = None) -> Audit:
    """Replay only the observed prefix. A failed write can never enter the reduction."""
    if output is not None:
        check_output(job, output)
    a = _Operand("A", job.shape.m * job.shape.k, job.a_sha256)
    b = _Operand("B", job.shape.k * job.shape.n, job.b_sha256)
    reduction = Reduction(job.shape)
    mode = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    root = os.open(traces, mode)
    try:
        for launch in job.launches:
            pair_name = f"pair-{launch.number:04d}"
            try:
                pair = os.open(pair_name, mode, dir_fd=root)
                try:
                    _check_pair(pair, job, launch, a, b, reduction)
                finally:
                    os.close(pair)
            except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
                raise ProfileError(f"{pair_name}: {error}") from error
    finally:
        os.close(root)
    a_bytes = a.check_hash(not job.failed)
    b_bytes = b.check_hash(not job.failed)
    output_cells = 0
    if not job.failed:
        result = reduction.finish()
        check_dense(job.shape, a.data, b.data, result)
        same(digest(result), job.output_sha256, "reconstructed result")
        output_cells = len(result) // 4
    return Audit(2 * len(job.launches), 256 * len(job.launches),
                 32 * len(job.accepted), 16 if job.failed else 0,
                 a_bytes, b_bytes, output_cells, output is not None)
