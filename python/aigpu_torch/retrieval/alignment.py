# SPDX-License-Identifier: Apache-2.0
"""Differentiable, length-constrained alignment of two batches of embedding sequences."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from typing import NamedTuple

import torch

from ..kernels.execution import (MAX_U32, Floats, Indices, Port, U32, U64, active, check, dims, integer,
                                 require, select)
from ..nn.base import boolean
from .common import Metadata, Objective, bitmap


_REDUCTIONS = ("none", "sum", "mean")
_GRADIENTS = ("left", "right", "metric", "gaps", "weights", "gamma")
_OPTIONS = ("left_lengths", "mask", "metric", "gaps", "weights")


class _Shape(ct.Structure):
    _fields_ = [(k, U32) for k in (
        "batches", "left_frames", "right_frames", "features", "radius", "flags", "gradients", "reduction",
    )]


class _Sizes(ct.Structure):
    _fields_ = [(k, U64) for k in (
        "left_elements", "right_elements", "cells", "loss_elements", "alignment_elements", "rolling_bytes",
        "transition_bytes", "adjoint_bytes", "partial_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = ([(k, Floats) for k in ("left", "right", "gamma", "metric", "gaps", "weights", "upstream")]
                + [(k, Indices) for k in ("left_lengths", "right_lengths", "mask")]
                + [("loss", Floats), ("alignment", Floats)]
                + [("d_" + k, Floats) for k in _GRADIENTS])


class _Mask(Metadata):
    __slots__ = ()

    def check_dtype(self, value, name):
        if value.dtype not in (torch.uint8, torch.bool):
            super().check_dtype(value, name)


class Alignment(NamedTuple):
    """Differentiable costs with detached expected pair occupancies."""

    loss: torch.Tensor
    visits: torch.Tensor

    @property
    def path_length(self):
        return self.visits.double().sum(dim=(1, 2))

    @property
    def feasible(self):
        """Rows with at least one visited cell, excluding empty or unreachable pairs."""
        return self.visits[:, 0, 0] > 0

    def weights(self, *, reverse=False):
        """Row-normalized weights for averaging the opposite stream's frames."""
        boolean(reverse, "reverse")
        p = self.visits.double()
        if reverse:
            p = p.transpose(1, 2)
        total = p.sum(dim=-1, keepdim=True)
        return p / torch.where(total > 0., total, 1.)

    def centers(self, *, reverse=False):
        """Fractional corresponding frame indices, with -1 for absent frames."""
        w = self.weights(reverse=reverse)
        indices = torch.arange(w.shape[2], device=w.device, dtype=torch.float64)
        return torch.where(w.sum(dim=-1) > 0., (w * indices).sum(dim=-1), -1.)

    def transfer(self, features, *, reverse=False):
        """Interpolate aligned feature values with fixed weights, preserving data gradients."""
        w = self.weights(reverse=reverse)
        b, n, d = dims(features, "aligned features", minimum=3, maximum=3)
        check((b, n) == (w.shape[0], w.shape[2]), "feature shape differs from alignment")
        Port((b, n, d)).check(features, "features", w.device)
        active = w.sum(dim=1) > 0.
        # Mask padding before multiplying, even if it contains a NaN.
        values = torch.where(active[:, :, None], features.double(), 0.)
        return torch.bmm(w, values).float()

    def paths(self):
        """Return exact hard paths. Reject a fractional alignment instead of rounding it."""
        visits = self.visits.cpu()
        check(bool(((visits == 0) | (visits == 1)).all()), "expected discrete path indicators")
        result = []
        for plane in visits:
            points = tuple(tuple(v) for v in plane.nonzero().tolist())
            check(not points or points[0] == (0, 0), "path must start in the first cell")
            for (a, b), (c, d) in zip(points, points[1:]):
                check((c - a, d - b) in ((1, 0), (0, 1), (1, 1)), "invalid path step")
            result.append(points)
        return tuple(result)


