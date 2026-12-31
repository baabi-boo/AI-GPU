# SPDX-License-Identifier: Apache-2.0
"""Rational sample-rate conversion, cropped execution and learnable filter parameters."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, replace
from fractions import Fraction
import math

import torch
from torch import nn

from ..kernels.execution import (F32, Floats, Indices, Job, Port, Schedule, U32, U64, active,
                                 check, dims, integer, pointer, pointers, require, scalar, select)
from ..kernels.session import Footprint
from ..nn.base import Bound, boolean
from .common import indexed, lengths_on, valid_lengths
from .spectral import PADDING


_WINDOWS = ("hann", "kaiser", "blackman")
_DIVISORS = ("raw", "normalize", "valid")
_GRADIENTS = ("input", "delays", "rolloff", "beta")
_MAX_U64 = (1 << 64) - 1


class _Shape(ct.Structure):
    _fields_ = [(k, U32) for k in (
        "batches", "channels", "samples", "source_rate", "target_rate", "lobes",
        "window", "padding", "normalization", "flags",
    )] + [("rolloff", F32), ("beta", F32), ("first", U64), ("count", U64), ("reserved", U32 * 2)]


class _Sizes(ct.Structure):
    _fields_ = [(k, U64) for k in (
        "up", "down", "radius", "taps", "phases", "total_samples", "selected_samples", "input_elements",
        "result_elements", "upstream_elements", "coefficient_bytes", "transpose_bytes", "partial_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [("input", Floats), ("delays", Floats), ("upstream", Floats), ("lengths", Indices),
                ("result", Floats), ("d_input", Floats), ("d_delays", Floats),
                ("d_rolloff", Floats), ("d_beta", Floats)]


def _read(parameter, key, device):
    Port(()).check(parameter, key, device)
    # The kernel shape includes these coefficients by value. The
    # invocation verifies the staging copy before using the descriptor.
    return float(parameter.detach().float().item())


def _positive(value, key):
    x = scalar(value, key, low=0., high=1.)
    check(x > 0., f"{key} must be positive")
    return x


@dataclass(frozen=True, slots=True)
class OutputRange:
    """Output coordinates on the full grid, independent of the selected source prefix."""

    first: int
    count: int

    def __post_init__(self):
        integer(self.first, "first output", low=0, high=_MAX_U64)
        integer(self.count, "output count")
        check(self.stop <= _MAX_U64, "output range exceeds uint64")

    @property
    def stop(self):
        return self.first + self.count

    def active(self, total):
        return max(0, min(total, self.stop) - self.first)


@dataclass(frozen=True, slots=True)
class Resample:
    """Band-limited resampling of real inputs [batch, channels, time]."""

    source_rate: int
    target_rate: int
    lobes: int = 6
    window: str = "hann"
    rolloff: float = .99
    beta: float = 0.
    padding: str = "zero"
    normalization: str = "raw"
    table: bool = True

    def __post_init__(self):
        integer(self.source_rate, "source sample rate")
        integer(self.target_rate, "output sample rate")
        integer(self.lobes, "zero crossings", high=1 << 20)
        select(self.window, _WINDOWS, "sinc window")
        select(self.padding, PADDING, "boundary extension")
        select(self.normalization, _DIVISORS, "normalization")
        boolean(self.table, "table")
        object.__setattr__(self, "rolloff", _positive(self.rolloff, "rolloff"))
        object.__setattr__(self, "beta", scalar(self.beta, "Kaiser beta", low=0., high=64.))
        check(not self.beta or self.window == "kaiser", "beta requires a Kaiser window")
        check(self.normalization != "valid" or self.padding == "zero",
              "valid normalization requires zero padding")
        check(self.radius <= (1 << 20), "resampling support is too large")

    @property
    def up(self):
        return self.target_rate // math.gcd(self.source_rate, self.target_rate)

    @property
    def down(self):
        return self.source_rate // math.gcd(self.source_rate, self.target_rate)

    @property
    def radius(self):
        """Exact integer support for the FP32 rolloff in the native descriptor."""
        return math.ceil(Fraction(self.lobes * max(self.up, self.down), self.up) / Fraction(self.rolloff))

    def output_size(self, samples):
        integer(samples, "signal samples", low=0)
        return (samples * self.up + self.down - 1) // self.down

    def center(self, output):
        integer(output, "output index", low=0, high=_MAX_U64)
        return Fraction(output * self.down, self.up)

    def support(self, portion, *, delays=False):
        """Unclipped integer input interval needed by a contiguous output selection."""
        check(isinstance(portion, OutputRange), "expected an output interval")
        boolean(delays, "delays")
        w = self.radius + int(delays)
        return math.floor(self.center(portion.first)) + 1 - w, math.floor(self.center(portion.stop - 1)) + w + 1

    def lengths(self, lengths, portion=None):
        check(portion is None or isinstance(portion, OutputRange), "expected an output interval")
        sizes = valid_lengths(lengths)
        # A full product of two uint32_t factors may exceed signed
        # int64 even when the selected interval is a single sample.
        result = []
        for size in sizes.tolist():
            n = self.output_size(size)
            result.append(n if portion is None else portion.active(n))
        check(max(result) < (1 << 63), "converted lengths exceed signed tensor range")
        return torch.tensor(result, dtype=torch.long, device=lengths.device)

    def portions(self, samples, maximum):
        """Yield output crops in order. Each uses the full original input grid."""
        integer(maximum, "maximum output samples")
        total = self.output_size(samples)
        for first in range(0, total, maximum):
            yield OutputRange(first, min(maximum, total - first))

    def _bind(self, input, lengths, delays, rolloff, beta, portion):
        batch, channels, samples = dims(input, "signal", minimum=3, maximum=3)
        check(beta is None or self.window == "kaiser", "a beta parameter requires a Kaiser window")
        overrides = {}
        for key, variable in (("rolloff", rolloff), ("beta", beta)):
            if variable is not None:
                overrides[key] = _read(variable, key, input.device)
        effective = replace(self, **overrides) if overrides else self
        total = self.output_size(samples)
        if portion is None:
            portion = OutputRange(0, total)
        check(isinstance(portion, OutputRange) and portion.stop <= total, "output selection is out of range")
        args = active(dict(input=input, delays=delays, lengths=lengths_on(lengths, batch, input.device),
                           rolloff=rolloff, beta=beta))
        return _Interpolation(effective, batch, channels, samples, portion, frozenset(args)), args

    def estimate(self, session, input, lengths=None, *, delays=None, rolloff=None, beta=None,
                 portion=None, gradients=None):
        job, values = self._bind(input, lengths, delays, rolloff, beta, portion)
        if gradients is None and not torch.is_grad_enabled():
            gradients = ()
        return job.requested(session, values, gradients)

    def __call__(self, session, input, lengths=None, *, delays=None, rolloff=None, beta=None, portion=None):
        job, values = self._bind(input, lengths, delays, rolloff, beta, portion)
        return job.apply(session, values).output

    def blocks(self, session, input, maximum, lengths=None, *, delays=None, rolloff=None, beta=None):
        """Stream output blocks, sharing FP32 casts for inputs used by several pullbacks."""
        _, _, samples = dims(input, "signal", minimum=3, maximum=3)
        Port(tuple(input.shape)).check(input, "signal", input.device)
        shared = {}
        for key, var in (("delays", delays), ("rolloff", rolloff), ("beta", beta)):
            if var is not None:
                expected = (input.shape[0],) if key == "delays" else ()
                Port(expected).check(var, key, input.device)
                shared[key] = var.float()
        waveform = input.float()
        for portion in self.portions(samples, maximum):
            yield portion, self(session, waveform, lengths, portion=portion, **shared)


@dataclass(frozen=True, slots=True)
class _Interpolation(Job):
    spec: Resample
    batch: int
    channels: int
    samples: int
    portion: OutputRange
    supplied: frozenset[str]

    name = "aigpu_resample"

    @property
    def inputs(self):
        ports = dict(input=Port((self.batch, self.channels, self.samples)),
                     delays=Port((self.batch,)), rolloff=Port(()), beta=Port(()))
        return indexed({k: p for k, p in ports.items() if k in self.supplied},
                       self.batch, "lengths" in self.supplied)

    @property
    def outputs(self):
        return {"result": Port((self.batch, self.channels, self.portion.count))}

    def result_type(self, key, source):
        return torch.float32

    def _shape(self, gradients):
        spec = self.spec
        flags = (int("lengths" in self.supplied) | (int("delays" in self.supplied) << 1)
                 | (int(spec.table) << 2))
        for bit, key in enumerate(_GRADIENTS, 3):
            if key in gradients:
                flags |= 1 << bit
        return _Shape(self.batch, self.channels, self.samples, spec.source_rate, spec.target_rate,
                      spec.lobes, _WINDOWS.index(spec.window), PADDING.index(spec.padding),
                      _DIVISORS.index(spec.normalization), flags, spec.rolloff, spec.beta,
                      self.portion.first, self.portion.count)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 72 and _Shape.first.offset == 48 and ct.sizeof(_Sizes) == 128
                and ct.sizeof(_Arrays) == 9 * ct.sizeof(ct.c_void_p), "resampling C ABI mismatch")
        protocol = context.protocol(self.name, _Shape, _Sizes, _Arrays)
        shape = self._shape(gradients)
        sizes = protocol.requirements(shape)
        s = self.spec
        taps = 2 * (s.radius + int("delays" in self.supplied))
        output = self.outputs["result"].elements
        require((sizes.up, sizes.down, sizes.radius, sizes.taps, sizes.phases) ==
                (s.up, s.down, s.radius, taps, min(s.up, self.portion.count)), "invalid resampling grid")
        require((sizes.total_samples, sizes.selected_samples, sizes.input_elements, sizes.result_elements,
                 sizes.upstream_elements) == (s.output_size(self.samples), self.portion.count,
                                               self.inputs["input"].elements, output, output if gradients else 0),
                "unexpected sample counts")
        require(sizes.workspace_bytes == sizes.coefficient_bytes + sizes.transpose_bytes + sizes.partial_bytes,
                "inconsistent resampling workspace")
        read, write = self.volumes(gradients)
        scalars = 4 * len(self.supplied.intersection(("rolloff", "beta")))
        require(sizes.staging_bytes == write and
                sizes.device_bytes == read - scalars + write + sizes.workspace_bytes,
                "invalid resampling transfer sizes")
        native = context.native is not None
        footprint = Footprint(read, write, write if native else write + sizes.workspace_bytes,
                              sizes.device_bytes if native else 0)
        return Schedule(footprint, shape, protocol)

    def invoke(self, context, plan, data):
        arrays = _Arrays()
        sources = data.inputs.copy()
        for key in ("rolloff", "beta"):
            if key in sources:
                require(sources.pop(key).item() == getattr(plan.config, key),
                        f"resampling {key} changed after admission")
        pointers(arrays, **sources, **data.outputs)
        arrays.upstream = pointer(data.upstream.get("result"))
        for key, value in data.derivatives.items():
            setattr(arrays, "d_" + key, pointer(value))
        plan.protocol.run(plan.config, arrays)


class Resampler(Bound, nn.Module):
    """Convert signal, batch or multi-channel tensors, optionally learning continuous filter controls."""

    def __init__(self, session, spec, *, learn_rolloff=False, learn_beta=False, device=None):
        super().__init__()
        self._bind(session)
        check(isinstance(spec, Resample), "expected a resampling specification")
        self.spec = spec
        if device is not None:
            check(torch.device(device).type in ("cpu", "aigpu"), "unsupported parameter device")
        for name, value, upper, enabled in (("rolloff", spec.rolloff, 1., learn_rolloff),
                                            ("beta", spec.beta, 64., learn_beta)):
            if boolean(enabled, "learn_" + name):
                check(0. < value < upper, f"trainable {name} must start strictly inside its domain")
                theta = math.log(value) - math.log(upper - value)
                raw = nn.Parameter(torch.tensor(theta, device=device, dtype=torch.float32))
            else:
                raw = None
            self.register_parameter("raw_" + name, raw)

    def controls(self):
        values = {}
        if self.raw_rolloff is not None:
            values["rolloff"] = self.raw_rolloff.float().sigmoid()
        if self.raw_beta is not None:
            values["beta"] = 64. * self.raw_beta.float().sigmoid()
        return values

    def forward(self, input, lengths=None, *, delays=None, portion=None):
        shape = dims(input, "signal", minimum=1, maximum=3)
        x = input.reshape(1, 1, -1) if len(shape) == 1 else input.unsqueeze(1) if len(shape) == 2 else input
        y = self.spec(self.session, x, lengths, delays=delays, portion=portion, **self.controls())
        return y.reshape(*shape[:-1], y.shape[-1])

    def extra_repr(self):
        return (f"source_rate={self.spec.source_rate}, target_rate={self.spec.target_rate}, "
                f"window={self.spec.window}, learn_rolloff={self.raw_rolloff is not None}, "
                f"learn_beta={self.raw_beta is not None}")
