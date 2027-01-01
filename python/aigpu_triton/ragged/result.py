# SPDX-License-Identifier: Apache-2.0
"""Tile evidence and transactional assembly back into compressed row order."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Mapping

import numpy as np

from aigpu_cc import Tensor
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.tensor import storage_dtype
from aigpu_cc.rv64.build import sha256

from ..contracts import require
from ..tuning import Rows
from .operations import Kind
from .program import Call, Program, _finite, _raw
from .search import Decision


@dataclass(frozen=True, slots=True)
class NativeRun:
    module_sha256: str
    run_sha256: str
    cache_hit: bool
    instructions: int
    max_core_cycles: int
    compared: bool

    @classmethod
    def of(cls, report, *, tuned=False):
        executable = report.executable
        metrics = report.result.metrics
        return cls(executable.module.digest(), report.result.digest(), executable.cache_hit,
                   sum(b.instructions for b in metrics.batches),
                   max(core.mcycle for core in metrics.batches[-1].cumulative), tuned or bool(report.comparisons))


@dataclass(frozen=True, slots=True)
class Receipt:
    ordinal: int
    specialization: str
    graph_sha256: str
    plan_sha256: str | None
    rows: Rows | None
    native: NativeRun | None

    def describe(self):
        return {
            "tile": self.ordinal, "specialization": self.specialization,
            "graph_sha256": self.graph_sha256, "plan_sha256": self.plan_sha256,
            "cooperative": None if self.rows is None else self.rows.describe(),
            "native": None if self.native is None else asdict(self.native),
        }


@dataclass(frozen=True, slots=True, eq=False)
class Result:
    """Immutable live outputs. Padding never appears in a compressed sample buffer."""

    program: Program
    call_sha256: str
    target: str
    outputs: Mapping[str, Tensor]
    receipts: tuple[Receipt, ...]
    decisions: tuple[Decision, ...] = ()

    def __post_init__(self):
        require(type(self.program) is Program and isinstance(self.outputs, Mapping),
                "expected a program and named compressed outputs")
        require(self.target in ("reference", "scheduled", "simx-rv64", "tuned-simx-rv64"),
                "unknown ragged execution target")
        actual = dict(self.outputs)
        expected = self.program.outputs
        require(set(actual) == set(expected), "wrong ragged result names")
        for name, spec in expected.items():
            value = actual[name]
            require(type(value) is Tensor and value.type == spec, f"wrong result type for {name}")
        object.__setattr__(self, "outputs", MappingProxyType(actual))
        receipts = tuple(self.receipts)
        decisions = tuple(self.decisions)
        tiles = self.program.layout.tiles
        require(len(tiles) == len(receipts), "missing tile receipt")
        for i, r in enumerate(receipts):
            require(type(r) is Receipt and r.ordinal == i, "out-of-order tile receipt")
            require((r.native is not None) == self.target.endswith("simx-rv64"),
                    "inconsistent native execution evidence")
            require((r.plan_sha256 is None) == (self.target == "reference"),
                    "missing device schedule evidence")
        shapes = self.program.layout.signatures if self.target == "tuned-simx-rv64" else ()
        require(tuple(d.geometry for d in decisions) == shapes, "inconsistent measurement groups")
        object.__setattr__(self, "receipts", receipts)
        object.__setattr__(self, "decisions", decisions)

    def row(self, name: str, index: int):
        """Return a read-only view for one original row, omitting all sample padding."""
        window = self.program.shape.row(index)
        require(name in self.outputs, f"unknown output port {name}")
        port = next(p for p in self.program.signature.outputs if p.name == name)
        values = self.outputs[name].array()
        return values[window] if port.sample else values[index]

    @property
    def instructions(self):
        if self.receipts[0].native is None:
            return None
        return sum(r.native.instructions for r in self.receipts)

    @property
    def peak_tile_cycles(self):
        if self.receipts[0].native is None:
            return None
        return max(r.native.max_core_cycles for r in self.receipts)

    def describe(self):
        return {
            "format": "aigpu.ragged.result.v1",
            "target": self.target,
            "program_sha256": self.program.digest(),
            "call_sha256": self.call_sha256,
            "output_sha256": {k: t.digest() for k, t in self.outputs.items()},
            "decisions": [asdict(d) for d in self.decisions],
            "receipts": [r.describe() for r in self.receipts],
            "application_instructions": self.instructions,
            "max_tile_core_cycles": self.peak_tile_cycles,
        }

    def digest(self):
        return sha256(encode_json(self.describe()))


def _numbers(n, selected):
    require(0 <= selected < n if n else selected == -1, "index outside the original row")


def _ticket_witness(call, row, length, values, i):
    """Check interval membership against the original row, including zero masses."""
    selected = int(values["selected"][i])
    start = int(values["starts"][i])
    stop = int(values["stops"][i])
    total = int(values["totals"][i])
    ticket = int(_raw(call.inputs["tickets"])[row])
    if ticket < 0:
        require((selected, start, stop, total) == (-1, 0, 0, 0), "invalid empty ticket result")
        return
    require(0 <= selected < length and 0 <= start <= ticket < stop <= total,
            "ticket outside its reported interval")
    masses = _raw(call.inputs["data"])[call.program.shape.row(row)]
    require(int(masses[:selected].sum(dtype=np.int64)) == start
            and int(masses[selected]) == stop-start and int(masses.sum(dtype=np.int64)) == total,
            "ticket interval differs from the submitted distribution")


def _check_indices(call, tile, values):
    op = call.program.operation
    if op.kind not in (Kind.MOMENTS, Kind.INVERSE_CDF, Kind.RANKING):
        return
    for i, row in enumerate(tile.rows):
        n = call.program.shape.lengths[row]
        if op.kind is Kind.MOMENTS:
            for key in ("imin", "imax"):
                _numbers(n, int(values[key][i]))
        elif op.kind is Kind.INVERSE_CDF:
            _ticket_witness(call, row, n, values, i)
        else:
            k = min(n, op.k)
            ids = values["ids"][i]
            require(np.all(ids[:k] >= 0) and np.all(ids[:k] < n) and len(np.unique(ids[:k])) == k,
                    "invalid or repeated selection")
            require(np.all(ids[k:] == -1) and np.all(values["scores"][i, k:] == 0),
                    "ranking returned invalid padding")


def _allocate(program):
    return {name: np.empty(spec.shape, dtype=storage_dtype(spec.dtype))
            for name, spec in program.outputs.items()}


def _freeze(program, values):
    return {name: Tensor(spec, values[name].tobytes(order="C"))
            for name, spec in program.outputs.items()}


class Assembly:
    """No external output buffer is exposed between launches."""

    def __init__(self, call: Call):
        self.call = call
        self.program = call.program
        self.arrays = _allocate(self.program)
        self.done = {}

    def add(self, outputs, receipt):
        tile = self.program.tile(receipt.ordinal)
        require(tile.ordinal not in self.done, "tile published twice")
        ports = self.program.signature.outputs
        require(set(outputs) == set(self.arrays), "missing or extra tile outputs")
        dense = {}
        for port in ports:
            name = port.name
            tensor = outputs[name]
            require(type(tensor) is Tensor and tensor.type == port.dense(tile), f"wrong dense type for {name}")
            _finite(name, tensor)
            dense[name] = tensor.array()
        _check_indices(self.call, tile, dense)
        for port in ports:
            out = self.arrays[port.name]
            source = dense[port.name]
            if port.sample:
                shape = self.program.shape
                for i, row in enumerate(tile.rows):
                    out[shape.row(row)] = source[i, :shape.lengths[row]]
            else:
                out[list(tile.rows)] = source
        self.done[tile.ordinal] = receipt

    def finish(self, target, decisions=()):
        require(len(self.done) == len(self.program.layout.tiles), "cannot publish incomplete ragged output")
        receipts = tuple(self.done[i] for i in range(len(self.done)))
        return Result(self.program, self.call.digest(), target, _freeze(self.program, self.arrays),
                      receipts, tuple(decisions))