@dataclass(frozen=True, slots=True)
class TimeWarp:
    """Global time warping with hard or temperature-smoothed path selection."""

    distance: str = "squared"
    reduction: str = "mean"
    radius: int | None = None
    normalize: bool = False
    zero_infinity: bool = False
    max_cells: int = 1 << 24

    def __post_init__(self):
        select(self.distance, ("squared", "absolute"), "alignment cost")
        select(self.reduction, _REDUCTIONS, "alignment reduction")
        if self.radius is not None:
            integer(self.radius, "diagonal radius", low=0)
        boolean(self.normalize, "normalize")
        boolean(self.zero_infinity, "zero_infinity")
        integer(self.max_cells, "alignment cell budget", high=(1 << 63) - 1)

    def _bind(self, left, right, gamma, *, metric=None, gaps=None, weights=None, left_lengths=None,
              right_lengths=None, mask=None, report=False):
        b, n, d = dims(left, "left stream", minimum=3, maximum=3)
        other, m, e = dims(right, "right stream", minimum=3, maximum=3)
        check(b == other and d == e, "alignment batch and feature widths must agree")
        check(b * n * m <= self.max_cells, "alignment exceeds the cell budget")
        check((left_lengths is None) == (right_lengths is None), "supply both sets of lengths")
        boolean(report, "report")
        values = active(dict(left=left, right=right, gamma=gamma, metric=metric, gaps=gaps,
                             weights=weights, left_lengths=left_lengths, right_lengths=right_lengths, mask=mask))
        check("gamma" in values, "a temperature tensor is required")
        return _Warp(self, b, n, m, d, frozenset(values), report), values

    def __call__(self, session, left, right, gamma, **options):
        job, values = self._bind(left, right, gamma, **options)
        return job.run(session, values)

    def estimate(self, session, left, right, gamma, *, gradients=None, **options):
        job, values = self._bind(left, right, gamma, **options)
        return job.estimate_request(session, values, gradients)

    def hard(self, session, left, right, **options):
        """Minimum-cost paths with diagonal-first ties and no temperature derivative."""
        dims(left, "left stream", minimum=3, maximum=3)
        return self(session, left, right, left.new_zeros((), dtype=torch.float32), **options)

    def divergence(self, session, left, right, gamma, *, left_lengths=None, right_lengths=None,
                   metric=None, weights=None):
        """Subtract half the two self-costs. Use the same metric and temperature on all terms."""
        check(not self.zero_infinity, "a divergence requires feasible cross paths")
        check(self.radius is None and not self.normalize, "use unconstrained unnormalized path costs")
        cross = self._bind(left, right, gamma, left_lengths=left_lengths, right_lengths=right_lengths,
                           metric=metric, weights=weights)
        a = self._bind(left, left, gamma, left_lengths=left_lengths, right_lengths=left_lengths,
                       metric=metric, weights=weights)
        b = self._bind(right, right, gamma, left_lengths=right_lengths, right_lengths=right_lengths,
                       metric=metric, weights=weights)
        # Admit all three calls including their selected derivatives
        # before executing a potentially expensive cross comparison.
        for job, values in (cross, a, b):
            job.estimate_request(session, values, ())
            if torch.is_grad_enabled() and any(t.requires_grad for t in values.values()):
                job.estimate_request(session, values, None)
        shared = {k: v.float() for k, v in cross[1].items() if k in _GRADIENTS}
        left, right = shared.pop("left"), shared.pop("right")
        cross_cost = self(session, left, right, left_lengths=left_lengths, right_lengths=right_lengths, **shared)
        left_cost = self(session, left, left, left_lengths=left_lengths, right_lengths=left_lengths, **shared)
        right_cost = self(session, right, right, left_lengths=right_lengths, right_lengths=right_lengths, **shared)
        return (cross_cost.double() - .5 * (left_cost.double() + right_cost.double())).float()


@dataclass(frozen=True, slots=True)
class _Warp(Objective):
    spec: TimeWarp
    batch: int
    left: int
    right: int
    width: int
    supplied: frozenset[str]
    report: bool

    name = "aigpu_soft_dtw"
    report_name = "alignment"
    shape_type = _Shape
    sizes_type = _Sizes
    packet_type = _Arrays
    abi = 32, 96, 18

    @property
    def inputs(self):
        b, n, m, d = self.batch, self.left, self.right, self.width
        ports = dict(left=Port((b, n, d)), right=Port((b, m, d)), gamma=Port(()), metric=Port((d,)),
                     gaps=Port((2,)), weights=Port((b,)), left_lengths=Metadata((b,)),
                     right_lengths=Metadata((b,)), mask=_Mask((b, n, m)))
        return {k: v for k, v in ports.items() if k in self.supplied}

    @property
    def outputs(self):
        return {"loss": Port((self.batch,) if self.spec.reduction == "none" else ())}

    @property
    def diagnostics(self):
        return Port((self.batch, self.left, self.right))

    def _shape(self, gradients, publish):
        s = self.spec
        flags = bitmap(_OPTIONS, self.supplied) | (int(publish) << 5)
        flags |= (int(s.zero_infinity) << 6) | (int(s.normalize) << 7) | (int(s.distance == "absolute") << 8)
        return _Shape(self.batch, self.left, self.right, self.width, MAX_U32 if s.radius is None else s.radius,
                      flags, bitmap(_GRADIENTS, gradients), _REDUCTIONS.index(s.reduction))

    def _check_sizes(self, sizes, publish):
        require((sizes.left_elements, sizes.right_elements, sizes.cells, sizes.loss_elements, sizes.alignment_elements)
                == (self.inputs["left"].elements, self.inputs["right"].elements, self.diagnostics.elements,
                    self.outputs["loss"].elements, self.diagnostics.elements if publish else 0),
                "unexpected alignment dimensions")
        require(sizes.workspace_bytes == sizes.rolling_bytes + sizes.transition_bytes
                + sizes.adjoint_bytes + sizes.partial_bytes, "unexpected alignment workspace")

    def result(self, loss, report):
        return Alignment(loss, report)
