# SPDX-License-Identifier: Apache-2.0
"""Explicit and batch-mined native triplet ranking losses."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, replace
from typing import NamedTuple

import torch
from torch import nn

from ..kernels.execution import (F32, Floats, Indices, Port, U32, U64, active, check, dims, integer,
                                 require, scalar, select)
from ..nn.base import Bound, boolean, factory_options
from .common import DROP, Metadata, Objective, bitmap


_MINING = ("explicit", "hard", "semi", "semi_only")
_DISTANCE = ("squared", "euclidean", "manhattan")
_REDUCTION = ("sum", "mean", "active_mean")
_GRADIENTS = ("input", "metric", "weights", "margin")


class _Shape(ct.Structure):
    _fields_ = ([(k, U32) for k in (
        "rows", "features", "items", "mining", "distance", "reduction", "flags", "gradients")]
        + [("epsilon", F32), ("temperature", F32)])


class _Sizes(ct.Structure):
    _fields_ = [(k, U64) for k in (
        "input_elements", "margin_elements", "label_elements", "tuple_elements", "report_elements",
        "normalization_bytes", "selection_bytes", "incidence_bytes", "adjoint_bytes", "workspace_bytes",
        "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = ([(k, Floats) for k in ("input", "margin", "metric", "weights", "upstream")]
                + [(k, Indices) for k in ("labels", "groups", "tuples")]
                + [("loss", Floats), ("report", Floats)]
                + [("d_" + k, Floats) for k in _GRADIENTS])


class Selection(NamedTuple):
    loss: torch.Tensor
    report: torch.Tensor

    @property
    def indices(self):
        """Selected anchor, positive, negative rows, with -1 denoting missing triples."""
        return self.report[:, :3].long()

    @property
    def valid(self):
        return self.report[:, 0] >= 0.

    @property
    def swapped(self):
        return self.report[:, 3].bool()

    @property
    def distances(self):
        return self.report[:, 4:6]

    @property
    def unweighted(self):
        return self.report[:, 6]

    @property
    def active(self):
        return self.report[:, 7].bool()

    def tuples(self, *, compact=False):
        """Convert the discrete choices into reusable explicit triples."""
        boolean(compact, "compact")
        if compact:
            return self.indices[self.valid]
        return torch.where(self.valid[:, None], self.indices, DROP)

    def summary(self):
        host = self.report.detach().cpu()
        valid = host[:, 0] >= 0.
        selected = host[valid].double()
        denominator = max(len(selected), 1)
        return dict(items=len(host), selected=len(selected), active=int(selected[:, 7].sum()),
                    swapped=int(selected[:, 3].sum()), positive=float(selected[:, 4].sum() / denominator),
                    negative=float(selected[:, 5].sum() / denominator),
                    raw_loss=float(selected[:, 6].sum() / denominator))


@dataclass(frozen=True, slots=True)
class Triplet:
    """Triplet hinge or softplus loss over rows of a single embedding table."""

    mining: str = "hard"
    distance: str = "squared"
    reduction: str = "mean"
    epsilon: float = 0.
    temperature: float = 0.
    strict: bool = False
    swap: bool = False
    max_pairs: int = 1 << 27

    def __post_init__(self):
        select(self.mining, _MINING, "mining policy")
        select(self.distance, _DISTANCE, "distance")
        select(self.reduction, _REDUCTION, "triplet reduction")
        for key in ("epsilon", "temperature"):
            object.__setattr__(self, key, scalar(getattr(self, key), key, low=0.))
        boolean(self.strict, "strict")
        boolean(self.swap, "swap")
        check(not self.strict or self.mining != "explicit", "strict mode requires mining")
        integer(self.max_pairs, "pair budget", high=(1 << 63) - 1)

    def explicit(self):
        """Keep distance, margin and reduction conventions when replaying selections."""
        return replace(self, mining="explicit", strict=False)

    def _bind(self, input, margin, *, labels=None, groups=None, tuples=None, metric=None, weights=None,
              report=False):
        n, d = dims(input, "embeddings", minimum=2, maximum=2)
        if self.mining == "explicit":
            check(labels is None and groups is None, "explicit triples do not take labels or groups")
            count, width = dims(tuples, "triples", minimum=2, maximum=2)
            check(width == 3, "a triple needs three indices")
            comparisons = (3 if self.swap else 2) * count
        else:
            check(labels is not None and tuples is None, "mining needs labels without explicit triples")
            count = n
            comparisons = n * n * (2 if self.swap else 1)
        check(comparisons <= self.max_pairs, "triplet comparisons exceed pair budget")
        boolean(report, "report")
        check(not report or n <= 1 << 24, "reported indices must be exactly representable")
        margin_shape = dims(margin, "margin", minimum=0, maximum=1)
        check(margin_shape in ((), (count,)), "supply a scalar or one margin per item")
        values = active(dict(input=input, margin=margin, metric=metric, weights=weights,
                             labels=labels, groups=groups, tuples=tuples))
        job = _Triplet(self, n, d, count, bool(margin_shape), frozenset(values), report)
        return job, values

    def estimate(self, session, input, margin, *, gradients=None, **options):
        job, values = self._bind(input, margin, **options)
        return job.estimate_request(session, values, gradients)

    def __call__(self, session, input, margin, **options):
        job, values = self._bind(input, margin, **options)
        return job.run(session, values)


@dataclass(frozen=True, slots=True)
class _Triplet(Objective):
    spec: Triplet
    rows: int
    width: int
    count: int
    per_item: bool
    supplied: frozenset[str]
    report: bool

    name = "aigpu_triplet"
    report_name = "report"
    shape_type = _Shape
    sizes_type = _Sizes
    packet_type = _Arrays
    abi = 40, 96, 14

    @property
    def inputs(self):
        n, d, k = self.rows, self.width, self.count
        ports = dict(input=Port((n, d)), margin=Port((k,) if self.per_item else ()),
                     metric=Port((d,)), weights=Port((k,)), labels=Metadata((n,)), groups=Metadata((n,)),
                     tuples=Metadata((k, 3)))
        return {name: p for name, p in ports.items() if name in self.supplied}

    @property
    def diagnostics(self):
        return Port((self.count, 8))

    def _shape(self, gradients, publish):
        s = self.spec
        flags = bitmap(("metric", "weights"), self.supplied) | (int(self.per_item) << 2)
        flags |= (int(s.swap) << 3) | (int("groups" in self.supplied) << 4)
        flags |= (int(s.strict) << 5) | (int(publish) << 6)
        return _Shape(self.rows, self.width, self.count, _MINING.index(s.mining), _DISTANCE.index(s.distance),
                      _REDUCTION.index(s.reduction), flags, bitmap(_GRADIENTS, gradients), s.epsilon, s.temperature)

    def _check_sizes(self, sizes, publish):
        explicit = self.spec.mining == "explicit"
        require((sizes.input_elements, sizes.margin_elements, sizes.label_elements, sizes.tuple_elements,
                 sizes.report_elements) == (self.rows * self.width, self.count if self.per_item else 1,
                                             0 if explicit else self.rows, self.count * 3 if explicit else 0,
                                             self.count * 8 if publish else 0),
                "incorrect triplet buffer dimensions")
        require(sizes.workspace_bytes == sizes.normalization_bytes + sizes.selection_bytes
                + sizes.incidence_bytes + sizes.adjoint_bytes, "incorrect triplet workspace")

    def result(self, loss, report):
        return Selection(loss, report)


class TripletLoss(Bound, nn.Module):
    """Apply a fixed margin to mined or explicit triplets with optional per-call overrides."""

    def __init__(self, session, *, spec=Triplet(), margin=1., device=None):
        super().__init__()
        self._bind(session)
        check(isinstance(spec, Triplet), "expected a triplet specification")
        self.spec = spec
        value = scalar(margin, "margin", low=0.)
        self.register_buffer("margin", torch.tensor(value, **factory_options(device, torch.float32)))

    def forward(self, input, labels=None, *, margin=None, **options):
        value = self.margin if margin is None else margin
        return self.spec(self.session, input, value, labels=labels, **options)

    def aligned(self, anchor, positive, negative, *, margin=None, weights=None, metric=None, report=False):
        """Evaluate corresponding rows of three tensors under the explicit policy."""
        n, d = dims(anchor, "anchor", minimum=2, maximum=2)
        for name, x in (("anchor", anchor), ("positive", positive), ("negative", negative)):
            Port((n, d)).check(x, name, anchor.device)
        integer(3 * n, "packed triplet rows")
        spec = self.spec.explicit()
        check(n * (3 if spec.swap else 2) <= spec.max_pairs, "triplet comparisons exceed pair budget")
        check(not report or 3 * n <= 1 << 24, "reported indices must be exactly representable")
        check(12 * n * d <= self.session.budget.staging_bytes, "packed input exceeds staging budget")
        rows = torch.cat((anchor.float(), positive.float(), negative.float()))
        triples = torch.arange(3 * n, device=rows.device).reshape(3, n).T
        value = self.margin if margin is None else margin
        return spec(self.session, rows, value, tuples=triples, weights=weights, metric=metric, report=report)

    def extra_repr(self):
        return (f"mining={self.spec.mining}, distance={self.spec.distance}, "
                f"reduction={self.spec.reduction}, swap={self.spec.swap}")
