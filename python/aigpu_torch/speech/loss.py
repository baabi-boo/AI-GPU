# SPDX-License-Identifier: Apache-2.0
"""Native CTC objectives, transcript occupancy and frame derivatives."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math
from typing import NamedTuple

import torch
from torch import nn

from ..kernels.execution import (F32, Floats, Indices, Job, Port, Schedule, U32, U64, active, check,
                                 dims, integer, pointer, pointers, require, scalar, select)
from ..kernels.session import Footprint
from ..nn.base import Bound, boolean
from .transcript import IndexPort, Transcript, frame_lengths


KINDS = ("logits", "log_probs", "projected")
REDUCTIONS = ("none", "sum", "mean", "batch_mean")


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "tokens", "classes", "targets", "blank", "kind",
        "reduction", "flags", "stride", "reserved",
    )] + [("scale", F32), ("cap", F32)]


class _Sizes(ct.Structure):
    _fields_ = [(key, U64) for key in (
        "score_elements", "target_elements", "loss_elements", "upstream_elements",
        "states", "checkpoint_rows", "score_record_bytes", "forward_bytes",
        "reverse_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [("scores", Floats), ("targets", Indices), ("input_lengths", Indices),
                ("target_lengths", Indices), ("first", Indices), ("stop", Indices),
                ("weights", Floats), ("bias", Floats), ("upstream", Floats), ("loss", Floats),
                ("posterior", Floats), ("d_scores", Floats), ("d_weights", Floats), ("d_bias", Floats)]


def _ceil(a, b):
    return (a + b - 1) // b


def checkpoint_stride(tokens):
    """Minimize checkpoint and replay rows, preferring shorter replay on ties."""
    count = integer(tokens, "frames")
    root = math.isqrt(count)
    options = {k for k in (1, 2, 3, root, root + 1) if 1 <= k <= count}
    winner = min(options, key=lambda k: (_ceil(count, k) + max(2, k - 1), k))
    storage = _ceil(count, winner) + max(2, winner - 1)
    if winner <= 3:
        return winner
    # For k >= 3 the sublevel set obeys k*(storage + 1 - k) >= T.
    # Select its first integer member without enumerating all strides.
    lo, hi = 3, winner
    while lo < hi:
        mid = (lo + hi) // 2
        if mid * (storage + 1 - mid) >= count:
            hi = mid
        else:
            lo = mid + 1
    return lo


class Occupancy(NamedTuple):
    loss: torch.Tensor
    posterior: torch.Tensor


def _loss_shape(batch, reduction):
    return (batch,) if reduction == "none" else ()


def _parameters(spec):
    select(spec.kind, KINDS, "score convention")
    integer(spec.blank, "blank", low=0)
    scale = scalar(spec.scale, "logit scale", low=0.)
    check(scale > 0., "logit scale must be positive")
    cap = scalar(spec.cap, "logit cap", low=0.)
    check(spec.kind == "logits" or (scale == 1. and cap == 0.), "only logits accept scale and cap")
    object.__setattr__(spec, "scale", scale)
    object.__setattr__(spec, "cap", cap)


def _features(scores, blank):
    b, t, c = dims(scores, "scores", minimum=3, maximum=3)
    check(blank < c, "blank index exceeds the class count")
    return b, t, c


@dataclass(frozen=True, slots=True)
class CTC:
    """Connectionist temporal classification over [batch, frames, classes]."""

    blank: int = 0
    kind: str = "logits"
    reduction: str = "mean"
    zero_infinity: bool = False
    scale: float = 1.
    cap: float = 0.
    stride: int | None = None

    def __post_init__(self):
        _parameters(self)
        select(self.reduction, REDUCTIONS, "reduction")
        boolean(self.zero_infinity, "zero_infinity")
        if self.stride is not None:
            integer(self.stride, "checkpoint stride")

    def _bind(self, scores, targets, input_lengths, weights, bias, posterior):
        b, t, c = _features(scores, self.blank)
        check(isinstance(targets, Transcript) and targets.batch == b, "incorrect transcript batch")
        check(self.stride is None or self.stride <= t, "checkpoint stride exceeds frame count")
        check(bias is None or self.kind == "logits", "class bias requires logits")
        lengths = frame_lengths(scores, input_lengths)
        values = active(dict(scores=scores, input_lengths=lengths, weights=weights, bias=bias,
                             **targets.to(scores.device).arguments()))
        job = _Objective(self, b, t, c, targets.capacity, frozenset(values), posterior)
        return job, values

    def estimate(self, session, scores, targets, input_lengths=None, *, weights=None, bias=None,
                 posterior=False, gradients=None):
        """Estimate one request. Derivatives recompute the forward without publishing posterior."""
        boolean(posterior, "posterior")
        job, values = self._bind(scores, targets, input_lengths, weights, bias, posterior)
        if gradients is None and not torch.is_grad_enabled():
            gradients = ()
        return job.requested(session, values, gradients)

    def __call__(self, session, scores, targets, input_lengths=None, *, weights=None, bias=None):
        job, values = self._bind(scores, targets, input_lengths, weights, bias, False)
        return job.apply(session, values).output

    def occupancy(self, session, scores, targets, input_lengths=None, *, weights=None, bias=None):
        """Return a differentiable objective and detached, unweighted frame posteriors."""
        job, values = self._bind(scores, targets, input_lengths, weights, bias, True)
        response = job.apply(session, values)
        posterior = response.diagnostics["posterior"].to(scores.device)
        return Occupancy(response.output, posterior)


@dataclass(frozen=True, slots=True)
class _Objective(Job):
    spec: CTC
    batch: int
    time: int
    classes: int
    targets: int
    supplied: frozenset[str]
    publish: bool

    name = "aigpu_ctc"

    @property
    def inputs(self):
        b, t, c = self.batch, self.time, self.classes
        entries = dict(scores=Port((b, t, c)), input_lengths=IndexPort((b,)),
                       target_lengths=IndexPort((b,)), weights=Port((b,)), bias=Port((c,)))
        if self.targets:
            for key in ("targets", "first", "stop"):
                entries[key] = IndexPort((b, self.targets))
        return {name: port for name, port in entries.items() if name in self.supplied}

    @property
    def outputs(self):
        return {"loss": Port(_loss_shape(self.batch, self.spec.reduction))}

    def result_type(self, key, source):
        return torch.float32

    def _shape(self, gradients):
        flags = (int("weights" in self.supplied) | (int("bias" in self.supplied) << 1)
                 | (int("first" in self.supplied) << 2) | (int(self.spec.zero_infinity) << 3))
        if self.publish and not gradients:
            flags |= 16
        for i, name in enumerate(("scores", "weights", "bias")):
            if name in gradients:
                flags |= 32 << i
        stride = 0
        if flags & (16 | 32 | 128):
            stride = self.spec.stride or checkpoint_stride(self.time)
        return _Shape(self.batch, self.time, self.classes, self.targets, self.spec.blank,
                      KINDS.index(self.spec.kind), REDUCTIONS.index(self.spec.reduction),
                      flags, stride, 0, self.spec.scale, self.spec.cap)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 48 and _Shape.scale.offset == 40 and ct.sizeof(_Sizes) == 96
                and ct.sizeof(_Arrays) == 14 * ct.sizeof(ct.c_void_p), "CTC C ABI mismatch")
        protocol = context.protocol(self.name, _Shape, _Sizes, _Arrays)
        shape = self._shape(gradients)
        sizes = protocol.requirements(shape)
        scores = self.inputs["scores"]
        loss = self.outputs["loss"]
        require((sizes.score_elements, sizes.target_elements, sizes.loss_elements,
                 sizes.upstream_elements) == (scores.elements, self.batch * self.targets,
                                              loss.elements, loss.elements if gradients else 0),
                "unexpected CTC input, loss or gradient count")
        rows = _ceil(self.time, shape.stride) if shape.stride else 0
        require(sizes.states == 2 * self.targets + 1 and sizes.checkpoint_rows == rows,
                "invalid CTC checkpoint count")
        require(sizes.workspace_bytes == (sizes.score_record_bytes + sizes.forward_bytes + sizes.reverse_bytes),
                "inconsistent CTC state workspace")
        read, write = self.volumes(gradients)
        if shape.flags & 16:
            write += scores.nbytes
        require(sizes.staging_bytes == write and sizes.device_bytes == sizes.workspace_bytes + read + write,
                "inconsistent CTC staging requirements")
        native = context.native is not None
        scratch = write + (0 if native else sizes.workspace_bytes)
        footprint = Footprint(read, write, scratch, sizes.device_bytes if native else 0)
        return Schedule(footprint, shape, protocol)

    def invoke(self, context, plan, data):
        arrays = _Arrays()
        pointers(arrays, **data.inputs, **data.outputs)
        arrays.upstream = pointer(data.upstream.get("loss"))
        for name, value in data.derivatives.items():
            setattr(arrays, "d_" + name, pointer(value))
        if plan.config.flags & 16:
            posterior = self.inputs["scores"].allocate()
            arrays.posterior = pointer(posterior)
            data.extra["posterior"] = posterior
        plan.protocol.run(plan.config, arrays)


def ctc_loss(session, log_probs, targets, input_lengths, target_lengths, blank=0,
             reduction="mean", zero_infinity=False, *, stride=None):
    """PyTorch convention for time-major log probabilities, including unbatched calls."""
    shape = dims(log_probs, "log probabilities", minimum=2, maximum=3)
    single = len(shape) == 2
    values = log_probs.unsqueeze(0) if single else log_probs.transpose(0, 1)
    check(isinstance(input_lengths, torch.Tensor) and isinstance(target_lengths, torch.Tensor),
          "supply input and target lengths as tensors")
    if single:
        input_lengths = input_lengths.unsqueeze(0) if not input_lengths.ndim else input_lengths
        target_lengths = target_lengths.unsqueeze(0) if not target_lengths.ndim else target_lengths
    check(isinstance(targets, torch.Tensor), "expected padded or concatenated targets")
    constructor = Transcript.concatenated if targets.ndim == 1 else Transcript.padded
    transcript = constructor(targets, target_lengths)
    spec = CTC(blank=blank, kind="projected", reduction=reduction,
               zero_infinity=zero_infinity, stride=stride)
    result = spec(session, values, transcript, input_lengths)
    return result.squeeze(0) if single and reduction == "none" else result


class CTCLoss(Bound, nn.Module):
    """Module form of the time-major loss with a bound B2 session."""

    def __init__(self, session, blank=0, reduction="mean", zero_infinity=False, *, stride=None):
        super().__init__()
        self._bind(session)
        self.spec = CTC(blank=blank, kind="projected", reduction=reduction,
                        zero_infinity=zero_infinity, stride=stride)

    def forward(self, log_probs, targets, input_lengths, target_lengths):
        spec = self.spec
        return ctc_loss(self.session, log_probs, targets, input_lengths, target_lengths, spec.blank,
                        spec.reduction, spec.zero_infinity, stride=spec.stride)

    def extra_repr(self):
        return (f"blank={self.spec.blank}, reduction={self.spec.reduction}, "
                f"zero_infinity={self.spec.zero_infinity}, stride={self.spec.stride}")
