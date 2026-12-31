# SPDX-License-Identifier: Apache-2.0
"""Directional and symmetric contrastive losses without a materialized pair matrix."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from typing import NamedTuple

import torch

from ..kernels.execution import (F32, Floats, Indices, Port, U32, U64, active, check, dims, integer,
                                 require, scalar, select)
from ..nn.base import boolean
from .common import Metadata, Objective, bitmap


_SIMILARITIES = ("dot", "cosine", "distance")
_GRADIENTS = ("left", "right", "scale", "metric", "left_bias", "right_bias", "left_weight", "right_weight")
_FLAGS = ("left_ids", "left_bias", "right_bias", "left_weight", "right_weight", "metric")


class _Shape(ct.Structure):
    _fields_ = ([(k, U32) for k in ("left_rows", "right_rows", "features", "similarity", "flags", "gradients")]
                + [(k, F32) for k in ("left_factor", "right_factor", "epsilon", "smoothing", "margin")]
                + [("reserved", U32)])


class _Sizes(ct.Structure):
    _fields_ = [(k, U64) for k in (
        "left_elements", "right_elements", "rows", "pairs", "statistics_elements", "normalization_bytes",
        "partition_bytes", "adjoint_bytes", "partial_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = ([(k, Floats) for k in (*_GRADIENTS, "upstream")]
                + [("left_ids", Indices), ("right_ids", Indices), ("loss", Floats), ("statistics", Floats)]
                + [("d_" + k, Floats) for k in _GRADIENTS])


@dataclass(frozen=True, slots=True, eq=False)
class Direction:
    """One row per anchor. Unmatched rows have zero rank and are omitted from means."""

    data: torch.Tensor

    def __post_init__(self):
        _, width = dims(self.data, "retrieval statistics", minimum=2, maximum=2)
        check(width == 6 and self.data.dtype == torch.float32 and not self.data.requires_grad,
              "expected six detached float columns")

    @property
    def loss(self):
        return self.data[:, 0]

    @property
    def positives(self):
        return self.data[:, 1].long()

    @property
    def winner(self):
        return self.data[:, 2].long()

    @property
    def confidence(self):
        return self.data[:, 3]

    @property
    def mass(self):
        return self.data[:, 4]

    @property
    def rank(self):
        return self.data[:, 5].long()

    @property
    def matched(self):
        return self.data[:, 1] > 0.

    def _mean(self, values):
        mask = self.matched
        return torch.where(mask, values.double(), 0.).sum() / mask.sum().clamp_min(1)

    def recall(self, k=1):
        """Fraction of matched queries with any positive among the k best candidates."""
        integer(k, "cutoff")
        return self._mean(self.rank <= k)

    def reciprocal_rank(self):
        return self._mean(self.data[:, 5].double().clamp_min(1.).reciprocal())

    def summary(self, cutoffs=(1, 5, 10)):
        """Aggregate unweighted metrics on the host."""
        host = Direction(self.data.cpu())
        return dict(rows=len(host.data), matched=int(host.matched.sum()),
                    mean_loss=float(host._mean(host.loss)), mean_positive_mass=float(host._mean(host.mass)),
                    mean_reciprocal_rank=float(host.reciprocal_rank()),
                    recall={k: float(host.recall(k)) for k in cutoffs})


class Retrieval(NamedTuple):
    loss: torch.Tensor
    left: Direction
    right: Direction


@dataclass(frozen=True, slots=True)
class Contrast:
    """Match two embedding banks by equal IDs or the diagonal.

    Candidate bias is added after the scale. Positive margin affects
    retrieval diagnostics as well as training. The default reduction
    uses the number of matched anchors in each direction independently.
    """

    similarity: str = "cosine"
    positives: str = "uniform"
    reduction: str = "mean"
    left_factor: float = .5
    right_factor: float = .5
    epsilon: float | None = None
    smoothing: float = 0.
    margin: float = 0.
    strict: bool = False
    max_pairs: int = 1 << 28

    def __post_init__(self):
        select(self.similarity, _SIMILARITIES, "similarity")
        select(self.positives, ("uniform", "set"), "positive target")
        select(self.reduction, ("mean", "sum"), "direction reduction")
        boolean(self.strict, "strict")
        integer(self.max_pairs, "pair budget", high=(1 << 63) - 1)
        for k in ("left_factor", "right_factor", "margin"):
            object.__setattr__(self, k, scalar(getattr(self, k), k, low=0.))
        check(self.left_factor or self.right_factor, "at least one direction needs a positive coefficient")
        object.__setattr__(self, "smoothing", scalar(self.smoothing, "label smoothing", low=0., high=1.))
        epsilon = self.epsilon
        if epsilon is None:
            epsilon = 1.e-8 if self.similarity == "cosine" else 0.
        epsilon = scalar(epsilon, "epsilon", low=0.)
        check(bool(epsilon) == (self.similarity == "cosine"), "only cosine requires positive epsilon")
        object.__setattr__(self, "epsilon", epsilon)

    def _bind(self, left, right, scale, *, left_ids=None, right_ids=None, left_bias=None, right_bias=None,
              left_weight=None, right_weight=None, metric=None, report=False):
        n, d = dims(left, "left bank", minimum=2, maximum=2)
        m, other = dims(right, "right bank", minimum=2, maximum=2)
        check(d == other, "embedding widths differ")
        check(n * m <= self.max_pairs, "requested comparisons exceed pair budget")
        boolean(report, "report")
        check(not report or max(n, m) <= 1 << 24, "statistics require exactly representable row indices")
        check((left_ids is None) == (right_ids is None), "supply both sets of IDs")
        check(left_ids is not None or n == m, "a rectangular comparison requires both sets of IDs")
        values = active(dict(left=left, right=right, scale=scale, left_ids=left_ids, right_ids=right_ids,
                             left_bias=left_bias, right_bias=right_bias, left_weight=left_weight,
                             right_weight=right_weight, metric=metric))
        check("scale" in values, "supply a positive scalar scale tensor")
        return _Contrast(self, n, m, d, frozenset(values), report), values

    def estimate(self, session, left, right, scale, *, gradients=None, **options):
        job, args = self._bind(left, right, scale, **options)
        return job.estimate_request(session, args, gradients)

    def __call__(self, session, left, right, scale, **options):
        job, args = self._bind(left, right, scale, **options)
        return job.run(session, args)


@dataclass(frozen=True, slots=True)
class _Contrast(Objective):
    spec: Contrast
    left: int
    right: int
    width: int
    supplied: frozenset[str]
    report: bool

    name = "aigpu_contrast"
    report_name = "statistics"
    shape_type = _Shape
    sizes_type = _Sizes
    packet_type = _Arrays
    abi = 48, 96, 21

    @property
    def inputs(self):
        ports = {"left": Port((self.left, self.width)), "right": Port((self.right, self.width)),
                 "scale": Port(()), "metric": Port((self.width,))}
        for name, size in (("left", self.left), ("right", self.right)):
            ports[name + "_ids"] = Metadata((size,))
            ports[name + "_weight"] = Port((size,))
            ports[name + "_bias"] = Port((size,))
        return {k: v for k, v in ports.items() if k in self.supplied}

    @property
    def diagnostics(self):
        return Port((self.left + self.right, 6))

    def _shape(self, gradients, publish):
        s = self.spec
        flags = bitmap(_FLAGS, self.supplied) | (int(publish) << 6)
        flags |= int(s.reduction == "sum") << 7
        flags |= int(s.positives == "set") << 8
        flags |= int(s.strict) << 9
        return _Shape(self.left, self.right, self.width, _SIMILARITIES.index(s.similarity), flags,
                      bitmap(_GRADIENTS, gradients), s.left_factor, s.right_factor, s.epsilon, s.smoothing, s.margin)

    def _check_sizes(self, sizes, publish):
        require((sizes.left_elements, sizes.right_elements, sizes.rows, sizes.pairs)
                == (self.left * self.width, self.right * self.width, self.left + self.right, self.left * self.right),
                "unexpected contrastive dimensions")
        require(sizes.statistics_elements == (self.diagnostics.elements if publish else 0),
                "unexpected contrastive statistics extent")
        require(sizes.workspace_bytes == sizes.normalization_bytes + sizes.partition_bytes
                + sizes.adjoint_bytes + sizes.partial_bytes, "inconsistent contrastive workspace")

    def result(self, loss, report):
        return Retrieval(loss, Direction(report[:self.left]), Direction(report[self.left:]))
