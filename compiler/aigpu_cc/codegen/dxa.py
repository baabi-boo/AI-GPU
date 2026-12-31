# SPDX-License-Identifier: Apache-2.0
"""Isolated command adapter for trusted builds of the DXA INT8 GEMM client."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time

from ..ir import InvalidIR
from ..ir.codec import decode_json
from .panels import Panels
from .tiles import DXAPolicy


class DeviceError(RuntimeError):
    """A submitted command failed or produced inconsistent data."""


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _require(condition, message: str):
    if not condition:
        raise DeviceError(message)


def _regular(path: Path, limit: int):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, f"invalid file {path.name}")
    return info


def _file_digest(path: Path, limit: int) -> str:
    _regular(path, limit)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read(path: Path, limit: int) -> bytes:
    _regular(path, limit)
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _require(len(data) <= limit, f"{path.name} exceeds size limit")
    return data


@dataclass(frozen=True, slots=True)
class Identity:
    client_sha256: str
    model_sha256: str
    build_receipt_sha256: str


@dataclass(frozen=True, slots=True)
class DXAClient:
    client: Path
    model: Path

    def __post_init__(self):
        for name in ("client", "model"):
            path = Path(getattr(self, name)).absolute()
            if path != path.resolve():
                raise InvalidIR(f"{name}: provide an unambiguous path without symlinks")
            object.__setattr__(self, name, path)
        if self.client.name != "dxa-int8-gemm" or self.model.name != "dxa-cold-kpair-sim":
            raise InvalidIR("provide dxa-int8-gemm and its dxa-cold-kpair-sim model")

    def identify(self) -> Identity:
        if os.path.lexists(self.model.parent / "build-failure.json"):
            raise DeviceError("model build has a failure marker")
        if not os.access(self.client, os.X_OK) or not os.access(self.model, os.X_OK):
            raise DeviceError("client and model must be executable")
        receipt = self.model.parent / "build-receipt.json"
        return Identity(
            _file_digest(self.client, 4 << 20),
            _file_digest(self.model, 1 << 30),
            _file_digest(receipt, 4 << 20),
        )


@dataclass(frozen=True, slots=True)
class Call:
    directory: str
    instance: int
    row: int
    depth: int
    col: int
    shape: tuple[int, int, int]
    pairs: int
    cycles: int
    reads: int
    writes: int
    submitted_bytes: int
    report_sha256: str
    result_sha256: str


def _exact(record: dict, **expected):
    _require(type(record) is dict, "missing receipt object")
    for key, value in expected.items():
        actual = record.get(key)
        _require(key in record and type(actual) is type(value) and actual == value,
                 f"DXA receipt field {key!r} does not match the submitted command")


def _counter(record: dict, key: str, *, positive=False) -> int:
    value = record.get(key)
    _require(type(value) is int and int(positive) <= value < (1 << 64),
             f"invalid DXA receipt counter {key!r}")
    return value


def _verify_slot(slot: dict, pair: Panels, index: int, encoding: str) -> int:
    """Reconstruct the two 64-byte input rows from the submitted dense panels."""
    shape = pair.launch.shape
    padding = index >= shape.tiles
    image = bytearray(128)
    if padding:
        m = k = n = 0
        _exact(slot, origin=None)
    else:
        _, reductions, columns = shape.grid
        block, segment = divmod(index, reductions)
        y, x = divmod(block, columns)
        row, col, depth = 4 * y, 4 * x, 16 * segment
        m = min(4, shape.m - row)
        n = min(4, shape.n - col)
        k = min(16, shape.k - depth)
        _require(type(slot) is dict, "invalid DXA slot")
        _exact(slot.get("origin"), row=row, col=col, depth=depth)
        for start in range(0, k, 8):
            base = 8 * start
            count = min(8, k - start)
            for i in range(m):
                src = (row + i) * shape.k + depth + start
                pos = base + 8 * i
                image[pos:pos + count] = pair.left[src:src + count]
            for j in range(n):
                src = (depth + start) * shape.n + col + j
                pos = base + 32 + 8 * j
                image[pos:pos + count] = pair.right[src:src + count * shape.n:shape.n]
    _exact(slot, padding=padding, useful_ops=2 * m * k * n, input_sha256=_digest(image),
           source_begin=0x240 if index % 2 else 0x25f)
    _exact(slot.get("logical"), m=m, k=k, n=n)
    size = _counter(slot, "gzip_bytes", positive=True)
    _require(size <= 161 and (encoding != "stored" or size == 151),
             "invalid compressed member size")
    return size


def verify_receipt(raw: bytes, result: bytes, pair: Panels, policy: DXAPolicy,
                   identity: Identity, directory: str) -> Call:
    shape = pair.launch.shape
    try:
        record = decode_json(raw)
    except InvalidIR as exc:
        raise DeviceError(f"malformed DXA receipt: {exc}") from exc
    _require(len(result) == 4 * shape.m * shape.n, "incorrect DXA result length")
    _exact(record, format="dxa-int8-gemm-v1", outcome="complete", partial=False,
           encoding=policy.encoding, output_bytes=len(result), output_sha256=_digest(result),
           seed=None, first_mismatch=None)
    _exact(record.get("shape"), m=shape.m, k=shape.k, n=shape.n)
    _exact(record.get("operands"), a_sha256=_digest(pair.left), b_sha256=_digest(pair.right),
           a_bytes=len(pair.left), b_bytes=len(pair.right))
    _exact(record.get("tool"), sha256=identity.client_sha256)
    _exact(record.get("model"), elf_sha256=identity.model_sha256,
           build_receipt_sha256=identity.build_receipt_sha256, profile="aigpu-b2-tile", xlen=64)
    padding = 1024 * shape.pairs - shape.operations
    _exact(record.get("plan"), useful_tiles=shape.tiles, padding_tiles=shape.tiles % 2,
           pairs=shape.pairs, useful_ops=shape.operations, padding_ops=padding)
    observed = record.get("observed")
    _exact(observed, starts=shape.pairs, confirmed_resets=shape.pairs, complete_pairs=shape.pairs,
           checked_tiles=shape.tiles, checked_padding_tiles=shape.tiles % 2, read_errors=0,
           useful_ops=shape.operations, padding_ops=padding, decoded_bytes=shape.pairs * 256)
    runs = record.get("runs")
    _require(type(runs) is list and len(runs) == shape.pairs, "incorrect DXA launch count")
    totals = {"cycles": 0, "phy_reads": 0, "phy_writes": 0}
    submitted_bytes = 0
    for i, run in enumerate(runs):
        _exact(run, pair=i + 1, outcome="complete", exit_code=0, stdout_bytes=200)
        events = run.get("events")
        _require(type(events) is dict and type(events.get("SIM")) is dict, "missing model counters")
        for key in totals:
            totals[key] += _counter(events["SIM"], key, positive=True)
        slots = run.get("slots")
        _require(type(slots) is list and len(slots) == 2, "invalid pair slots")
        for j, slot in enumerate(slots):
            submitted_bytes += _verify_slot(slot, pair, 2 * i + j, policy.encoding)
    _exact(observed, submitted_bytes=submitted_bytes, **totals)
    launch = pair.launch
    return Call(directory, launch.instance, launch.row, launch.depth, launch.col,
                (shape.m, shape.k, shape.n), shape.pairs, totals["cycles"],
                totals["phy_reads"], totals["phy_writes"], submitted_bytes,
                _digest(raw), _digest(result))


def _wait_client(argv: list[str], directory: Path, timeout: float) -> int:
    _require(signal.getsignal(signal.SIGCHLD) == signal.SIG_DFL,
             "client requires default SIGCHLD disposition")
    _require(math.isfinite(timeout) and timeout > 0, "DXA launch deadline exhausted")
    with (directory / "client.log").open("xb") as log:
        process = subprocess.Popen(
            argv, cwd=directory, env={"LC_ALL": "C", "PATH": os.defpath},
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            return process.wait(timeout=timeout)
        finally:
            if process.returncode is None:
                # Let the client terminate and reap its separately supervised model.
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class Invocation:
    """One serial graph invocation. Keep raw inputs, receipts and logs in a fresh tree."""

    def __init__(self, client: DXAClient, policy: DXAPolicy, directory: Path, *,
                 deadline: float, retain_traces: bool = False):
        self.client = client
        self.policy = policy
        self.directory = directory
        self.deadline = deadline
        self.retain_traces = retain_traces
        self.calls: list[Call] = []
        self.pairs = 0
        self.identity = client.identify()

    def __call__(self, pair: Panels) -> bytes:
        shape = pair.launch.shape
        shape.validate_call(self.policy)
        if self.pairs + shape.pairs > self.policy.max_pairs or len(self.calls) >= self.policy.max_calls:
            raise DeviceError("invocation exceeded compiled DXA call budget")
        number = len(self.calls) + 1
        directory = self.directory / f"call-{number:05d}"
        directory.mkdir(mode=0o700)
        for name, data in (("A.i8", pair.left), ("B.i8", pair.right)):
            with (directory / name).open("xb") as stream:
                stream.write(data)
        argv = [
            sys.executable, "-I", "-S", "-B", str(self.client.client),
            "--model", str(self.client.model), "--encoding", self.policy.encoding,
            "--m", str(shape.m), "--k", str(shape.k), "--n", str(shape.n),
            "--a", "A.i8", "--b", "B.i8", "--out", "C.i32le", "--report", "receipt.json",
        ]
        if self.retain_traces:
            argv += ["--trace-dir", "trace"]
        try:
            status = _wait_client(argv, directory, min(660, self.deadline - time.monotonic()))
            if status != 0:
                raise DeviceError(f"client exited {status}")
            result = _read(directory / "C.i32le", 4 * shape.m * shape.n)
            report = _read(directory / "receipt.json", 64 << 20)
            call = verify_receipt(report, result, pair, self.policy, self.identity, directory.name)
        except (DeviceError, OSError, subprocess.SubprocessError) as exc:
            raise DeviceError(f"DXA call {number} failed ({directory}): {exc}") from exc
        self.calls.append(call)
        self.pairs += call.pairs
        return result

    def finish(self, calls: int, pairs: int):
        _require(len(self.calls) == calls and self.pairs == pairs, "compiled command counts disagree")
        _require(time.monotonic() <= self.deadline, "DXA graph deadline exceeded")
        _require(self.client.identify() == self.identity, "DXA build inputs changed during execution")
