# SPDX-License-Identifier: Apache-2.0
"""Closed-form byte, independent-run and arithmetic accounting for tiled files."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from aigpu_sdk.checkpoint import ExportLayout, ExportTensor, plan_exports
from aigpu_sdk.weights import WeightLimits

from ..ir import InvalidIR
from ..ir.types import integer


class Exceeded(InvalidIR):
    """A request cannot execute with the selected inclusive storage or work limits."""

    def __init__(self, name, observed, limit):
        self.name = name
        self.observed = observed
        self.limit = limit
        super().__init__(f"{name} requires {observed}, exceeds {limit}")


@dataclass(frozen=True, slots=True)
class Limits:
    """Bound tile count, per-call payloads, global traffic and persistent state."""

    tiles: int = 65536
    variants: int = 32
    window_bytes: int = 32 << 20
    arguments_bytes: int = 128 << 20
    tensor_bytes: int = 64 << 20
    window_runs: int = 65536
    runs: int = 1 << 26
    state_bytes: int = 4 << 30
    transfer_bytes: int = 64 << 30
    disk_bytes: int = 8 << 30
    work: int = 1 << 38

    def __post_init__(self):
        maxima = {
            "tiles": 1 << 28, "variants": 128, "window_bytes": 1 << 34,
            "arguments_bytes": 1 << 37, "tensor_bytes": 1 << 36,
            "window_runs": 1 << 27, "runs": 1 << 38,
            "state_bytes": 1 << 43, "transfer_bytes": 1 << 56,
            "disk_bytes": 1 << 44, "work": 1 << 60,
        }
        for key, maximum in maxima.items():
            integer(getattr(self, key), key, 1, maximum)

    def check(self, **observations):
        for name, observed in observations.items():
            bound = getattr(self, name)
            if observed > bound:
                raise Exceeded(name, observed, bound)


@dataclass(frozen=True, slots=True)
class Export:
    """Safetensors shard payload limit and maximum buffer per export read."""

    shard_bytes: int = 2 << 30
    chunk_bytes: int = 1 << 20

    def __post_init__(self):
        integer(self.shard_bytes, "export shard size", 1, 1 << 40)
        integer(self.chunk_bytes, "export chunk size", 1, 1 << 30)

    def layout(self, outputs):
        tensors = tuple(ExportTensor(p.name, p.name, "F32", p.type.shape) for p in outputs)
        placeholder = "0"*64
        return plan_exports(tensors, metadata=metadata(placeholder, placeholder),
                            max_shard_bytes=self.shard_bytes)

    @property
    def limits(self):
        return WeightLimits(max_read=self.chunk_bytes)


def metadata(plan_sha256, trace_sha256):
    return {"aigpu.stream.plan": plan_sha256, "aigpu.stream.trace": trace_sha256}


@dataclass(frozen=True, slots=True)
class IO:
    """Packed file traffic for one tile shape or the complete execution."""

    source_bytes: int = 0
    prior_bytes: int = 0
    written_bytes: int = 0
    source_runs: int = 0
    prior_runs: int = 0
    written_runs: int = 0

    def __add__(self, other):
        if type(other) is not IO:
            return NotImplemented
        return IO(*(getattr(self, f.name)+getattr(other, f.name) for f in fields(IO)))

    def repeat(self, count):
        return IO(*(getattr(self, f.name)*count for f in fields(IO)))

    @property
    def transferred(self):
        return self.source_bytes+self.prior_bytes+self.written_bytes

    @property
    def runs(self):
        return self.source_runs+self.prior_runs+self.written_runs


def _charge(port, tile, limits):
    window = port.window(tile)
    size = window.elements*port.type.dtype.bytes
    limits.check(window_bytes=size, window_runs=window.runs)
    return size, window.runs


def demand(tile, inputs, targets, limits):
    sizes = []
    for port in inputs:
        sizes.append(_charge(port, tile, limits))
    transfers = IO(source_bytes=sum(s for s, _ in sizes), source_runs=sum(r for _, r in sizes))
    for target in targets:
        size, runs = _charge(target.result, tile, limits)
        transfers += IO(prior_bytes=size*len(target.prior), written_bytes=size*len(target.planes),
                        prior_runs=runs*len(target.prior), written_runs=runs*len(target.planes))
    return transfers


@dataclass(frozen=True, slots=True)
class Demand:
    """Additive counts across all invocations and per-variant payload peaks."""

    io: IO = IO()
    tiles: int = 0
    operations: int = 0
    work: int = 0
    arguments_bytes: int = 0
    tensor_bytes: int = 0

    def include(self, item, transfers, limits):
        n = item.count
        io = self.io+transfers.repeat(n)
        peak = max(self.tensor_bytes, *(spec.nbytes for spec in item.graph.types.values()))
        combined = max(self.arguments_bytes, item.input_bytes+item.output_bytes)
        work = self.work+n*item.work
        limits.check(work=work, tensor_bytes=peak, arguments_bytes=combined, runs=io.runs,
                     transfer_bytes=io.transferred)
        return Demand(io, self.tiles+n, self.operations+len(item.graph.nodes)*n,
                      work, combined, peak)


@dataclass(frozen=True, slots=True)
class Traffic:
    demand: Demand
    scratch_bytes: int
    layout: ExportLayout

    @property
    def disk_bytes(self):
        # Scratch and the staged output must coexist during publication.
        return self.scratch_bytes+self.layout.total

    @property
    def transfer_bytes(self):
        # Include one full reread from the scratch planes at export and
        # their transfer to the final checkpoint, plus header/index writes.
        return self.demand.io.transferred+self.layout.payload+self.layout.total

    def describe(self):
        return {
            "invocations": asdict(self.demand),
            "scratch_bytes": self.scratch_bytes,
            "export_payload": self.layout.payload,
            "export_headers": self.layout.headers,
            "export_index": self.layout.index,
            "shards": [
                {"name": shard.filename, "tensors": [t.name for t in shard.tensors],
                 "payload": shard.nbytes} for shard in self.layout.shards
            ],
            "disk_bytes": self.disk_bytes,
            "transfer_bytes": self.transfer_bytes,
        }


def storage(targets, settings, limits):
    size = sum(t.result.type.nbytes*len(t.planes) for t in targets)
    limits.check(state_bytes=size)
    layout = settings.layout(t.result for t in targets)
    limits.check(disk_bytes=size+layout.total)
    return size, layout
