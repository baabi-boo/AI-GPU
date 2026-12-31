# SPDX-License-Identifier: Apache-2.0
"""Direct and transposed B2 convolutions with optional fused terms."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, replace

from ..kernels.execution import (
    BinaryPort, F32, Port, U32, active, check, dims, integer, require, scalar, select,
)
from ..nn.base import boolean
from .layout import Image, LAYOUTS
from .native import SpatialJob, arrays, flags, sizes
from .window import BORDERS, Field, Window, vector


_ACTIVATIONS = ("identity", "relu", "silu", "gelu", "gelu_tanh", "sigmoid", "squared_relu")
_ALGORITHMS = ("direct", "indexed", "lowered")
_OPERANDS = ("x", "weight", "bias", "gain", "residual")


class _Shape(ct.Structure):
    _fields_ = [("window", Field)] + [(name, U32) for name in (
        "batches", "input", "output", "groups", "optional", "gradients", "controls", "activation",
    )] + [("alpha", F32), ("beta", F32)]


class _Sizes(ct.Structure):
    _fields_ = sizes(len(_OPERANDS), "lowered_bytes")


class _Arrays(ct.Structure):
    _fields_ = arrays(len(_OPERANDS))


def filter_shape(input_channels, output_channels, groups, kernel, transpose):
    integer(input_channels, "input channels")
    integer(output_channels, "output channels")
    integer(groups, "groups")
    check(input_channels % groups == 0 and output_channels % groups == 0,
          "both channel counts must be divisible by groups")
    if transpose:
        return (input_channels, output_channels // groups, *kernel)
    return (output_channels, input_channels // groups, *kernel)


def _freeze(value, label, low=1):
    if isinstance(value, (list, tuple)):
        check(1 <= len(value) <= 3, f"invalid {label} dimensions")
        return vector(value, len(value), label, low)
    return integer(value, label, low)


def _padding(value):
    if isinstance(value, str):
        select(value, ("valid", "same", "same_lower"), "padding")
        return value
    if isinstance(value, (tuple, list)) and value and isinstance(value[0], (tuple, list)):
        check(len(value) <= 3 and all(isinstance(p, (list, tuple)) for p in value),
              "invalid padding pairs")
        return tuple(vector(p, 2, "padding", 0) for p in value)
    return _freeze(value, "padding", 0)


@dataclass(frozen=True, slots=True)
class Convolution:
    """Cross-correlation or its spatial transpose in one to three dimensions.

    The filter uses PyTorch weight layout in both directions. Channel
    groups apply to input and output. The epilogue computes
    activation(alpha * conv + bias) * gain + beta * residual
    and suppresses disabled sites after all additions.
    """

    stride: int | tuple = 1
    padding: int | tuple | str = 0
    dilation: int | tuple = 1
    groups: int = 1
    transpose: bool = False
    output_padding: int | tuple = 0
    boundary: str = "zeros"
    layout: str = "preserve"
    activation: str = "identity"
    alpha: float = 1.
    beta: float = 1.
    algorithm: str = "direct"

    def __post_init__(self):
        integer(self.groups, "groups")
        boolean(self.transpose, "transpose")
        select(self.boundary, BORDERS, "boundary")
        select(self.layout, LAYOUTS, "layout")
        select(self.activation, _ACTIVATIONS, "activation")
        select(self.algorithm, _ALGORITHMS, "algorithm")
        check(not self.transpose or self.algorithm != "lowered", "cannot lower a transposed convolution")
        for key in ("alpha", "beta"):
            value = scalar(getattr(self, key), key)
            check(value != 0, f"{key} must be nonzero")
            object.__setattr__(self, key, value)
        for key in ("stride", "dilation", "output_padding"):
            value = _freeze(getattr(self, key), key, 0 if key == "output_padding" else 1)
            object.__setattr__(self, key, value)
        object.__setattr__(self, "padding", _padding(self.padding))
        extra = self.output_padding
        check(self.transpose or not (any(extra) if isinstance(extra, tuple) else extra),
              "output padding requires a transpose")
        check(not self.transpose or self.padding not in ("same", "same_lower"),
              "transposed convolution requires explicit padding")

    def window(self, source, kernel, output_size=None):
        return Window.resolve(source, kernel, stride=self.stride, padding=self.padding,
                              dilation=self.dilation, boundary=self.boundary, transpose=self.transpose,
                              output_padding=self.output_padding, output_size=output_size)

    def adjoint(self, source, kernel, *, output_size=None):
        """Build the adjoint of the linear part on a particular input domain.

        Use the same filter. Bias, residual, gain and site masks are
        separate operators and must be handled by the caller.
        """
        check(self.activation == "identity", "nonlinear convolutions do not have a linear adjoint")
        reverse = self.window(source, kernel, output_size).adjoint()
        algorithm = "direct" if self.algorithm == "lowered" else self.algorithm
        return replace(self, transpose=reverse.transpose, padding=reverse.padding,
                       output_padding=reverse.output_padding, algorithm=algorithm)

    def _bind(self, x, weight, bias=None, *, gain=None, residual=None, enabled=None, output_size=None):
        a, b, *taps = dims(weight, "weight", minimum=3, maximum=5)
        image = Image.describe(x, self.layout, len(taps))
        channels = integer(b * self.groups if self.transpose else a, "output channels")
        shape = filter_shape(image.channels, channels, self.groups, taps, self.transpose)
        check(shape[:2] == (a, b), "unexpected filter channel counts")
        requested = image.output_size(output_size, channels)
        window = self.window(image.extent, taps, requested)
        sources = active(dict(x=image.pack(x), weight=weight, bias=bias, gain=gain,
                              residual=image.pack(residual), enabled=image.pack(enabled, mask=True)))
        return _Job(self, image, channels, window, shape, sources), sources

    def estimate(self, session, x, weight, bias=None, *, gradients=None, **options):
        job, inputs = self._bind(x, weight, bias, **options)
        return job.requested(session, inputs, gradients)

    def __call__(self, session, x, weight, bias=None, **options):
        job, inputs = self._bind(x, weight, bias, **options)
        return job.image.unpack(job.apply(session, inputs).output)


class _Job(SpatialJob):
    keys = _OPERANDS
    required = 2
    name = "aigpu_conv"
    size_type = _Sizes
    array_type = _Arrays
    abi_bytes = (136, 104, 104)

    def __init__(self, spec, image, channels, window, shape, sources):
        self.spec = spec
        self.image = image
        self.channels = channels
        self.window = window
        self.target = window.target
        result = Port(image.shape(self.target, channels))
        self.inputs = {"x": Port(image.native_shape), "weight": Port(shape)}
        for key in ("bias", "gain"):
            if key in sources:
                self.inputs[key] = Port((channels,))
        if "residual" in sources:
            self.inputs["residual"] = result
        if "enabled" in sources:
            self.inputs["enabled"] = BinaryPort((image.batch, *self.target))
        self.outputs = {"result": result}

    def config(self, gradients):
        spec = self.spec
        controls = flags(spec.transpose, self.image.last, "enabled" in self.inputs,
                         spec.algorithm == "indexed", spec.algorithm == "lowered")
        beta = spec.beta if "residual" in self.inputs else 0.
        return _Shape(self.window.native(), self.image.batch, self.image.channels, self.channels,
                      spec.groups, *self.bits(gradients), controls, _ACTIVATIONS.index(spec.activation),
                      spec.alpha, beta)

    def verify_geometry(self, native):
        super().verify_geometry(native)
        expected = 0
        if self.spec.algorithm == "lowered":
            expected = self.image.batch * self.image.channels * self.window.sites * self.window.taps * 8
        require(native.lowered_bytes == expected
                and native.lowered_bytes + native.index_bytes <= native.workspace_bytes,
                "unexpected im2col storage in native plan")
