# SPDX-License-Identifier: Apache-2.0
"""Temperature learning, paired projection heads and detached memory-bank negatives."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import NamedTuple

import torch
from torch import nn
from torch.nn import functional as F

from ..kernels.execution import FLOATS, Port, check, dims, integer, scalar
from ..nn import Linear
from ..nn.base import Bound, boolean, factory_options
from .common import DROP, NEGATIVE, Metadata
from .contrast import Contrast


class Embeddings(NamedTuple):
    left: torch.Tensor
    right: torch.Tensor


def _layout(left, right, width):
    n, d = dims(left, "left embeddings", minimum=2, maximum=2)
    m, e = dims(right, "right embeddings", minimum=2, maximum=2)
    check(d == e == width, "embedding widths disagree")
    check(left.dtype in FLOATS and right.dtype in FLOATS, "expected floating embeddings")
    check(left.device == right.device and left.device.type in ("cpu", "aigpu"), "embedding devices disagree")
    return n, m


class ContrastiveLoss(Bound, nn.Module):
    """Native pair objective with an optional learned temperature and diagonal metric."""

    def __init__(self, session, width, *, spec=Contrast(), temperature=.07, max_scale=100.,
                 learn_scale=True, learn_metric=False, device=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "embedding width")
        check(isinstance(spec, Contrast), "expected contrastive loss settings")
        self.spec = spec
        opts = factory_options(device, torch.float32)
        t = scalar(temperature, "temperature", low=0.)
        limit = scalar(max_scale, "maximum logit scale", low=0.)
        check(t > 0. and limit > 0. and 1. / t <= limit * (1. + 1.e-7),
              "temperature must be positive with inverse at most max_scale")
        self.max_scale = limit
        start = torch.tensor(-math.log(t), **opts)
        if boolean(learn_scale, "learn_scale"):
            self.log_scale = nn.Parameter(start)
        else:
            self.register_buffer("log_scale", start)
        if boolean(learn_metric, "learn_metric"):
            init = math.log(math.expm1(1.))
            self.raw_metric = nn.Parameter(torch.full((width,), init, **opts))
        else:
            self.register_parameter("raw_metric", None)

    @property
    def scale(self):
        lo = math.ldexp(1., -149)
        # Clamp before the exponential to avoid an infinite derivative
        # times a zero gradient. Evaluate the upper endpoint in FP64.
        value = self.log_scale.double().clamp_min(math.log(lo)).clamp_max(math.log(self.max_scale))
        return value.exp().float()

    @property
    def metric(self):
        return None if self.raw_metric is None else F.softplus(self.raw_metric.float())

    def _validate(self, left, right):
        n, m = _layout(left, right, self.width)
        check(n * m <= self.spec.max_pairs, "comparison exceeds pair budget")
        check(self.log_scale.device == left.device, "move the loss module to the embedding device")

    def forward(self, left, right, **options):
        self._validate(left, right)
        return self.spec(self.session, left, right, self.scale, metric=self.metric, **options)

    def estimate(self, left, right, **options):
        self._validate(left, right)
        return self.spec.estimate(self.session, left, right, self.scale, metric=self.metric, **options)

    def extra_repr(self):
        return (f"width={self.width}, similarity={self.spec.similarity}, max_scale={self.max_scale}, "
                f"learn_metric={self.raw_metric is not None}")


class PairedProjection(Bound, nn.Module):
    """Two native linear projections with an optional shared embedding map."""

    def __init__(self, session, left_width, right_width, width, *, tied=False, bias=False,
                 device=None, dtype=None, **objective):
        super().__init__()
        self._bind(session)
        self.left_width = integer(left_width, "left input size")
        self.right_width = integer(right_width, "right input size")
        self.tied = boolean(tied, "tied")
        check(not tied or left_width == right_width, "a tied projection requires equal input widths")
        opts = factory_options(device, dtype)
        self.objective = ContrastiveLoss(session, width, device=device, **objective)
        self.left = Linear(session, left_width, width, bias=boolean(bias, "bias"), **opts)
        self.right = None if tied else Linear(session, right_width, width, bias=bias, **opts)

    def encode(self, left, right):
        n, d = dims(left, "left features", minimum=2, maximum=2)
        m, e = dims(right, "right features", minimum=2, maximum=2)
        check(d == self.left_width and e == self.right_width, "wrong feature dimensions")
        check(n * m <= self.objective.spec.max_pairs, "comparison exceeds pair budget")
        Port((n, d)).check(left, "left features", self.left.weight.device)
        Port((m, e)).check(right, "right features", self.left.weight.device)
        mapping = self.left if self.tied else self.right
        if self.tied and self.left.weight.dtype != torch.float32:
            # Share one FP32 cast so opposing tower derivatives combine
            # before they are narrowed back to the parameter dtype.
            from ..kernels import linear
            weight = self.left.weight.float()
            bias = self.left.bias.float() if self.left.bias is not None else None
            return Embeddings(linear(self.session, left.float(), weight, bias),
                              linear(self.session, right.float(), weight, bias))
        return Embeddings(self.left(left), mapping(right))

    def forward(self, left, right, **options):
        return self.objective(*self.encode(left, right), **options)


@dataclass(frozen=True, slots=True, eq=False)
class Snapshot:
    """Oldest-first embeddings and optional class IDs, detached from their producing graph."""

    values: torch.Tensor
    ids: torch.Tensor

    @property
    def size(self):
        return self.values.shape[0]


class MemoryBank(nn.Module):
    """FIFO for past candidates, with explicit updates after a successful training step.

    Keep one writer per bank. The active loss always reads a copy of
    the selected entries, so later updates do not invalidate backward.
    """

    def __init__(self, capacity, width, *, max_bytes=1 << 28, device=None):
        super().__init__()
        self.capacity = integer(capacity, "capacity")
        self.width = integer(width, "embedding width")
        self.max_bytes = integer(max_bytes, "memory bank budget", high=(1 << 63) - 1)
        check(capacity * (width * 4 + 8) + 16 <= max_bytes, "memory bank exceeds budget")
        opts = factory_options(device, torch.float32)
        self.register_buffer("vectors", torch.zeros(capacity, width, **opts))
        self.register_buffer("ids", torch.full((capacity,), DROP, dtype=torch.long, device=device))
        self.register_buffer("cursor", torch.zeros(2, dtype=torch.long, device=device))

    def _positions(self):
        check(self.vectors.dtype == torch.float32, "memory bank storage requires FP32")
        start, size = self.cursor.cpu().tolist()
        check(0 <= start < self.capacity and 0 <= size <= self.capacity, "invalid memory bank cursor")
        check(start == 0 or size == self.capacity, "a partially filled bank starts at zero")
        return start, size

    def __len__(self):
        return self._positions()[1]

    @torch.no_grad()
    def clear(self):
        self.cursor.zero_()
        self.vectors.zero_()
        self.ids.fill_(DROP)

    @torch.no_grad()
    def snapshot(self, maximum=None):
        """Select the newest entries while preserving their insertion order."""
        start, size = self._positions()
        if maximum is not None:
            keep = min(size, integer(maximum, "maximum candidates", low=0))
            start = (start + size - keep) % self.capacity
            size = keep
        rows = (torch.arange(size, device=self.vectors.device) + start) % self.capacity
        return Snapshot(self.vectors.index_select(0, rows), self.ids.index_select(0, rows))

    @torch.no_grad()
    def push(self, values, ids=None):
        """Append a batch of finite vectors. Rows marked DROP are omitted."""
        start, size = self._positions()
        n, d = dims(values, "new embeddings", minimum=2, maximum=2)
        check(d == self.width and n * (4 * d + 8) <= self.max_bytes, "incompatible update or batch too large")
        Port((n, d)).check(values, "new embeddings", self.vectors.device)
        if ids is None:
            keys = torch.full((n,), NEGATIVE, device=values.device, dtype=torch.long)
        else:
            Metadata((n,)).check(ids, "new IDs", values.device)
            keys = ids.to(device=values.device, dtype=torch.long, copy=True)
            check(bool(((keys >= 0) & (keys <= DROP)).all()), "IDs must fit uint32")
        keep = (keys != DROP).nonzero(as_tuple=True)[0]
        count = len(keep)
        if not count:
            return
        # Reject invalid source rows even when the same update would
        # immediately evict them. Explicitly dropped padding is ignored.
        for first in range(0, max(0, count - self.capacity), self.capacity):
            stop = min(first + self.capacity, count - self.capacity)
            block = values.index_select(0, keep[first:stop])
            check(bool(block.isfinite().all()), "nonfinite memory bank row")
        keep = keep[-self.capacity:]
        x = values.index_select(0, keep).float()
        check(bool(x.isfinite().all()), "nonfinite memory bank row")
        selected = keys.index_select(0, keep)
        # Skip any prefix evicted by this same update before computing
        # write offsets. Each storage index is touched at most once.
        first = start + size + count - len(keep)
        rows = (torch.arange(len(keep), device=values.device) + first) % self.capacity
        new_start = (start + max(0, size + count - self.capacity)) % self.capacity
        next_cursor = self.cursor.new_tensor((new_start, min(self.capacity, size + count)))
        self.vectors.index_copy_(0, rows, x)
        self.ids.index_copy_(0, rows, selected)
        self.cursor.copy_(next_cursor)

    def forward(self, objective, queries, candidates, *, query_ids=None, candidate_ids=None,
                maximum=None, weights=None, report=False):
        """Extend the right bank for a left-to-right loss without training past candidates."""
        check(isinstance(objective, ContrastiveLoss) and objective.width == self.width,
              "incompatible contrastive loss")
        check(objective.spec.right_factor == 0., "queued candidates require left-to-right training")
        n, m = _layout(queries, candidates, self.width)
        check(queries.device == self.vectors.device, "device differs from memory bank")
        check((query_ids is None) == (candidate_ids is None), "supply both query and candidate IDs")
        size = len(self)
        if maximum is not None:
            size = min(size, integer(maximum, "maximum candidates", low=0))
        check(n * (m + size) <= objective.spec.max_pairs, "extended bank exceeds pair budget")
        check((m + size) * (self.width * 4 + 8) <= self.max_bytes, "extended bank exceeds memory limit")
        memory = self.snapshot(size)
        if query_ids is None:
            check(n == m, "implicit diagonal requires paired inputs")
            query_ids = torch.arange(n, device=queries.device)
            live = query_ids
            past = torch.full_like(memory.ids, NEGATIVE)
        else:
            Metadata((n,)).check(query_ids, "query IDs", queries.device)
            Metadata((m,)).check(candidate_ids, "candidate IDs", candidates.device)
            live = candidate_ids.to(device=queries.device, dtype=torch.long)
            past = memory.ids
        ids = torch.cat((live, past))
        bank = torch.cat((candidates.float(), memory.values))
        return objective(queries, bank, left_ids=query_ids, right_ids=ids, left_weight=weights, report=report)

    def extra_repr(self):
        return f"capacity={self.capacity}, width={self.width}, max_bytes={self.max_bytes}"
