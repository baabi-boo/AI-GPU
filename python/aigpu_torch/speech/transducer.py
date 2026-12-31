# SPDX-License-Identifier: Apache-2.0
"""Direct and fused joint RNN transducer objectives on the B2 kernel session."""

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
from ..nn.base import Bound, boolean, factory_options, optional, parameter
from .loss import KINDS, REDUCTIONS, _ceil, _loss_shape, _parameters
from .transcript import IndexPort, Transcript, frame_lengths


_ACTIVATIONS = ("linear", "tanh", "relu", "silu")
_DIFFERENTIABLE = ("scores", "encoder", "predictor", "projection", "joint_bias", "bias", "weights")


class _Shape(ct.Structure):
    _fields_ = [(k, U32) for k in (
        "batches", "tokens", "classes", "targets", "hidden", "blank", "kind", "activation",
        "reduction", "flags", "gradients", "stride",
    )] + [("scale", F32), ("cap", F32), ("delay", F32), ("reserved", U32)]


class _Sizes(ct.Structure):
    _fields_ = [(k, U64) for k in (
        "cells", "score_elements", "encoder_elements", "predictor_elements", "projection_elements",
        "target_elements", "loss_elements", "upstream_elements", "checkpoint_rows", "lattice_bytes",
        "joint_bytes", "adjoint_bytes", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = ([(k, Floats) for k in _DIFFERENTIABLE]
                + [("upstream", Floats), ("targets", Indices), ("input_lengths", Indices),
                   ("target_lengths", Indices), ("first", Indices), ("stop", Indices),
                   ("loss", Floats), ("blank_posterior", Floats), ("label_posterior", Floats)]
                + [("d_" + k, Floats) for k in _DIFFERENTIABLE])


def replay_stride(frames):
    """Minimize checkpoint rows plus max(2, stride) replay rows with shorter replay on ties."""
    t = integer(frames, "frames")
    if t <= 2:
        return t
    mid = math.isqrt(t)
    cost = min(k + _ceil(t, k) for k in (max(mid, 2), mid + 1))
    # Pick the smallest integer k with k*(cost-k) >= t.
    k = max(2, (cost - math.isqrt(cost * cost - 4 * t)) // 2)
    return k if k * (cost - k) >= t else k + 1


class Edges(NamedTuple):
    """Unweighted posterior probabilities for the two transitions at each lattice cell."""

    loss: torch.Tensor
    blank: torch.Tensor
    label: torch.Tensor

    @property
    def visits(self):
        """Probability of reaching the lattice site before taking a step."""
        return self.blank + self.label

    def emission_times(self):
        """Expected zero-based label frame. Missing or padded emissions receive -1."""
        mass = self.label[:, :, :-1]
        time = torch.arange(mass.shape[1], device=mass.device, dtype=torch.float32)
        total = mass.sum(dim=1)
        average = (mass * time[None, :, None]).sum(dim=1) / total.clamp_min(torch.finfo(torch.float32).tiny)
        return torch.where(total > 0., average, -1.)

    def emission_windows(self, coverage=.95):
        """Central equal-tail intervals per target, using [0,0) for missing labels."""
        value = scalar(coverage, "coverage", low=0., high=1.)
        check(value > 0., "coverage must be positive")
        prob = self.label[:, :, :-1].double()
        prefix = prob.cumsum(dim=1)
        mass = prefix[:, -1, :]
        # At each internal cut use the same two partial sums to decide
        # which tail can be discarded. Separately rounded estimates of
        # total mass can otherwise remove both sides of a median tie.
        before = prefix[:, :-1]
        after = prob.flip(1).cumsum(dim=1).flip(1)[:, 1:]
        if value == 1.:
            discard_left = before == 0.
            discard_right = after == 0.
        else:
            remaining = mass[:, None, :] * value
            margin = after - before
            discard_left = margin >= remaining
            discard_right = margin <= -remaining
        left = discard_left.sum(dim=1)
        right = prob.shape[1] - discard_right.sum(dim=1)
        return torch.where(mass > 0., left, 0), torch.where(mass > 0., right, 0)

    def expected_delays(self, lengths):
        """Expected sum of the normalized frame penalties used in the loss."""
        times = self.emission_times()
        check(isinstance(lengths, torch.Tensor) and lengths.shape == (times.shape[0],)
              and lengths.dtype in (torch.int32, torch.int64, torch.uint32), "incorrect lengths")
        steps = lengths.to(device=times.device, dtype=torch.long)
        check(bool(((steps >= 0) & (steps <= self.blank.shape[1])).all()), "invalid length")
        return times.clamp_min(0.).sum(dim=1) / (steps - 1).clamp_min(1)


@dataclass(frozen=True, slots=True)
class Transducer:
    """A transducer lattice over direct scores or additive joint features.

    Predictor column zero corresponds to the start token. At column u
    the prefix has u labels and the next emission, if any, appends
    target u. Every complete path ends in a blank.
    """

    blank: int = 0
    kind: str = "logits"
    reduction: str = "mean"
    zero_infinity: bool = False
    scale: float = 1.
    cap: float = 0.
    delay: float = 0.
    stride: int | None = None

    def __post_init__(self):
        _parameters(self)
        boolean(self.zero_infinity, "zero_infinity")
        select(self.reduction, REDUCTIONS, "reduction")
        object.__setattr__(self, "delay", scalar(self.delay, "delay penalty", low=0.))
        if self.stride is not None:
            integer(self.stride, "checkpoint stride")

    def _bind(self, targets, input_lengths, activation, posterior, values):
        boolean(posterior, "posterior")
        select(activation, _ACTIVATIONS, "joint activation")
        check(isinstance(targets, Transcript), "expected transcript targets")
        scores = values.get("scores")
        if scores is not None:
            b, t, u, c = dims(scores, "scores", minimum=4, maximum=4)
            h = 0
            anchor = scores[:, :, 0]
            check(self.kind == "logits" or "bias" not in values, "bias requires logits")
        else:
            check(self.kind == "logits", "fused joint requires logits")
            anchor = values.get("encoder")
            b, t, h = dims(anchor, "encoder", minimum=3, maximum=3)
            n, u, d = dims(values.get("predictor"), "predictor", minimum=3, maximum=3)
            c, width = dims(values.get("projection"), "projection", minimum=2, maximum=2)
            check(n == b and d == h and width == h, "incompatible joint extents")
        check(targets.batch == b and targets.capacity + 1 == u, "prediction dimensions differ from targets")
        check(self.blank < c, "blank index exceeds class count")
        check(self.stride is None or self.stride <= t, "replay stride exceeds frames")
        values.update(input_lengths=frame_lengths(anchor, input_lengths), **targets.to(anchor.device).arguments())
        return _Lattice(self, b, t, u - 1, c, h, activation, frozenset(values), posterior), values

    def _direct(self, scores, targets, input_lengths, weights, bias, posterior):
        values = active(dict(scores=scores, weights=weights, bias=bias))
        check("scores" in values, "scores required")
        return self._bind(targets, input_lengths, "linear", posterior, values)

    def _joint(self, encoder, predictor, projection, targets, input_lengths, activation,
               joint_bias, weights, bias, posterior):
        values = active(dict(encoder=encoder, predictor=predictor, projection=projection,
                             joint_bias=joint_bias, weights=weights, bias=bias))
        return self._bind(targets, input_lengths, activation, posterior, values)

    def estimate(self, session, scores, targets, input_lengths=None, *,
                 weights=None, bias=None, posterior=False, gradients=None):
        job, values = self._direct(scores, targets, input_lengths, weights, bias, posterior)
        return job.measure(session, values, gradients)

    def __call__(self, session, scores, targets, input_lengths=None, *, weights=None, bias=None, posterior=False):
        job, values = self._direct(scores, targets, input_lengths, weights, bias, posterior)
        return job.result(session, values)

    def estimate_joint(self, session, encoder, predictor, projection, targets, input_lengths=None, *,
                       activation="tanh", joint_bias=None, weights=None, bias=None,
                       posterior=False, gradients=None):
        job, values = self._joint(encoder, predictor, projection, targets, input_lengths,
                                  activation, joint_bias, weights, bias, posterior)
        return job.measure(session, values, gradients)

    def joint(self, session, encoder, predictor, projection, targets, input_lengths=None, *,
              activation="tanh", joint_bias=None, weights=None, bias=None, posterior=False):
        """Fuse joint activation, class projection and lattice without dense [B,T,U,C] scores."""
        job, values = self._joint(encoder, predictor, projection, targets, input_lengths,
                                  activation, joint_bias, weights, bias, posterior)
        return job.result(session, values)


@dataclass(frozen=True, slots=True)
class _Lattice(Job):
    spec: Transducer
    batch: int
    time: int
    targets: int
    classes: int
    hidden: int
    activation: str
    supplied: frozenset[str]
    publish: bool

    name = "aigpu_rnnt"

    @property
    def inputs(self):
        b, t, h, c, s = self.batch, self.time, self.hidden, self.classes, self.targets
        entries = dict(input_lengths=IndexPort((b,)), target_lengths=IndexPort((b,)),
                       bias=Port((c,)), weights=Port((b,)))
        if h:
            entries.update(encoder=Port((b, t, h)), predictor=Port((b, s + 1, h)),
                           projection=Port((c, h)), joint_bias=Port((h,)))
        else:
            entries["scores"] = Port((b, t, s + 1, c))
        if s:
            for key in ("targets", "first", "stop"):
                entries[key] = IndexPort((b, s))
        return {k: port for k, port in entries.items() if k in self.supplied}

    @property
    def outputs(self):
        return {"loss": Port(_loss_shape(self.batch, self.spec.reduction))}

    @property
    def posterior_port(self):
        return Port((self.batch, self.time, self.targets + 1), differentiable=False)

    def result_type(self, key, source):
        return torch.float32

    def measure(self, session, values, gradients):
        if gradients is None and not torch.is_grad_enabled():
            gradients = ()
        return self.requested(session, values, gradients)

    def result(self, session, values):
        response = self.apply(session, values)
        if not self.publish:
            return response.output
        device = response.output.device
        return Edges(response.output, response.diagnostics["blank"].to(device),
                     response.diagnostics["label"].to(device))

    def _shape(self, gradients):
        flags = (int("weights" in self.supplied) | (int("bias" in self.supplied) << 1)
                 | (int("joint_bias" in self.supplied) << 2) | (int("first" in self.supplied) << 3)
                 | (int(self.spec.zero_infinity) << 4))
        if self.publish and not gradients:
            flags |= 32
        mask = sum(1 << n for n, k in enumerate(_DIFFERENTIABLE) if k in gradients)
        stride = 0
        if flags & 32 or mask & 63:
            stride = self.spec.stride or replay_stride(self.time)
        kind = 3 if self.hidden else KINDS.index(self.spec.kind)
        return _Shape(self.batch, self.time, self.classes, self.targets, self.hidden, self.spec.blank,
                      kind, _ACTIVATIONS.index(self.activation), REDUCTIONS.index(self.spec.reduction),
                      flags, mask, stride, self.spec.scale, self.spec.cap, self.spec.delay, 0)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 64 and _Shape.scale.offset == 48 and ct.sizeof(_Sizes) == 120
                and ct.sizeof(_Arrays) == 23 * ct.sizeof(ct.c_void_p), "transducer C ABI mismatch")
        protocol = context.protocol(self.name, _Shape, _Sizes, _Arrays)
        shape = self._shape(gradients)
        sizes = protocol.requirements(shape)
        inputs = self.inputs
        for key in ("scores", "encoder", "predictor", "projection", "targets"):
            field = key.rstrip("s") + "_elements"
            require(getattr(sizes, field) == (inputs[key].elements if key in inputs else 0),
                    f"invalid transducer input extent for {key}")
        n = self.outputs["loss"].elements
        require((sizes.cells, sizes.loss_elements, sizes.upstream_elements) ==
                (self.posterior_port.elements, n, n if gradients else 0), "inconsistent transducer extents")
        require(sizes.checkpoint_rows == (_ceil(self.time, shape.stride) if shape.stride else 0),
                "inconsistent transducer state count")
        require(sizes.workspace_bytes == sizes.lattice_bytes + sizes.joint_bytes + sizes.adjoint_bytes,
                "inconsistent transducer workspace")
        read, write = self.volumes(gradients)
        if shape.flags & 32:
            write += 2 * self.posterior_port.nbytes
        require(write == sizes.staging_bytes and sizes.device_bytes == read + write + sizes.workspace_bytes,
                "inconsistent transducer staging requirements")
        native = context.native is not None
        footprint = Footprint(read, write, write if native else write + sizes.workspace_bytes,
                              sizes.device_bytes if native else 0)
        return Schedule(footprint, shape, protocol)

    def invoke(self, context, plan, data):
        arrays = _Arrays()
        pointers(arrays, **data.inputs, **data.outputs)
        arrays.upstream = pointer(data.upstream.get("loss"))
        for key, value in data.derivatives.items():
            setattr(arrays, "d_" + key, pointer(value))
        if plan.config.flags & 32:
            for key in ("blank", "label"):
                values = self.posterior_port.allocate()
                setattr(arrays, key + "_posterior", pointer(values))
                data.extra[key] = values
        plan.protocol.run(plan.config, arrays)


class Joiner(Bound, nn.Module):
    """Learnable fusion of frame and predictor representations for transducer training."""

    def __init__(self, session, hidden_size, classes, *, spec=Transducer(), activation="tanh",
                 bias=True, joint_bias=False, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.hidden_size = integer(hidden_size, "joint hidden width")
        self.classes = integer(classes, "class count")
        check(isinstance(spec, Transducer) and spec.kind == "logits" and spec.blank < classes,
              "incompatible joint objective")
        self.spec = spec
        select(activation, _ACTIVATIONS, "activation")
        self.activation = activation
        opts = factory_options(device, dtype)
        self.projection = parameter((classes, hidden_size), opts)
        optional(self, "joint_bias", (hidden_size,), opts, boolean(joint_bias, "joint_bias"))
        optional(self, "bias", (classes,), opts, boolean(bias, "bias"))
        self.reset_parameters()

    def reset_parameters(self):
        nn.init.kaiming_uniform_(self.projection, a=math.sqrt(5))
        if self.bias is not None:
            nn.init.zeros_(self.bias)
        if self.joint_bias is not None:
            nn.init.zeros_(self.joint_bias)

    def _parameters_for_call(self):
        return dict(activation=self.activation, bias=self.bias, joint_bias=self.joint_bias)

    def forward(self, encoder, predictor, targets, input_lengths=None, *, weights=None, posterior=False):
        return self.spec.joint(self.session, encoder, predictor, self.projection, targets, input_lengths,
                               weights=weights, posterior=posterior, **self._parameters_for_call())

    def estimate(self, encoder, predictor, targets, input_lengths=None, *,
                 weights=None, posterior=False, gradients=None):
        return self.spec.estimate_joint(self.session, encoder, predictor, self.projection, targets, input_lengths,
                                        weights=weights, posterior=posterior, gradients=gradients,
                                        **self._parameters_for_call())

    def extra_repr(self):
        return (f"hidden_size={self.hidden_size}, classes={self.classes}, activation={self.activation}, "
                f"bias={self.bias is not None}, joint_bias={self.joint_bias is not None}, "
                f"blank={self.spec.blank}, delay={self.spec.delay}")
