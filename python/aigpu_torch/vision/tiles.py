# SPDX-License-Identifier: Apache-2.0
"""Bound native convolution staging and join overlapping receptive fields."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import product
from math import prod

import torch

from ..kernels.execution import check, integer, require
from ..kernels.session import Footprint, ResourceError
from ..nn.base import boolean
from .convolution import Convolution, _Job, filter_shape
from .window import vector


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    size: int

    @property
    def stop(self):
        return self.start + self.size

    def cut(self, tensor, axis):
        if self.start == 0 and self.size == tensor.size(axis):
            return tensor
        return tensor.narrow(axis, self.start, self.size)


def _spans(total, size):
    return tuple(Span(first, min(total - first, size)) for first in range(0, total, size))


def _parts(total, size):
    return (total + size - 1) // size


@dataclass(frozen=True, slots=True)
class _Region:
    source: Span
    target: Span
    padding: tuple[int, int]


def _valid_axis(window, axis):
    if window.transpose or window.boundary != "zeros":
        return False
    # A partition touching only padding would have no source tensor.
    # Check the two extreme receptive fields, which bound all the others.
    step = window.stride[axis]
    low = window.padding[axis][0]
    first = window.spans[axis] - low
    last = (window.target[axis] - 1) * step - low
    return first > 0 and last < window.source[axis]


def _regions(window, axis, width):
    extent = window.source[axis]
    target = window.target[axis]
    padding = window.padding[axis]
    if width >= target:
        return (_Region(Span(0, extent), Span(0, target), padding),)
    check(_valid_axis(window, axis), "cannot split this spatial axis without changing border semantics")
    stride = window.stride[axis]
    kernel = window.spans[axis]
    pieces = []
    for span in _spans(target, width):
        start = span.start * stride - padding[0]
        end = (span.stop - 1) * stride - padding[0] + kernel
        left = max(0, start)
        right = min(end, extent)
        require(left < right, "empty input intersection")
        pieces.append(_Region(Span(left, right - left), span, (left - start, end - right)))
    return tuple(pieces)


@dataclass(frozen=True, slots=True)
class _Size:
    batch: int
    groups: int
    outputs: int
    spatial: tuple[int, ...]

    def dimensions(self):
        return self.batch, self.groups, self.outputs, *self.spatial

    def choices(self, job):
        """Try splits in order of remaining independent work."""
        dims = self.dimensions()
        ranked = sorted(range(len(dims)), key=lambda axis: dims[axis], reverse=True)
        for axis in ranked:
            if dims[axis] == 1 or (axis >= 3 and not _valid_axis(job.window, axis - 3)):
                continue
            # Prefer coalescing complete groups. Slicing an individual
            # filter group is useful once no more groups can be split.
            if axis == 2 and self.groups != 1:
                continue
            smaller = list(dims)
            smaller[axis] = (smaller[axis] + 1) // 2
            yield _Size(*smaller[:3], tuple(smaller[3:]))

    def cuts(self, job):
        per_group = job.channels // job.spec.groups
        channels = (_parts(job.spec.groups, self.groups) if self.outputs == per_group else
                    job.spec.groups * _parts(per_group, self.outputs))
        return (_parts(job.image.batch, self.batch), channels,
                *(_parts(n, s) for n, s in zip(job.target, self.spatial, strict=True)))

    def partition(self, job):
        """Enumerate tiles in output lexicographic order."""
        per_input = job.image.channels // job.spec.groups
        per_output = job.channels // job.spec.groups
        batches = _spans(job.image.batch, self.batch)
        channels = []
        if self.outputs == per_output:
            groups = _spans(job.spec.groups, self.groups)
            for group in groups:
                src = Span(group.start * per_input, group.size * per_input)
                dst = Span(group.start * per_output, group.size * per_output)
                channels.append((group.size, src, dst))
        else:
            for i in range(job.spec.groups):
                src = Span(i * per_input, per_input)
                for out in _spans(per_output, self.outputs):
                    dst = Span(i * per_output + out.start, out.size)
                    channels.append((1, src, dst))
        spatial = tuple(_regions(job.window, axis, width) for axis, width in enumerate(self.spatial))
        for batch, (groups, src, dst), *region in product(batches, channels, *spatial):
            yield _Tile(batch, groups, src, dst, tuple(region))


@dataclass(frozen=True, slots=True)
class _Tile:
    batch: Span
    groups: int
    src: Span
    dst: Span
    region: tuple[_Region, ...]

    def shape_key(self):
        return (self.batch.size, self.groups, self.src.size, self.dst.size,
                tuple((r.source.size, r.padding) for r in self.region))

    def job(self, original):
        extent = tuple(r.source.size for r in self.region)
        image = replace(original.image, batch=self.batch.size, channels=self.src.size, extent=extent,
                        single=False, reorder=False)
        padding = tuple(r.padding for r in self.region)
        window = replace(original.window, source=extent, padding=padding)
        require(window.target == tuple(r.target.size for r in self.region),
                "incorrect output grid in the convolution partition")
        spec = replace(original.spec, groups=self.groups, padding=padding)
        shape = filter_shape(self.src.size, self.dst.size, self.groups, window.kernel, spec.transpose)
        return _Job(spec, image, self.dst.size, window, shape, original.inputs)

    def data(self, original, values):
        last = original.image.last

        def crop(key, channels, source):
            tensor = self.batch.cut(values[key], 0)
            if channels is not None:
                tensor = channels.cut(tensor, -1 if last else 1)
            offset = 1 if last or channels is None else 2
            for d, region in enumerate(self.region):
                bound = region.source if source else region.target
                tensor = bound.cut(tensor, d + offset)
            return tensor

        x = crop("x", self.src, True)
        if original.spec.transpose:
            weight = self.src.cut(values["weight"], 0)
            if self.dst.size < original.channels // original.spec.groups:
                base = self.dst.start % (original.channels // original.spec.groups)
                weight = Span(base, self.dst.size).cut(weight, 1)
        else:
            weight = self.dst.cut(values["weight"], 0)
        part = {"x": x, "weight": weight}
        for key in ("bias", "gain"):
            if key in values:
                part[key] = self.dst.cut(values[key], 0)
        if "residual" in values:
            part["residual"] = crop("residual", self.dst, False)
        if "enabled" in values:
            part["enabled"] = crop("enabled", None, False)
        return part


@dataclass(frozen=True, slots=True)
class TileCost:
    """One distinct native shape and its execution multiplicity."""

    input_shape: tuple[int, ...]
    output_shape: tuple[int, ...]
    count: int
    forward: Footprint
    backward: Footprint | None

    @property
    def steps(self):
        return (self.forward, self.backward) if self.backward is not None else (self.forward,)


@dataclass(frozen=True, slots=True)
class TilePlan:
    """Native launch requests per batch, channel and spatial partition."""

    partitions: tuple[int, ...]
    costs: tuple[TileCost, ...]

    @property
    def calls(self):
        return prod(self.partitions)

    @property
    def peak_staging(self):
        return max(step.staging for cost in self.costs for step in cost.steps)

    @property
    def peak_device(self):
        return max(step.device for cost in self.costs for step in cost.steps)

    @property
    def staged_inputs(self):
        return sum(step.inputs * cost.count for cost in self.costs for step in cost.steps)

    @property
    def staged_outputs(self):
        return sum(step.outputs * cost.count for cost in self.costs for step in cost.steps)


def _schedule(session, size, original, gradients):
    records = {}
    counts = {}
    tiles = []
    for tile in size.partition(original):
        key = tile.shape_key()
        if key not in records:
            job = tile.job(original)
            forward = job.estimate(session)
            backward = job.estimate(session, gradients) if gradients else None
            cost = TileCost(job.image.native_shape, job.outputs["result"].shape, 1, forward, backward)
            records[key] = job, cost
            counts[key] = 0
        tiles.append((tile, records[key][0]))
        counts[key] += 1
    costs = tuple(replace(item[1], count=counts[key]) for key, item in records.items())
    return TilePlan(size.cuts(original), costs), tiles


def _assemble(parts, tiles, last):
    # Tiles are visited in N, C, spatial order regardless of storage.
    # Reshape by concatenation from the deepest split outward, so each
    # merge only holds a single row of children and its completed result.
    axes = (0, len(parts) - 1, *range(1, len(parts) - 1)) if last else tuple(range(len(parts)))

    def collect(axis):
        if axis == len(parts):
            return next(tiles)
        if parts[axis] == 1:
            return collect(axis + 1)
        children = [collect(axis + 1) for _ in range(parts[axis])]
        return torch.cat(children, dim=axes[axis])

    output = collect(0)
    require(next(tiles, None) is None, "partition contains excess work")
    return output


@dataclass(frozen=True, slots=True)
class Tiles:
    """Bound the native staging cost of both forward and derivative jobs.

    Batch and group partitions work in both directions. A single group
    may also be partitioned along output channels. Direct zero-padded
    operators additionally support spatial tiling with overlapping input
    halos. Join operations use PyTorch views, concatenation and autograd.
    """

    batch: int | None = None
    groups: int | None = None
    outputs_per_group: int | None = None
    spatial: int | tuple | None = None
    adaptive: bool = True
    max_calls: int = 4096

    def __post_init__(self):
        for name in ("batch", "groups", "outputs_per_group"):
            value = getattr(self, name)
            if value is not None:
                integer(value, name)
        if self.spatial is not None:
            if isinstance(self.spatial, (list, tuple)):
                rank = integer(len(self.spatial), "tile rank", 1, 3)
                object.__setattr__(self, "spatial", vector(self.spatial, rank, "spatial tile"))
            else:
                integer(self.spatial, "spatial tile")
        boolean(self.adaptive, "adaptive")
        integer(self.max_calls, "maximum jobs", 1, 1 << 20)

    def _initial(self, job):
        rank = job.window.rank
        target = job.target
        if self.spatial is not None:
            requested = vector(self.spatial, rank, "spatial tile")
            target = tuple(min(n, s) for n, s in zip(target, requested, strict=True))
        batch = min(job.image.batch, self.batch or job.image.batch)
        groups = min(job.spec.groups, self.groups or job.spec.groups)
        per_group = job.channels // job.spec.groups
        outputs = min(per_group, self.outputs_per_group or per_group)
        return _Size(batch, groups if outputs == per_group else 1, outputs, target)

    def _plan(self, session, op, args, options, gradients):
        check(type(op) is Convolution, "expected a Convolution")
        job, values = op._bind(*args, **options)
        job.validate(values)
        if gradients is None:
            gradients = tuple(k for k, v in values.items() if v.requires_grad and torch.is_grad_enabled())
        else:
            gradients = tuple(gradients)
        size = self._initial(job)
        while True:
            if prod(size.cuts(job)) > self.max_calls:
                raise ResourceError("requested convolution partition exceeds maximum jobs")
            try:
                plan, tiles = _schedule(session, size, job, gradients)
                return job, values, plan, tiles
            except ResourceError:
                if not self.adaptive:
                    raise
                choice = next((part for part in size.choices(job)
                               if prod(part.cuts(job)) <= self.max_calls), None)
                if choice is None:
                    raise
                size = choice

    def plan(self, session, op, *args, gradients=None, **options):
        return self._plan(session, op, args, options, gradients)[2]

    def __call__(self, session, op, *args, **options):
        original, values, plan, tiles = self._plan(session, op, args, options, None)
        if plan.calls == 1:
            return original.image.unpack(original.apply(session, values).output)
        # Overlapping input slices and repeated weights can receive many
        # contributions. Accumulate them at the native FP32 precision.
        dtype = values["x"].dtype
        if torch.is_grad_enabled():
            values = {k: v.float() if v.requires_grad else v for k, v in values.items()}
        results = (job.apply(session, tile.data(original, values)).output for tile, job in tiles)
        packed = _assemble(plan.partitions, results, original.image.last)
        return original.image.unpack(packed.to(dtype=dtype))
