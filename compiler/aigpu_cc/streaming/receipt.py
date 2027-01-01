# SPDX-License-Identifier: Apache-2.0
"""Compact ordered IO traces and counters for streamed contraction runs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib

from aigpu_sdk.checkpoint import CheckpointReceipt

from ..ir import InvalidIR
from ..ir.codec import encode_json

from .grid import Tile
from .plan import Plan
from .traffic import metadata


@dataclass(frozen=True, slots=True)
class Counters:
    """Aggregates over individual SimX sessions, never elapsed host time."""

    launches: int = 0
    wmma: int = 0
    wgmma: int = 0
    instructions: int = 0
    sum_peak_cycles: int = 0
    checked: int = 0
    raw_exact: int = 0
    max_error: float = 0.0

    def __add__(self, other):
        if type(other) is not Counters:
            return NotImplemented
        return Counters(
            self.launches+other.launches,
            self.wmma+other.wmma,
            self.wgmma+other.wgmma,
            self.instructions+other.instructions,
            self.sum_peak_cycles+other.sum_peak_cycles,
            self.checked+other.checked,
            self.raw_exact+other.raw_exact,
            max(self.max_error, other.max_error),
        )


@dataclass(frozen=True, slots=True)
class Image:
    variant: int
    cache_key: str
    module_sha256: str
    hit: bool
    matrix_sites: int


@dataclass(frozen=True, slots=True)
class Progress:
    """Observation after accepting a tile. No outputs have been published yet."""

    tile: Tile
    total: int
    cumulative: Counters
    trace_sha256: str


@dataclass(frozen=True, slots=True)
class Receipt:
    """Final checkpoint and the execution which produced its tensor payloads."""

    plan_sha256: str
    backend: str
    trace_sha256: str
    images: tuple[Image, ...]
    tiles_per_variant: tuple[int, ...]
    measurements: tuple[Counters, ...]
    checkpoint: CheckpointReceipt

    @property
    def total(self):
        return sum(self.measurements, Counters())

    def describe(self):
        return {
            "format": "aigpu.stream.receipt.v1",
            "plan_sha256": self.plan_sha256,
            "backend": self.backend,
            "trace_sha256": self.trace_sha256,
            "images": [asdict(i) for i in self.images],
            "tiles_per_variant": self.tiles_per_variant,
            "measurements": [asdict(c) for c in self.measurements],
            "total": asdict(self.total),
            "destination": str(self.checkpoint.path),
            "outputs_sha256": dict(self.checkpoint.digests),
        }

    def verify(self, plan):
        """Recheck a saved checkpoint against the original in-memory receipt."""
        if type(plan) is not Plan or plan.digest() != self.plan_sha256:
            raise InvalidIR("receipt uses a different plan")
        if (tuple(v.count for v in plan.variants) != self.tiles_per_variant
                or tuple(self.checkpoint.shards) != plan.traffic.layout.shards):
            raise InvalidIR("receipt uses a different partition")
        if metadata(self.plan_sha256, self.trace_sha256) != dict(self.checkpoint.metadata):
            raise InvalidIR("receipt metadata differs from execution")
        self.checkpoint.verify(limits=plan.export.limits)


def _feed(digest, values):
    for name in sorted(values):
        digest.update(name.encode("ascii"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(values[name].data).digest())


class Recorder:
    """A bounded-memory log of the ordered source, prior and returned payloads."""

    def __init__(self, plan, backend, images, observer):
        self._plan = plan
        self._backend = backend
        self._images = images
        self._observer = observer
        self._totals = [Counters() for _ in plan.variants]
        self._counts = [0]*len(plan.variants)
        self._cumulative = Counters()
        self._seen = 0
        self.plan_sha256 = plan.digest()
        self._digest = hashlib.sha256(b"aigpu.stream.trace.v1\0")
        self._digest.update(bytes.fromhex(self.plan_sha256))

    def hexdigest(self):
        return self._digest.hexdigest()

    def record(self, tile, inputs, outputs, stats):
        if tile.index != self._seen:
            raise InvalidIR("unexpected tile order")
        self._seen += 1
        self._counts[tile.variant] += 1
        self._totals[tile.variant] += stats
        self._cumulative += stats
        self._digest.update(encode_json(tile.describe()))
        self._digest.update(b"\0inputs\0")
        _feed(self._digest, inputs)
        self._digest.update(b"\0outputs\0")
        _feed(self._digest, outputs)
        if self._observer is not None:
            self._observer(Progress(tile, self._plan.grid.count, self._cumulative, self.hexdigest()))

    def complete(self):
        if (self._seen != self._plan.grid.count
                or tuple(self._counts) != tuple(v.count for v in self._plan.variants)):
            raise InvalidIR("incomplete contraction tile set")

    def receipt(self, checkpoint):
        return Receipt(self.plan_sha256, self._backend, self.hexdigest(), self._images,
                       tuple(self._counts), tuple(self._totals), checkpoint)
