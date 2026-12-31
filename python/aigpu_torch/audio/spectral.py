# SPDX-License-Identifier: Apache-2.0
"""Differentiable real short-time Fourier analysis and overlap-add synthesis."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, replace
from typing import NamedTuple

import torch
from torch import nn

from ..kernels.execution import (F32, Floats, Indices, Port, U32, U64, active, check,
                                 dims, integer, require, scalar, select)
from ..nn.base import Bound, boolean
from ..speech.text import FrameClock
from .common import AudioJob, indexed, lengths_on, valid_lengths


WINDOWS = ("rectangular", "hann", "hamming", "blackman", "blackman_harris", "bartlett", "custom")
PADDING = ("zero", "reflect", "border", "circular")


class _Shape(ct.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "samples", "fft", "hop", "window", "mode", "padding", "flags",
    )] + [("preemphasis", F32), ("minimum", F32), ("reserved", U32 * 2)]


class _Sizes(ct.Structure):
    _fields_ = [(name, U64) for name in (
        "frames", "bins", "transform_size", "signal_elements", "spectrum_elements", "input_elements",
        "output_elements", "upstream_elements", "table_bytes", "transform_bytes", "overlap_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [("input", Floats), ("coefficients", Floats), ("upstream", Floats),
                ("lengths", Indices), ("output", Floats), ("d_input", Floats),
                ("d_window", Floats), ("envelope", Floats)]


class Reconstruction(NamedTuple):
    signal: torch.Tensor
    envelope: torch.Tensor


class Analysis(NamedTuple):
    spectrum: torch.Tensor
    envelope: torch.Tensor


def as_pairs(spectrum):
    """Convert a complex, frequency-major PyTorch spectrum to time-major real/imaginary pairs."""
    shape = dims(spectrum, "complex spectrum", minimum=2, maximum=3)
    check(spectrum.dtype == torch.complex64, "expected a complex64 spectrum")
    batch = spectrum.unsqueeze(0) if len(shape) == 2 else spectrum
    return torch.view_as_real(batch.resolve_conj()).transpose(1, 2)


def as_complex(pairs):
    """Convert time-major pairs to a contiguous frequency-major complex64 tensor."""
    shape = dims(pairs, "spectral pairs", minimum=3, maximum=4)
    check(shape[-1] == 2 and pairs.dtype == torch.float32, "expected FP32 spectral pairs")
    # A contiguous view can still have odd storage offset. Clone such
    # views because PyTorch's complex reinterpretation requires even offsets.
    x = pairs.transpose(-3, -2).contiguous()
    if x.storage_offset() % 2 or any(stride % 2 for stride in x.stride()[:-1]) or x.stride(-1) != 1:
        x = x.clone(memory_format=torch.contiguous_format)
    return torch.view_as_complex(x)


@dataclass(frozen=True, slots=True)
class STFT:
    """Signal layout [B,S] and spectrum layout [B,T,K,2], both in FP32 on return."""

    fft: int
    hop: int | None = None
    window: int | None = None
    mode: str = "hann"
    padding: str = "reflect"
    center: bool = True
    pad_end: bool = False
    one_sided: bool = True
    unitary: bool = False
    symmetric: bool = False
    preemphasis: float = 0.

    def __post_init__(self):
        n = integer(self.fft, "Fourier transform length", high=1 << 20)
        width = n if self.window is None else integer(self.window, "window size", high=n)
        hop = max(1, n // 4) if self.hop is None else integer(self.hop, "hop")
        object.__setattr__(self, "window", width)
        object.__setattr__(self, "hop", hop)
        select(self.mode, WINDOWS, "window mode")
        select(self.padding, PADDING, "signal padding")
        for k in ("center", "pad_end", "one_sided", "unitary", "symmetric"):
            boolean(getattr(self, k), k)
        check(self.mode != "custom" or not self.symmetric, "custom taps already specify symmetry")
        object.__setattr__(self, "preemphasis", scalar(self.preemphasis, "preemphasis", low=-1., high=1.))

    @property
    def bins(self):
        return self.fft // 2 + 1 if self.one_sided else self.fft

    @property
    def border(self):
        return self.fft // 2 if self.center else 0

    @property
    def transform_size(self):
        if self.fft & (self.fft - 1):
            return 1 << (2 * self.fft - 2).bit_length()
        return self.fft

    def clock(self, rate):
        """Support of the non-padded taps. The optional preemphasis history is excluded."""
        start = (self.fft - self.window) // 2 - self.border
        return FrameClock(rate, self.hop, self.window, start)

    def frames(self, samples):
        n = integer(samples, "samples", low=0)
        if not n:
            return 0
        extra = n + 2 * self.border - self.fft
        if extra < 0:
            return int(self.pad_end)
        return 1 + (extra + (self.hop - 1 if self.pad_end else 0)) // self.hop

    def frame_lengths(self, lengths, *, samples=None):
        if samples is not None:
            integer(samples, "samples")
        counts = valid_lengths(lengths, samples)
        extra = counts + 2 * self.border - self.fft
        if self.pad_end:
            frames = 1 + (extra.clamp_min(0) + self.hop - 1) // self.hop
        else:
            frames = (1 + extra // self.hop).clamp_min(0)
        return torch.where(counts > 0, frames, 0).to(lengths.device)

    def sample_range(self, frames):
        """Inclusive interval of positive signal lengths producing exactly this frame count."""
        k = integer(frames, "frames")
        base = self.fft - 2 * self.border
        if self.pad_end:
            start = 1 if k == 1 else base + (k - 2) * self.hop + 1
            stop = base + (k - 1) * self.hop
        else:
            start = base + (k - 1) * self.hop
            stop = start + self.hop - 1
        start, stop = max(1, start), min((1 << 32) - 1, stop)
        check(start <= stop, "unreachable frame count for this transform")
        return start, stop

    def _bind(self, input, samples, coefficients, lengths, envelope, minimum, allow_gaps):
        inverse = samples is not None
        boolean(envelope, "envelope")
        boolean(allow_gaps, "allow_gaps")
        threshold = scalar(minimum, "minimum envelope", low=0.)
        if inverse:
            b, t, k, p = dims(input, "spectrum", minimum=4, maximum=4)
            integer(samples, "samples")
            check((t, k, p) == (self.frames(samples), self.bins, 2), "spectrum and signal geometry differ")
        else:
            check(not (allow_gaps or threshold), "gap controls apply only to synthesis")
            b, samples = dims(input, "signal", minimum=2, maximum=2)
            check(self.frames(samples), "signal is shorter than the first complete frame")
        check((coefficients is not None) == (self.mode == "custom"), "supply taps only for custom windows")
        controls = lengths_on(lengths, b, input.device)
        job = _Transform(self, b, samples, inverse, controls is not None, envelope, threshold, allow_gaps)
        return job, active(dict(input=input, coefficients=coefficients, lengths=controls))

    def estimate(self, session, input, *, samples=None, coefficients=None, lengths=None,
                 envelope=False, minimum=0., allow_gaps=False, gradients=None):
        """With samples specified, measure synthesis. Otherwise measure analysis."""
        job, args = self._bind(input, samples, coefficients, lengths, envelope, minimum, allow_gaps)
        return job.measure(session, args, gradients)

    def __call__(self, session, signal, *, coefficients=None, lengths=None, envelope=False):
        job, args = self._bind(signal, None, coefficients, lengths, envelope, 0., False)
        result = job.run(session, args)
        return Analysis(*result) if envelope else result

    def inverse(self, session, spectrum, samples, *, coefficients=None, lengths=None, envelope=False,
                minimum=0., allow_gaps=False):
        integer(samples, "samples")
        job, args = self._bind(spectrum, samples, coefficients, lengths, envelope, minimum, allow_gaps)
        result = job.run(session, args)
        return Reconstruction(*result) if envelope else result


@dataclass(frozen=True, slots=True)
class _Transform(AudioJob):
    spec: STFT
    batch: int
    samples: int
    inverse: bool
    lengths: bool
    publish: bool
    minimum: float
    gaps: bool

    name = "aigpu_stft"
    packet_type = _Arrays
    diagnostic_name = "envelope"
    gradient_names = {"input": "d_input", "coefficients": "d_window"}

    @property
    def signal(self):
        return Port((self.batch, self.samples))

    @property
    def spectrum(self):
        return Port((self.batch, self.spec.frames(self.samples), self.spec.bins, 2))

    @property
    def inputs(self):
        ports = {"input": self.spectrum if self.inverse else self.signal}
        if self.spec.mode == "custom":
            ports["coefficients"] = Port((self.spec.window,))
        return indexed(ports, self.batch, self.lengths)

    @property
    def outputs(self):
        return {"output": self.signal if self.inverse else self.spectrum}

    @property
    def diagnostic(self):
        return self.signal

    def _shape(self, gradients):
        s = self.spec
        flags = (int(s.center) | (int(s.pad_end) << 1) | (int(s.one_sided) << 2) | (int(s.unitary) << 3)
                 | (int(s.symmetric) << 4) | (int(self.inverse) << 5) | (int(self.lengths) << 6)
                 | (int(self.gaps) << 7) | (int("input" in gradients) << 8)
                 | (int("coefficients" in gradients) << 9) | (int(self.publish and not gradients) << 10))
        return _Shape(self.batch, self.samples, s.fft, s.hop, s.window, WINDOWS.index(s.mode),
                      0 if self.inverse else PADDING.index(s.padding), flags, s.preemphasis, self.minimum)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 48 and ct.sizeof(_Sizes) == 112
                and ct.sizeof(_Arrays) == 8 * ct.sizeof(ct.c_void_p), "STFT C ABI mismatch")
        protocol = context.protocol(self.name, _Shape, _Sizes, _Arrays)
        shape = self._shape(gradients)
        sizes = protocol.requirements(shape)
        require((sizes.frames, sizes.bins, sizes.transform_size) ==
                (self.spec.frames(self.samples), self.spec.bins, self.spec.transform_size),
                "unexpected Fourier transform extent")
        source, dest = self.inputs["input"].elements, self.outputs["output"].elements
        require((sizes.signal_elements, sizes.spectrum_elements, sizes.input_elements,
                 sizes.output_elements, sizes.upstream_elements) ==
                (self.signal.elements, self.spectrum.elements, source, dest, dest if gradients else 0),
                "unexpected STFT tensor extents")
        require(sizes.workspace_bytes == sizes.table_bytes + sizes.transform_bytes + sizes.overlap_bytes,
                "inconsistent transform workspace")
        return self.resources(context, shape, protocol, sizes, gradients)


def stft(session, input, n_fft, hop_length=None, win_length=None, window=None, *,
         center=True, pad_mode="reflect", normalized=False, onesided=True, return_complex=True):
    """PyTorch-style shape adapter with explicit real-pair output as an option."""
    modes = {"constant": "zero", "reflect": "reflect", "replicate": "border", "circular": "circular"}
    select(pad_mode, tuple(modes), "padding")
    shape = dims(input, "signal", minimum=1, maximum=2)
    boolean(return_complex, "return_complex")
    s = STFT(n_fft, hop_length, win_length, mode="custom" if window is not None else "rectangular",
             padding=modes[pad_mode], center=center, one_sided=onesided, unitary=normalized)
    signal = input[None] if len(shape) == 1 else input
    pairs = s(session, signal, coefficients=window)
    result = as_complex(pairs) if return_complex else pairs.transpose(1, 2)
    return result[0] if len(shape) == 1 else result


def istft(session, input, n_fft, hop_length=None, win_length=None, window=None, *,
          center=True, normalized=False, onesided=True, length=None):
    """Reconstruct a real signal with a matching frame count and a nonzero envelope."""
    spectrum = as_pairs(input)
    s = STFT(n_fft, hop_length, win_length, mode="custom" if window is not None else "rectangular",
             center=center, one_sided=onesided, unitary=normalized)
    if length is None:
        length = s.sample_range(spectrum.shape[1])[0]
    result = s.inverse(session, spectrum, length, coefficients=window)
    return result[0] if input.ndim == 2 else result


class Fourier(Bound, nn.Module):
    """Session-bound transform with an optional shared or trainable analysis/synthesis window."""

    def __init__(self, session, spec, *, coefficients=None, trainable=False):
        super().__init__()
        self._bind(session)
        check(isinstance(spec, STFT), "expected an STFT configuration")
        boolean(trainable, "trainable")
        self.spec = spec
        if coefficients is not None:
            Port((spec.window,)).check(coefficients, "window", coefficients.device)
            self.spec = replace(spec, mode="custom", symmetric=False)
        else:
            check(spec.mode != "custom" and not trainable, "provide initial taps for a custom window")
        if trainable:
            self.coefficients = nn.Parameter(coefficients.detach().clone())
        else:
            self.register_buffer("coefficients", None if coefficients is None else coefficients.detach().clone())

    def forward(self, signal, lengths=None, *, envelope=False):
        return self.spec(self.session, signal, lengths=lengths, coefficients=self.coefficients, envelope=envelope)

    def inverse(self, spectrum, samples, lengths=None, *, envelope=False, allow_gaps=False, minimum=0.):
        return self.spec.inverse(self.session, spectrum, samples, lengths=lengths,
                                 coefficients=self.coefficients, envelope=envelope, allow_gaps=allow_gaps,
                                 minimum=minimum)

    def extra_repr(self):
        return f"spec={self.spec!r}, trainable={isinstance(self.coefficients, nn.Parameter)}"
