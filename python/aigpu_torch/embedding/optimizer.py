# SPDX-License-Identifier: Apache-2.0
"""Host-side row-wise Adagrad for compact B2 embedding gradients."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import torch

from ..kernels.execution import FLOATS, check, dims, integer, scalar
from ..nn.base import boolean
from ..precision.recipe import exact
from .routing import _dense
from .rows import Rows, _finite, _unique, convert


@dataclass(frozen=True, slots=True)
class Step:
    step: int
    rows: int
    learning_rate: float
    gradient_norm: float
    clip_factor: float

    def as_record(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class _Options:
    lr: float
    lr_decay: float
    eps: float
    initial_accumulator: float
    max_grad_norm: float | None

    def __post_init__(self):
        for name in ("lr", "lr_decay", "initial_accumulator"):
            value = scalar(getattr(self, name), name, low=0.)
            object.__setattr__(self, name, value)
        for name in ("eps", "max_grad_norm"):
            if name == "max_grad_norm" and self.max_grad_norm is None:
                continue
            value = scalar(getattr(self, name), name, low=2.**-149)
            object.__setattr__(self, name, value)


def _weight(weight):
    _dense(weight, "embedding table")
    shape = dims(weight, "embedding table", minimum=2, maximum=2)
    check(weight.dtype in FLOATS and weight.is_leaf and _unique(weight)
          and not weight.is_inference(), "expected a floating leaf with disjoint writable rows")
    return shape


def _gradient(gradient, shape):
    if isinstance(gradient, Rows):
        gradient.validate()
        check(shape == gradient.shape, "gradient table shape mismatch")
        ids = gradient.indices.to(device="cpu", copy=True)
        values = gradient.values.to(device="cpu", dtype=torch.float64)
    else:
        check(type(gradient) is torch.Tensor and gradient.layout == torch.sparse_coo
              and gradient.sparse_dim() == 1 and gradient.dense_dim() == 1
              and gradient.shape == shape and gradient.dtype in FLOATS
              and gradient.device.type == "cpu", "expected a compatible sparse COO gradient")
        # Narrow gradient types can lose a contribution or overflow
        # during coalescing. Promote before combining repeated IDs.
        source = gradient.detach().double().coalesce()
        ids = source.indices()[0].clone()
        values = source.values()
        if ids.numel():
            check(ids[0].item() >= 0 and ids[-1].item() < shape[0]
                  and bool((ids[1:] > ids[:-1]).all()), "invalid sparse gradient IDs")
        _finite(values, "sparse gradient values")
    return ids, values


_MAX_STEPS = (1 << 63) - 1


class RowWiseAdagrad:
    """Keep one FP32 sum of mean squared gradients per vocabulary row.

    Operate on a single leaf. Duplicate IDs must be combined before the
    square. Sparse COO inputs are coalesced, while explicit Rows already
    require distinct indices. All update math runs on CPU in FP64. Read
    and replace only selected rows of a CPU or logical AIGPU table.
    Use a single writer and finish backward before updating the weight.
    """

    def __init__(self, weight, *, lr=.01, lr_decay=0., eps=1e-10,
                 initial_accumulator=0., max_grad_norm=None):
        self._shape = _weight(weight)
        self._weight = weight
        self._options = _Options(lr, lr_decay, eps, initial_accumulator, max_grad_norm)
        self._step = 0
        with torch.inference_mode(False):
            self._sum = torch.full((self._shape[0],), self._options.initial_accumulator,
                                   dtype=torch.float32, device="cpu")

    @property
    def weight(self):
        return self._weight

    @property
    def steps(self):
        return self._step

    @property
    def state_bytes(self):
        return self._sum.nbytes

    @property
    def lr(self):
        return self._options.lr

    @lr.setter
    def lr(self, value):
        self._options = _Options(**dict(asdict(self._options), lr=value))

    def accumulator(self, first=0, stop=None):
        """Return a detached copy, optionally limited to a shard."""
        rows = self._shape[0]
        integer(first, "first row", 0, rows)
        if stop is None:
            stop = rows
        integer(stop, "end row", first, rows)
        return self._sum[first:stop].clone()

    def zero_grad(self, set_to_none=True):
        boolean(set_to_none, "set_to_none")
        if set_to_none:
            self.weight.grad = None
        elif self.weight.grad is not None:
            self.weight.grad.detach_()
            self.weight.grad.zero_()

    def state_dict(self):
        """Checkpoint optimizer options and statistics, excluding the table."""
        return dict(version=1, options=asdict(self._options), shape=self._shape,
                    step=self.steps, accumulator=self.accumulator())

    def load_state_dict(self, data):
        exact(data, ("version", "options", "shape", "step", "accumulator"), "row optimizer state")
        integer(data["version"], "state version", 1, 1)
        check(type(data["shape"]) is tuple and len(data["shape"]) == 2
              and all(type(n) is int for n in data["shape"])
              and data["shape"] == self._shape == _weight(self.weight), "state shape mismatch")
        exact(data["options"], tuple(asdict(self._options)), "row optimizer options")
        options = _Options(**data["options"])
        step = integer(data["step"], "step", 0, _MAX_STEPS)
        values = _dense(data["accumulator"], "accumulator")
        check(values.shape == self._sum.shape and values.dtype == torch.float32
              and not values.requires_grad, "invalid accumulator")
        with torch.inference_mode(False):
            values = values.to(device="cpu", copy=True, memory_format=torch.contiguous_format)
        _finite(values, "accumulator")
        check(bool((values >= options.initial_accumulator).all()), "accumulator below initial value")
        if not step:
            check(bool((values == options.initial_accumulator).all()), "nonzero updates at step zero")
        self._options = options
        self._step = step
        self._sum = values

    def _compute(self, indices, values, lr):
        ids = indices.to(self.weight.device)
        norm = torch.linalg.vector_norm(values).item()
        maximum = self._options.max_grad_norm
        clip = maximum / norm if maximum is not None and norm > maximum else 1.
        if clip != 1.:
            values = values * clip
        current = self._sum.index_select(0, indices)
        squares = values.square().mean(1)
        updated = (current.double() + squares).float()
        _finite(updated, "row accumulator")
        check(not bool(((squares > 0) & (updated == 0)).any()), "row accumulator underflow")
        table = self.weight.index_select(0, ids).to(device="cpu", dtype=torch.float64)
        denominator = updated.double().sqrt().add_(self._options.eps)
        table.addcdiv_(values, denominator[:, None], value=-lr)
        _finite(table, "updated table")
        table = convert(table, self.weight.device, self.weight.dtype, "updated table")
        report = Step(self.steps + 1, indices.numel(), lr, norm, clip)
        return ids, updated, table, report

    @torch.no_grad()
    def step(self, gradient=None):
        """Update from explicit Rows, a sparse COO tensor or the leaf's .grad.

        Missing and empty gradients do not advance the decay schedule.
        A rejected gradient leaves both the weight and statistics intact.
        """
        check(self._shape == _weight(self.weight), "embedding table shape changed")
        if gradient is None:
            gradient = self.weight.grad
        options = self._options
        lr = options.lr / (1. + self.steps * options.lr_decay)
        if gradient is None:
            return Step(self.steps, 0, lr, 0., 1.)
        indices, values = _gradient(gradient, self._shape)
        if not indices.numel():
            return Step(self.steps, 0, lr, 0., 1.)
        check(self.steps < _MAX_STEPS, "row optimizer exhausted step counter")
        ids, updated, table, report = self._compute(indices, values, lr)
        self.weight.index_copy_(0, ids, table)
        self._sum.index_copy_(0, indices, updated)
        self._step = report.step
        return report
