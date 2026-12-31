# SPDX-License-Identifier: Apache-2.0
"""Differentiable routing of ROI samples through multiscale feature maps."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from fractions import Fraction
import math

import torch
from torch import nn

from ..kernels.execution import FLOATS, check, dims, integer
from ..nn.base import Bound
from .layout import Image
from .roi import ROI, _boxes, _positive


def _at_threshold(spec, geometry, volume, threshold_side, active):
    """Compare exact FP32 coordinates even for almost-cancelling endpoints."""
    threshold = threshold_side ** spec.rank
    result = (volume >= threshold) & active
    # FP32 coordinates are exactly representable in FP64, but neither
    # their differences nor a product of six factors need be exact.
    # Even six minimum subnormals in FP32 multiply to a normal FP64.
    # At most three subtractions and seven multiplications precede this
    # comparison. Resolve the narrow rounding interval using rationals.
    close = ((volume - threshold).abs() <= 32 * math.ulp(threshold)) & active
    ambiguous = close.nonzero().flatten().tolist()
    if not ambiguous:
        return result
    required = Fraction(threshold_side) ** spec.rank
    scale = math.prod(map(Fraction, spec.scale))
    for i in ambiguous:
        coords = tuple(map(Fraction, geometry[i, 1:].tolist()))
        if spec.rotated:
            sides = coords[2:4]
        else:
            sides = tuple(coords[d + spec.rank] - coords[d] for d in range(spec.rank))
        result[i] = math.prod(sides) * scale >= required
    return result


@dataclass(frozen=True, slots=True)
class RegionAssignment:
    """A stable partition by feature level with a permutation back to box order."""

    names: tuple[str, ...]
    indices: tuple[tuple[int, ...], ...]
    restore: tuple[int, ...]

    def __post_init__(self):
        check(type(self.names) is tuple and self.names and len(set(self.names)) == len(self.names)
              and all(type(s) is str and s for s in self.names), "invalid level names")
        check(type(self.indices) is tuple and len(self.indices) == len(self.names)
              and all(type(row) is tuple for row in self.indices), "expected one row for each level")
        check(type(self.restore) is tuple and self.restore, "missing restoration permutation")
        total = len(self.restore)
        ordered = []
        for row in self.indices:
            previous = -1
            for i in row:
                integer(i, "region index", 0, total - 1)
                check(previous < i, "level rows must be strictly increasing")
                ordered.append(i)
                previous = i
        check(len(ordered) == total, "invalid region population")
        for i, position in enumerate(self.restore):
            integer(position, "restore index", 0, total - 1)
            check(ordered[position] == i, "invalid region restoration")

    @property
    def counts(self):
        return dict(zip(self.names, map(len, self.indices), strict=True))

    def labels(self):
        """Return the feature name for each original region."""
        levels = [name for name, row in zip(self.names, self.indices, strict=True) for _ in row]
        return tuple(levels[slot] for slot in self.restore)

    def split(self, rows):
        """Partition any row-aligned tensor into contiguous slices, including empty slices."""
        shape = dims(rows, "region tensor")
        check(shape[0] == len(self.restore), "unexpected region tensor length")
        flat = [i for indices in self.indices for i in indices]
        ids = torch.tensor(flat, dtype=torch.long, device=rows.device)
        ordered = rows.index_select(0, ids)
        return dict(zip(self.names, ordered.split(tuple(map(len, self.indices)), dim=0), strict=True))

    def combine(self, outputs):
        """Gather populated levels in original order with differentiable index selection."""
        expected = tuple(n for n, row in zip(self.names, self.indices, strict=True) if row)
        check(isinstance(outputs, Mapping) and set(outputs) == set(expected),
              "expected a result for each populated feature level")
        parts = []
        prototype = None
        for name, indices in zip(self.names, self.indices, strict=True):
            if not indices:
                continue
            value = outputs[name]
            shape = dims(value, "level output")
            check(shape[0] == len(indices), "unexpected number of regions in level result")
            key = shape[1:], value.dtype, value.device
            if prototype is None:
                prototype = key
            check(key == prototype, "incompatible feature level results")
            parts.append(value)
        grouped = torch.cat(parts, dim=0)
        restore = torch.tensor(self.restore, dtype=torch.long, device=grouped.device)
        return grouped.index_select(0, restore)


class PyramidROI(Bound, nn.Module):
    """Assign regions by geometric mean side length and apply one ROI policy per level.

    Levels map feature names to increasing base-two stride exponents.
    The policy scale transforms original coordinates to the reference
    image frame. Each level additionally divides it by its stride.
    """

    def __init__(self, session, spec, levels, *, canonical_size=224., canonical_level=4):
        super().__init__()
        self._bind(session)
        check(type(spec) is ROI, "expected an ROI policy")
        check(isinstance(levels, Mapping) and levels, "expected named feature levels")
        self.names = tuple(levels)
        check(all(type(k) is str and k for k in self.names), "invalid feature name")
        self.levels = tuple(integer(levels[k], "pyramid level", 0, 31) for k in self.names)
        check(all(a < b for a, b in zip(self.levels, self.levels[1:])),
              "pyramid levels must be ordered fine to coarse")
        self.spec = spec
        self.canonical_size = _positive(canonical_size, "canonical size")
        self.canonical_level = integer(canonical_level, "canonical level", 0, 31)
        self.policies = tuple(replace(spec, scale=tuple(math.ldexp(s, -k) for s in spec.scale))
                              for k in self.levels)

    def _images(self, features):
        check(isinstance(features, Mapping) and tuple(features) == self.names,
              "features must follow the configured level order")
        signature = None
        previous = None
        for key in self.names:
            value = features[key]
            image = Image.describe(value, self.spec.layout, self.spec.rank)
            check(not image.single and value.dtype in FLOATS and value.device.type in ("cpu", "aigpu"),
                  "expected batched floating features")
            self.spec.output_channels(image.channels)
            current = image.batch, image.channels, value.dtype, value.device
            if signature is None:
                signature = current
            else:
                check(signature == current, "feature batch, channels, device or dtype differ")
                check(all(a >= b for a, b in zip(previous, image.extent, strict=True)),
                      "feature extents must be ordered fine to coarse")
            previous = image.extent
        return signature

    def assign(self, boxes, *, enabled=None):
        """Compute the detached level decision for packed FP32-representable boxes.

        Disabled rows use the finest level, where the kernel suppresses
        their geometry and produces zeros. The level decision is discrete.
        The gathered box coordinates stay differentiable for alignment.
        """
        n, width = dims(boxes, "boxes", minimum=2, maximum=2)
        spec = self.spec
        check(width == spec.columns and boxes.dtype in FLOATS and boxes.device.type in ("cpu", "aigpu"),
              "invalid box matrix")
        if enabled is not None:
            check(dims(enabled, "enabled") == (n,) and enabled.dtype in (torch.uint8, torch.bool)
                  and enabled.device == boxes.device, "expected one enable flag per box")
            active = enabled.detach().to(device="cpu", dtype=torch.uint8)
            check(int(active.max()) <= 1, "invalid enable flag")
            active = active.bool()
        else:
            active = torch.ones(n, device="cpu", dtype=torch.bool)
        geometry = boxes.detach().to(device="cpu", dtype=torch.float64)
        check(bool(geometry.isfinite().all()), "nonfinite box geometry")
        if spec.rotated:
            extents = geometry[:, 3:5]
        else:
            extents = geometry[:, spec.rank + 1:] - geometry[:, 1:spec.rank + 1]
        check(bool((extents[active] > 0).all()), "enabled regions require positive side lengths")
        # Compare volumes with the exact power-of-two level thresholds.
        # This avoids classifying an exact threshold as the level below
        # after taking a fractional root or a logarithm.
        volume = extents.prod(dim=1) * math.prod(spec.scale)
        slots = torch.zeros(n, dtype=torch.int64, device="cpu")
        for index, level in enumerate(self.levels[1:], start=1):
            side = math.ldexp(self.canonical_size, level - self.canonical_level)
            slots[_at_threshold(spec, geometry, volume, side, active)] = index
        grouped = [[] for _ in self.levels]
        for i, index in enumerate(slots.tolist()):
            grouped[index].append(i)
        restore = [0] * n
        position = 0
        for row in grouped:
            for i in row:
                restore[i] = position
                position += 1
        return RegionAssignment(self.names, tuple(map(tuple, grouped)), tuple(restore))

    def _route(self, features, boxes, options):
        batch, _, _, device = self._images(features)
        boxes, regions = _boxes(boxes, batch, self.spec.columns)
        check(boxes.device == device, "boxes and features must share a device")
        route = self.assign(boxes, enabled=options.get("enabled"))
        sources = {"boxes": boxes}
        for key, tensor in options.items():
            if tensor is not None:
                check(dims(tensor, key)[0] == regions and tensor.device == device,
                      "region attributes must have one row per box on the feature device")
                sources[key] = tensor
        fields = {name: route.split(value) for name, value in sources.items()}
        tasks = {}
        for name, spec, indices in zip(self.names, self.policies, route.indices, strict=True):
            if indices:
                arguments = {key: parts[name] for key, parts in fields.items()}
                job, inputs = spec._bind(features[name], **arguments)
                job.validate(inputs)
                tasks[name] = (job, inputs)
        return route, tasks

    def estimate(self, features, boxes, *, offset=None, weight=None, enabled=None, gradients=None):
        """Get per-call estimates for populated levels in evaluation order."""
        options = dict(offset=offset, weight=weight, enabled=enabled)
        route, tasks = self._route(features, boxes, options)
        requested = tuple(gradients) if gradients is not None else None
        budgets = {name: job.requested(self.session, inputs, requested)
                   for name, (job, inputs) in tasks.items()}
        return route, budgets

    def forward(self, features, boxes, *, offset=None, weight=None, enabled=None):
        options = dict(offset=offset, weight=weight, enabled=enabled)
        route, tasks = self._route(features, boxes, options)
        outputs = {}
        for name, (job, inputs) in tasks.items():
            result = job.apply(self.session, inputs).output
            outputs[name] = job.image.unpack(result)
        pooled = route.combine(outputs)
        # Autograd must still provide a zero gradient to unselected
        # trainable pyramid levels, without reading their contents.
        if torch.is_grad_enabled():
            for name in self.names:
                feature = features[name]
                if name not in outputs and feature.requires_grad:
                    pooled = pooled + feature.narrow(0, 0, 0).sum()
        return pooled

    def extra_repr(self):
        return (f"levels={dict(zip(self.names, self.levels))}, canonical_size={self.canonical_size}, "
                f"canonical_level={self.canonical_level}, spec={self.spec}")
