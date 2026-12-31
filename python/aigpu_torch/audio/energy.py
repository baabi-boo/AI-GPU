# SPDX-License-Identifier: Apache-2.0
"""Trainable PCEN layers and bounded temporal execution with independent row resets."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import torch
from torch import nn
from torch.nn import functional as F

from ..kernels.execution import check, integer, scalar
from ..nn.base import Bound, boolean, factory_options
from .common import valid_lengths
from .features import FeatureBatch
from .pcen import Energy, PARAMETERS, PCEN


def rate_from_time_constant(seconds, sample_rate, hop):
    """Coefficient for a first-order smoother with exponential e-folding time."""
    integer(sample_rate, "sample rate")
    integer(hop, "frame hop")
    time = scalar(seconds, "time constant", low=0.)
    check(time > 0., "time constant must be positive")
    return scalar(-math.expm1(-hop / (time * sample_rate)), "smoothing", low=0., high=1.)


def time_constant(rate, sample_rate, hop):
    """Continuous time whose sampled exponential has this smoothing coefficient."""
    integer(sample_rate, "sample rate")
    integer(hop, "frame hop")
    s = scalar(rate, "smoothing", low=0., high=1.)
    check(s > 0., "smoothing must be positive")
    if s == 1.:
        return 0.
    return -hop / (sample_rate * math.log1p(-s))


def _split(lengths, reset, frames, maximum, limit):
    """Split only at active resets and at the configured maximum interval."""
    n = len(lengths)
    starts = [0]
    if reset is not None:
        marks = reset.to(device="cpu", dtype=torch.long)
        active = torch.arange(frames, device="cpu")[None, :] < lengths[:, None]
        check(bool(((marks == 0) | (marks == 1) | ~active).all()), "invalid active reset flag")
        active = active & (marks != 0)
        offsets = active.any(dim=0).nonzero(as_tuple=True)[0]
        check(len(offsets) <= limit, "too many energy reset boundaries")
        starts.extend(t for t in offsets.tolist() if t)
    else:
        active = None
    stops = starts[1:] + [frames]
    total = sum((b - a + maximum - 1) // maximum for a, b in zip(starts, stops, strict=True))
    check(total <= limit, "too many energy segments")
    for start, stop in zip(starts, stops, strict=True):
        for first in range(start, stop, maximum):
            end = min(stop, first + maximum)
            if first == 0:
                fresh = torch.ones(n, device="cpu", dtype=torch.bool)
            elif start == first:
                fresh = active[:, first]
            else:
                fresh = torch.zeros(n, device="cpu", dtype=torch.bool)
            yield first, end, fresh


def _restore(parts, order):
    reorder = torch.cat(order).argsort()

    def combine(key):
        batch = torch.cat([getattr(r, key) for r in parts], dim=0)
        return batch.index_select(0, reorder.to(batch.device))

    return Energy(combine("result"), combine("final_state"),
                  combine("trace") if parts[0].trace is not None else None)


@dataclass(frozen=True, slots=True)
class Segments:
    """Split the PCEN time axis, retaining optional state gradients across boundaries."""

    maximum: int
    limit: int = 4096
    truncate: bool = False
    max_reset_elements: int = 1 << 25

    def __post_init__(self):
        integer(self.maximum, "maximum frames")
        integer(self.limit, "segment limit")
        integer(self.max_reset_elements, "reset metadata limit")
        boolean(self.truncate, "truncate")

    def _call(self, session, spec, x, reference, seed, previous, fresh, lengths, params, trace):
        # A primed row must take its new maximum directly. A continuing
        # row must start from the previous differentiable state. The
        # native flag is per call, so partition mixed batches explicitly.
        def invoke(prime, state, rows=None):
            def pick(value):
                if value is None or rows is None:
                    return value
                return value.index_select(0, rows.to(value.device))
            stride = min(spec.stride, x.shape[1]) if spec.stride else None
            kernel = replace(spec, prime=prime, stride=stride)
            return kernel(session, pick(x), initial=pick(state), reference=pick(reference),
                          lengths=pick(lengths), trace=trace, **params)

        if previous is None:
            return invoke(spec.prime, seed)
        if self.truncate:
            previous = previous.detach()
        if not fresh.any().item():
            return invoke(False, previous)
        if fresh.all().item():
            return invoke(spec.prime, seed)
        if not spec.prime:
            start = torch.where(fresh.to(x.device)[:, None], seed if seed is not None else 0., previous)
            return invoke(False, start)
        restart = fresh.nonzero(as_tuple=True)[0]
        carry = (~fresh).nonzero(as_tuple=True)[0]
        a = invoke(True, None, restart)
        b = invoke(False, previous, carry)
        return _restore((a, b), (restart, carry))

    def blocks(self, session, spec, input, **options):
        """Yield one Energy value per segment. Carries cross segment boundaries in FP32."""
        check(isinstance(spec, PCEN), "expected PCEN settings")
        reset = options.get("reset")
        if reset is not None:
            check(isinstance(reset, torch.Tensor) and reset.numel() <= self.max_reset_elements,
                  "reset metadata exceeds budget")
        job, values = spec._bind(input, **options)
        job.validate(values)
        if "lengths" in values:
            sizes = valid_lengths(values["lengths"], job.frames)
        else:
            sizes = torch.full((job.batch,), job.frames, dtype=torch.long, device="cpu")
        plan = _split(sizes, values.get("reset"), job.frames, self.maximum, self.limit)
        params = {k: values[k].float() for k in PARAMETERS}
        seed = values["initial"].float() if "initial" in values else None
        previous = None
        for first, end, fresh in plan:
            counts = (sizes - first).clamp(0, end - first)
            ref = values["reference"][:, first:end] if "reference" in values else None
            result = self._call(session, spec, input[:, first:end], ref, seed, previous,
                                fresh, counts, params, job.trace)
            previous = result.final_state
            yield result

    def __call__(self, session, spec, input, **options):
        blocks = list(self.blocks(session, spec, input, **options))
        if len(blocks) == 1:
            return blocks[0]
        history = None
        if blocks[0].trace is not None:
            history = torch.cat([x.trace for x in blocks], dim=1)
        return Energy(torch.cat([x.result for x in blocks], dim=1), blocks[-1].final_state, history)


def _names(keys, label):
    check(isinstance(keys, (set, list, tuple, frozenset)), f"expected a collection of {label}")
    check(all(k in PARAMETERS for k in keys) and len(keys) == len(set(keys)), f"invalid {label}")
    return frozenset(keys)


def _initialize(name, value, trainable):
    upper = 1. if name in ("smoothing", "strength", "exponent") else math.inf
    x = scalar(value, name, low=0., high=upper)
    check(x > 0. or name == "strength", f"{name} must be positive")
    if not trainable:
        return x
    check(torch.finfo(torch.float32).tiny <= x < upper,
          f"trainable {name} requires a positive normal FP32 value below its upper bound")
    if upper == 1.:
        return math.log(x) - math.log1p(-x)
    # Invert softplus without forming exp(x) for a large offset.
    return x + math.log(-math.expm1(-x))


class EnergyNorm(Bound, nn.Module):
    """Learn a subset of bounded PCEN controls, optionally tied across frequency."""

    def __init__(self, session, channels, *, spec=PCEN(), smoothing=.025, strength=.98,
                 bias=2., exponent=.5, epsilon=1.e-6, trainable=(), shared=PARAMETERS,
                 segments=None, device=None):
        super().__init__()
        self._bind(session)
        check(isinstance(spec, PCEN), "expected PCEN settings")
        check(segments is None or isinstance(segments, Segments), "expected a temporal partition policy")
        self.channels = integer(channels, "channel count")
        self.spec = spec
        self.segments = segments
        self.trainable = _names(trainable, "trainable controls")
        self.shared = _names(shared, "shared controls")
        opts = factory_options(device, torch.float32)
        for name, value in zip(PARAMETERS, (smoothing, strength, bias, exponent, epsilon), strict=True):
            raw = _initialize(name, value, name in self.trainable)
            data = torch.full(() if name in self.shared else (channels,), raw, **opts)
            if name in self.trainable:
                self.register_parameter("raw_" + name, nn.Parameter(data))
            else:
                self.register_buffer("fixed_" + name, data)

    def controls(self):
        result = {}
        for key in PARAMETERS:
            if key in self.trainable:
                raw = getattr(self, "raw_" + key).float()
                value = F.softplus(raw) if key in ("bias", "epsilon") else raw.sigmoid()
                if key != "strength":
                    value = value.clamp_min(torch.finfo(torch.float32).tiny)
            else:
                value = getattr(self, "fixed_" + key).float()
            result[key] = value
        return result

    def forward(self, input, lengths=None, *, reference=None, initial=None, reset=None, trace=False):
        check(isinstance(input, torch.Tensor) and input.ndim == 3 and input.shape[-1] == self.channels,
              "expected [batch, frames, configured channels]")
        opts = dict(initial=initial, lengths=lengths, reference=reference, reset=reset,
                    trace=trace, **self.controls())
        if self.segments is not None:
            return self.segments(self.session, self.spec, input, **opts)
        return self.spec(self.session, input, **opts)

    def features(self, batch, *, reference=None, initial=None, reset=None):
        """Normalize a FeatureBatch, preserving its lengths and acoustic clock."""
        check(isinstance(batch, FeatureBatch), "expected energy features")
        if reference is not None:
            check(isinstance(reference, FeatureBatch) and reference.clock == batch.clock
                  and torch.equal(reference.lengths.cpu(), batch.lengths.cpu()), "incompatible reference frames")
            reference = reference.data
        values = self(batch.data, batch.lengths, reference=reference, initial=initial, reset=reset)
        return batch.replace(values.result), values.final_state

    def extra_repr(self):
        return (f"channels={self.channels}, radius={self.spec.radius}, prime={self.spec.prime}, "
                f"trainable={sorted(self.trainable)}, shared={sorted(self.shared)}")
