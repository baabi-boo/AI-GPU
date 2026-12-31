# SPDX-License-Identifier: Apache-2.0
"""B2 filter banks, logarithmic compression, cepstra and regression deltas."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, replace
from typing import NamedTuple

import torch
from torch import nn
from torch.nn import functional as F

from ..kernels.execution import (F32, Floats, Indices, Port, U32, U64, active, check,
                                 dims, integer, require, scalar, select)
from ..nn.base import Bound, boolean
from .common import AudioJob, indexed, lengths_on


_SCALES = ("htk", "slaney", "linear", "custom")
_COMPRESS = ("identity", "log", "log10", "decibel", "log1p")


class _Shape(ct.Structure):
    _fields_ = ([(key, U32) for key in (
        "batches", "frames", "fft", "bands", "cepstra", "order", "radius", "mode", "compression", "flags",
    )] + [(key, F32) for key in (
        "sample_rate", "low", "high", "power", "minimum", "top", "gain", "bias", "lifter",
    )] + [("reserved", U32)])


class _Sizes(ct.Structure):
    _fields_ = [(key, U64) for key in (
        "bins", "channels", "input_elements", "filter_elements", "result_elements", "upstream_elements",
        "bank_elements", "table_bytes", "energy_bytes", "feature_bytes", "adjoint_bytes", "workspace_bytes",
        "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [("input", Floats), ("filter", Floats), ("upstream", Floats), ("lengths", Indices),
                ("result", Floats), ("d_input", Floats), ("d_filter", Floats), ("bank", Floats)]


class Features(NamedTuple):
    values: torch.Tensor
    bank: torch.Tensor


@dataclass(frozen=True, slots=True)
class Mel:
    """Transform one-sided spectra to ordered features [batch, time, order+1, channels]."""

    fft: int
    bands: int
    sample_rate: float | None = None
    scale: str = "htk"
    low: float = 0.
    high: float | None = None
    area: bool = False
    power: float = 2.
    compression: str = "log"
    minimum: float | None = None
    top: float = 0.
    gain: float = 1.
    bias: float = 0.
    cepstra: int = 0
    ortho: bool | None = None
    lifter: float = 0.
    order: int = 0
    radius: int | None = None
    require_nonempty: bool = False

    def __post_init__(self):
        integer(self.fft, "transform size")
        integer(self.bands, "bands")
        integer(self.cepstra, "cepstra", low=0, high=self.bands)
        integer(self.order, "derivative order", low=0, high=2)
        select(self.scale, _SCALES, "frequency scale")
        select(self.compression, _COMPRESS, "compression")
        boolean(self.area, "area")
        boolean(self.require_nonempty, "require_nonempty")
        ortho = self.cepstra != 0 if self.ortho is None else boolean(self.ortho, "ortho")
        check(not ortho or self.cepstra, "orthonormal scaling requires cepstra")
        object.__setattr__(self, "ortho", ortho)
        r = (2 if self.order else 0) if self.radius is None else self.radius
        integer(r, "delta radius", low=0, high=64)
        check(bool(self.order) == bool(r), "delta orders require a positive radius")
        object.__setattr__(self, "radius", r)
        for name in ("top", "low", "lifter", "gain", "bias"):
            minimum = 0. if name in ("top", "low", "lifter") else -float("inf")
            object.__setattr__(self, name, scalar(getattr(self, name), name, low=minimum))
        object.__setattr__(self, "power", scalar(self.power, "power", low=1., high=4.))
        check(not self.lifter or self.cepstra, "lifter requires cepstra")
        check(not self.top or self.compression != "identity", "top requires logarithmic compression")
        floored = self.compression in ("log", "log10", "decibel")
        floor = (1.e-10 if floored else 0.) if self.minimum is None else self.minimum
        floor = scalar(floor, "minimum", low=0.)
        check(floored == bool(floor), "incorrect compression floor")
        object.__setattr__(self, "minimum", floor)
        if self.scale == "custom":
            check(self.sample_rate is None and self.high is None and not self.area and self.low == 0.,
                  "custom filters must omit frequency and area controls")
        else:
            rate = scalar(16000. if self.sample_rate is None else self.sample_rate, "sample rate", low=0.)
            high = scalar(rate / 2 if self.high is None else self.high, "high cutoff", low=0.)
            check(self.low < high <= rate / 2, "invalid frequency interval")
            object.__setattr__(self, "sample_rate", rate)
            object.__setattr__(self, "high", high)

    @property
    def bins(self):
        return self.fft // 2 + 1

    @property
    def channels(self):
        return self.cepstra or self.bands

    @property
    def width(self):
        return (self.order + 1) * self.channels

    @property
    def shape(self):
        return self.bands, self.bins

    def custom(self):
        """Drop generation settings, preserving all post-filter transformations."""
        return replace(self, scale="custom", sample_rate=None, low=0., high=None, area=False)

    def _bind(self, spectrum, lengths, filters, return_bank):
        shape = dims(spectrum, "spectrum", minimum=3, maximum=4)
        b, t, k = shape[:3]
        check(k == self.bins and (len(shape) == 3 or shape[-1] == 2),
              "expected one-sided magnitudes or real/imaginary pairs")
        check((filters is not None) == (self.scale == "custom"), "supply filters for custom banks only")
        boolean(return_bank, "return_bank")
        controls = lengths_on(lengths, b, spectrum.device)
        job = _Projection(self, b, t, len(shape) == 4, controls is not None, return_bank)
        return job, active(dict(input=spectrum, lengths=controls, filter=filters))

    def estimate(self, session, spectrum, lengths=None, *, filters=None, return_bank=False, gradients=None):
        job, args = self._bind(spectrum, lengths, filters, return_bank)
        return job.measure(session, args, gradients)

    def __call__(self, session, spectrum, lengths=None, *, filters=None, return_bank=False):
        job, args = self._bind(spectrum, lengths, filters, return_bank)
        response = job.run(session, args)
        return Features(*response) if return_bank else response

    @torch.no_grad()
    def filters(self, session, *, device=None):
        """Query the native triangular filters using an empty active prefix."""
        check(self.scale != "custom", "a custom bank has no generated weights")
        # Estimate the descriptor before allocating the zero spectrum.
        query = replace(self, compression="identity", minimum=None, gain=1., bias=0., top=0.,
                        cepstra=0, lifter=0., ortho=False, order=0, radius=0)
        job = _Projection(query, 1, 1, False, True, True)
        job.estimate(session)
        x = torch.zeros(1, 1, self.bins, device="cpu", dtype=torch.float32)
        rows = torch.zeros(1, device="cpu", dtype=torch.long)
        return query(session, x, rows, return_bank=True).bank.to(device=device or "cpu")


@dataclass(frozen=True, slots=True)
class _Projection(AudioJob):
    spec: Mel
    batch: int
    time: int
    complex: bool
    lengths: bool
    publish: bool

    name = "aigpu_mel"
    packet_type = _Arrays
    diagnostic_name = "bank"
    output_name = "result"
    gradient_names = {"input": "d_input", "filter": "d_filter"}

    @property
    def inputs(self):
        shape = self.batch, self.time, self.spec.bins
        ports = {"input": Port((*shape, 2) if self.complex else shape)}
        if self.spec.scale == "custom":
            ports["filter"] = Port(self.spec.shape)
        return indexed(ports, self.batch, self.lengths)

    @property
    def outputs(self):
        return {"result": Port((self.batch, self.time, self.spec.order + 1, self.spec.channels))}

    @property
    def diagnostic(self):
        return Port(self.spec.shape, differentiable=False)

    def _shape(self, gradients):
        s = self.spec
        flags = (int(self.complex) | (int(s.area) << 1) | (int(self.lengths) << 2) | (int(s.ortho) << 3)
                 | (int(s.require_nonempty) << 4) | (int(self.publish and not gradients) << 5)
                 | (int("input" in gradients) << 6) | (int("filter" in gradients) << 7))
        return _Shape(self.batch, self.time, s.fft, s.bands, s.cepstra, s.order, s.radius,
                      _SCALES.index(s.scale), _COMPRESS.index(s.compression), flags, s.sample_rate or 0.,
                      s.low, s.high or 0., s.power, s.minimum, s.top, s.gain, s.bias, s.lifter, 0)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 80 and ct.sizeof(_Sizes) == 112
                and ct.sizeof(_Arrays) == 8 * ct.sizeof(ct.c_void_p), "Mel C ABI mismatch")
        protocol = context.protocol(self.name, _Shape, _Sizes, _Arrays)
        shape = self._shape(gradients)
        sizes = protocol.requirements(shape)
        n = self.outputs["result"].elements
        bank = self.diagnostic.elements
        require((sizes.bins, sizes.channels, sizes.input_elements, sizes.filter_elements,
                 sizes.result_elements, sizes.upstream_elements, sizes.bank_elements) ==
                (self.spec.bins, self.spec.channels, self.inputs["input"].elements,
                 bank if self.spec.scale == "custom" else 0, n, n if gradients else 0,
                 bank if shape.flags & 32 else 0), "invalid Mel tensor extents")
        require(sizes.workspace_bytes == sizes.table_bytes + sizes.energy_bytes +
                sizes.feature_bytes + sizes.adjoint_bytes, "inconsistent Mel workspace")
        return self.resources(context, shape, protocol, sizes, gradients)


class FilterBank(Bound, nn.Module):
    """Session-bound features with generated, fixed or softplus-parameterized weights."""

    def __init__(self, session, spec, *, filters=None, trainable=False, floor=1.e-7, device=None):
        super().__init__()
        self._bind(session)
        check(isinstance(spec, Mel), "expected Mel configuration")
        boolean(trainable, "trainable")
        floor = scalar(floor, "trainable initialization floor", low=0.)
        if filters is None and trainable:
            filters = spec.filters(session, device=device)
        if filters is not None:
            check(type(filters) in (torch.Tensor, nn.Parameter), "expected filter weights")
            Port(spec.shape).check(filters, "filter", filters.device)
            spec = spec.custom()
            initial = filters.detach().to(device=device or filters.device, dtype=torch.float32, copy=True)
            check(bool(torch.isfinite(initial).all()) and bool((initial >= 0.).all()), "invalid filter bank")
        else:
            check(spec.scale != "custom", "custom filters required")
            initial = None
        self.spec = spec
        if trainable:
            check(floor > 0., "trainable initialization requires a positive floor")
            initial = initial.clamp_min(floor)
            # Stable inverse softplus for large positive and tiny initial entries.
            raw = initial + torch.log(-torch.expm1(-initial))
            self.raw = nn.Parameter(raw)
            self.register_buffer("fixed", None)
        else:
            self.register_parameter("raw", None)
            self.register_buffer("fixed", initial)

    @property
    def weights(self):
        return self.fixed if self.raw is None else F.softplus(self.raw.float())

    @property
    def width(self):
        return self.spec.width

    def forward(self, spectrum, lengths=None, *, return_bank=False, flatten=True):
        boolean(flatten, "flatten")
        result = self.spec(self.session, spectrum, lengths, filters=self.weights, return_bank=return_bank)
        if not flatten:
            return result
        if return_bank:
            return Features(result.values.flatten(2), result.bank)
        return result.flatten(2)

    def extra_repr(self):
        return (f"bands={self.spec.bands}, channels={self.spec.channels}, "
                f"order={self.spec.order}, trainable={self.raw is not None}")
