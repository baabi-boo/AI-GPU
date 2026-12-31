# SPDX-License-Identifier: Apache-2.0
"""Measure input-feature energy for diagonal, data-weighted adapter fitting."""

from __future__ import annotations

from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..ir import DType, InvalidIR, Tensor, TensorType
from ..ir.types import MAX_ADDRESS, integer
from ..reference import evaluate
from ..training.config import fp32
from ..training.state import bind
from .lower import graph_work
from .plan import Plan
from .verify import digest


@dataclass(frozen=True, slots=True)
class CalibrationBudget:
    """Count contraction inputs even when many tied projections share one activation."""

    max_batches: int = 128
    max_work: int = 1_000_000_000
    max_capture_bytes: int = 128 << 20
    max_features: int = 4_194_304
    max_taps: int = 65536

    def __post_init__(self):
        integer(self.max_batches, "calibration batches", 1, 65536)
        integer(self.max_work, "calibration work", 1, (1 << 63)-1)
        integer(self.max_capture_bytes, "calibration capture bytes", 1, MAX_ADDRESS)
        integer(self.max_features, "activation features", 1, 1 << 30)
        integer(self.max_taps, "calibration taps", 1, 1 << 30)

    def admit(self, plan, captures, sites, count):
        integer(count, "number of calibration batches", 1, self.max_batches)
        if sum(captures.types[key].nbytes for key in captures.outputs) > self.max_capture_bytes:
            raise InvalidIR("activation capture exceeds byte limit")
        if sum(p.geometry.groups*p.geometry.features for p in plan.layers) > self.max_features:
            raise InvalidIR("adapter calibration exceeds feature limit")
        taps = work = 0
        for g, node in sites:
            source = captures.types[node.inputs[0]]
            work += source.numel
            if g.convolution:
                patches = node.type.numel//g.base.shape[0]
                work += 2*g.groups*g.features*patches
                taps += math.prod(g.base.shape[2:])
            else:
                work += 2*source.numel
                taps += 1
        if taps*count > self.max_taps:
            raise InvalidIR("adapter calibration exceeds tap count limit")
        total = (work+graph_work(captures))*count
        if total > self.max_work:
            raise InvalidIR("adapter calibration exceeds work limit")
        return total


@dataclass(frozen=True, slots=True)
class Calibration:
    """Positive feature weights for each target, using the original projection geometry."""

    plan_sha256: str
    batches: tuple[str, ...]
    samples: Mapping[str, int]
    weights: Mapping[str, Tensor]
    floor: float
    work: int

    def validate(self, plan):
        if type(plan) is not Plan or plan.digest != self.plan_sha256:
            raise InvalidIR("calibration was measured on another adapter plan")
        desired = {p.geometry.weight: _type(p.geometry) for p in plan.layers}
        values = bind(self.weights, desired, "calibration")
        for key, tensor in values.items():
            x = tensor.array()
            if not np.isfinite(x).all() or not (x > 0.).all():
                raise InvalidIR(f"{key}: expected finite positive feature weights")
        return values

    def describe(self):
        return {
            "plan_sha256": self.plan_sha256, "batch_sha256": self.batches,
            "work": self.work, "floor": self.floor,
            "features": {
                key: {
                    "samples": self.samples[key], "sha256": value.digest(),
                    "shape": value.type.shape, "minimum": float(value.array().min()),
                    "maximum": float(value.array().max()),
                    "at_floor": int(np.count_nonzero(value.array() == self.floor)),
                } for key, value in self.weights.items()
            },
        }


def _type(g):
    return TensorType((*g.prefix, g.features), DType.FP32)


def _slice(size, outputs, step, start):
    # Valid output coordinates k satisfy 0 <= start + k*step < size.
    first = max(0, -(start // step))
    stop = min(outputs, (size-start+step-1)//step)
    if first >= stop:
        return slice(0, 0, 1)
    return slice(start+first*step, start+stop*step, step)


def _spatial(g, node, x, energy):
    """Accumulate strided receptive fields without expanding im2col or padding."""
    batch, _, height, width = x.shape
    _, channels, kh, kw = g.base.shape
    out_h, out_w = node.type.shape[2:]
    opts = node.options
    dy, dx = opts["dilation"]
    sy, sx = opts["stride"]
    top, left, _, _ = opts["padding"]
    rows = [_slice(height, out_h, sy, i*dy-top) for i in range(kh)]
    cols = [_slice(width, out_w, sx, j*dx-left) for j in range(kw)]
    values = energy.reshape(g.groups*channels, kh, kw)
    for i, r in enumerate(rows):
        for j, c in enumerate(cols):
            values[:, i, j] += x[:, :, r, c].sum(axis=(0, 2, 3))
    return batch*out_h*out_w


def _accumulate(g, node, tensor, energy):
    x = tensor.array().astype(np.float64)
    if not np.isfinite(x).all():
        raise InvalidIR(f"{node.name}: nonfinite calibration activation")
    np.square(x, out=x)
    if g.convolution:
        return _spatial(g, node, x, energy)
    if node.options["transpose_a"]:
        x = x.swapaxes(-1, -2)
    energy += x.reshape(-1, g.features).sum(axis=0)
    return x.size//g.features


def calibrate(plan, batches, *, floor=1.e-6, budget=CalibrationBudget()):
    """Pool squared features across examples and all live uses of each tied weight.

    Each dense contraction row and each NCHW output pixel contributes
    one sample. Out-of-bounds convolution taps contribute zeros. The
    weights are the square roots of diagonal uncentered moments, with
    an absolute floor for unobserved features. No covariance terms are
    modeled.
    """
    if (type(plan) is not Plan or type(budget) is not CalibrationBudget
            or type(batches) not in (list, tuple)):
        raise InvalidIR("expected an adapter plan, calibration budget and bounded batches")
    floor = fp32(floor, "activation RMS floor", low=0.)
    if not floor:
        raise InvalidIR("activation RMS floor must be positive")
    graph = plan.original
    live = graph.reachable()
    sites = tuple((p.geometry, graph.values[name]) for p in plan.layers
                  for name in p.geometry.sites if name in live)
    outputs = tuple(dict.fromkeys(node.inputs[0] for _, node in sites))
    captures = graph.slice(outputs, keep_inputs=True)
    work = budget.admit(plan, captures, sites, len(batches))
    stats = {p.geometry.weight: np.zeros(_type(p.geometry).shape, dtype=np.float64)
             for p in plan.layers}
    samples = dict.fromkeys(stats, 0)
    identities = []
    for batch in batches:
        inputs = bind(batch, plan.arguments, "calibration batch")
        identities.append(digest(inputs))
        values = evaluate(captures, inputs, limits=plan.recipe.policy.limits)
        for g, node in sites:
            samples[g.weight] += _accumulate(g, node, values[node.inputs[0]], stats[g.weight])
    weights = {}
    for layer in plan.layers:
        g = layer.geometry
        rms = np.sqrt(stats[g.weight]/samples[g.weight])
        weights[g.weight] = Tensor.from_array(np.maximum(rms, floor), _type(g))
    result = Calibration(plan.digest, tuple(identities), MappingProxyType(samples),
                         MappingProxyType(weights), floor, work)
    result.validate(plan)
    return result
