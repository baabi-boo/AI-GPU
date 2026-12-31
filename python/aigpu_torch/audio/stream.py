# SPDX-License-Identifier: Apache-2.0
"""Chunked differentiable STFT with bounded overlap and explicit end-of-stream."""

from __future__ import annotations

from dataclasses import dataclass, replace

import torch

from ..kernels.execution import FLOATS, check, dims, integer
from ..nn.base import boolean
from .spectral import Fourier, STFT


@dataclass(frozen=True, slots=True, eq=False)
class Overlap:
    """Continuation after a block. The pending waveform shares no storage with the caller."""

    spec: STFT
    samples: int
    frames: int
    tail: torch.Tensor
    final: bool
    source_dtype: torch.dtype
    _window: torch.Tensor | None = None
    _revision: int | None = None
    _widened: torch.Tensor | None = None

    def detach(self):
        """Truncate gradient history across the next block boundary."""
        return replace(self, tail=self.tail.detach(), _widened=None)

    @property
    def batch(self):
        return self.tail.shape[0]

    @property
    def first(self):
        return self.samples - self.tail.shape[1]


@dataclass(frozen=True, slots=True, eq=False)
class Block:
    spectrum: torch.Tensor
    state: Overlap

    @property
    def first(self):
        return self.state.frames - self.spectrum.shape[1]

    @property
    def stop(self):
        return self.state.frames


@dataclass(frozen=True, slots=True)
class _Traversal:
    spec: STFT
    maximum: int
    previous: int
    start: int
    samples: int
    final: bool

    @property
    def count(self):
        if self.final:
            return self.spec.frames(self.samples)
        return replace(self.spec, pad_end=False).frames(self.samples)

    @property
    def retain(self):
        if self.final:
            return self.samples
        # A preceding hop gives the kernel the *original* sample
        # immediately before the first requested preemphasis filter.
        # Discard that extra frame after running the transform.
        extra = int(self.spec.preemphasis != 0. and self.count > 0)
        return (self.count - extra) * self.spec.hop

    def segments(self):
        stop = self.count
        for first in range(self.previous, stop, self.maximum):
            past = min(first + self.maximum, stop)
            discard = int(first > 0 and self.spec.preemphasis != 0.)
            begin = (first - discard) * self.spec.hop
            end = (past - 1) * self.spec.hop + self.spec.fft
            # Only the final transform may include an incomplete frame.
            pad = end > self.samples
            check(not pad or (self.final and self.spec.pad_end and past == stop),
                  "an interior frame requested padding")
            local = replace(self.spec, pad_end=pad)
            region = slice(begin - self.start, min(self.samples, end) - self.start)
            check(region.start >= 0 and local.frames(region.stop - region.start) == past - first + discard,
                  "inconsistent overlap or partial frame")
            yield region, local, discard


def _input(spec, block, state):
    batch, new = dims(block, "waveform block", minimum=2, maximum=2)
    check(block.device.type in ("cpu", "aigpu") and block.dtype in FLOATS,
          "invalid streaming waveform type")
    if state is None:
        return 0, 0, new
    check(isinstance(state, Overlap) and state.spec == spec, "stream configuration changed")
    check(not state.final, "stream already finalized")
    integer(state.samples, "stream sample count")
    integer(state.frames, "stream frame count", low=0)
    check(type(state.tail) is torch.Tensor and state.tail.layout == torch.strided and state.tail.ndim == 2
          and state.tail.shape[0] == batch and state.tail.device == block.device
          and state.tail.dtype == torch.float32 and state.source_dtype == block.dtype,
          "stream batch, device or type changed")
    prev = _Traversal(spec, 1, 0, 0, state.samples, False)
    check(state.frames == prev.count and state.first == prev.retain, "invalid retained overlap")
    return state.frames, state.first, integer(state.samples + new, "total stream samples")


class StreamingFourier:
    """Analyze equal-length chunks of a noncentered waveform without changing its framing.

    No mutable hidden state is kept on this object. Pass the returned
    overlap to the next call. Multiple streams may reuse one transform.
    """

    __slots__ = ("transform", "max_frames")

    def __init__(self, transform, *, max_frames=256):
        check(isinstance(transform, Fourier), "expected a session-bound Fourier module")
        spec = transform.spec
        check(not spec.center, "streaming requires a noncentered transform")
        check(spec.hop <= spec.fft, "streaming requires hop no larger than the transform")
        check(not spec.pad_end or spec.padding == "zero", "streaming terminal padding must be zero")
        self.transform = transform
        self.max_frames = integer(max_frames, "maximum output frames per call")

    def _execute(self, data, cursor, prior, dtype):
        result = []
        coeff = self.transform.coefficients
        revision = None if coeff is None or coeff.is_inference() else coeff._version
        if prior is not None:
            check(prior._window is coeff and prior._revision == revision, "window changed during stream")
        taps = None if prior is None else prior._widened
        if coeff is not None:
            # Share a single cast node across pushes. Each contribution
            # to a trainable tap can exceed the FP16 range even when
            # their sum is zero. Detaching state starts a new graph.
            tracked = torch.is_grad_enabled() and coeff.requires_grad
            if taps is None or taps.requires_grad != tracked or taps.is_inference() != torch.is_inference_mode_enabled():
                taps = coeff.float()
        for region, spec, discard in cursor.segments():
            source = data[:, region]
            out = spec(self.transform.session, source, coefficients=taps)
            result.append(out[:, discard:])
        if result:
            spectra = torch.cat(result, dim=1)
        else:
            spectra = torch.empty((data.shape[0], 0, cursor.spec.bins, 2), dtype=torch.float32,
                                  device=data.device)
        # A clone avoids retaining an entire input allocation through
        # a small alias in inference mode.
        tail = data[:, cursor.retain - cursor.start:].clone(memory_format=torch.contiguous_format)
        state = Overlap(cursor.spec, cursor.samples, cursor.count, tail, cursor.final, dtype,
                        coeff, revision, None if cursor.final else taps)
        return Block(spectra, state)

    def push(self, block, state=None, *, final=False):
        """Consume a positive number of samples and emit all newly available frames."""
        boolean(final, "final")
        spec = self.transform.spec
        previous, first, samples = _input(spec, block, state)
        # Widen each input once before creating overlapping views.
        # All future uses of its retained suffix share that cast.
        data = block.float()
        if state is not None and state.tail.shape[1]:
            data = torch.cat((state.tail, data), dim=1)
        cursor = _Traversal(spec, self.max_frames, previous, first, samples, final)
        return self._execute(data, cursor, state, block.dtype)

    def finish(self, state):
        """Close a previously started stream without submitting another sample."""
        check(isinstance(state, Overlap) and not state.final, "expected an open stream")
        spec = self.transform.spec
        check(state.spec == spec, "stream configuration changed")
        integer(state.samples, "stream sample count")
        check(type(state.tail) is torch.Tensor and state.tail.ndim == 2 and state.batch > 0,
              "expected a retained waveform")
        prior = _Traversal(spec, 1, 0, 0, state.samples, False)
        check(state.frames == prior.count and state.first == prior.retain, "invalid retained overlap")
        cursor = _Traversal(spec, self.max_frames, state.frames, state.first, state.samples, True)
        return self._execute(state.tail, cursor, state, state.source_dtype)

    def transform_chunks(self, chunks):
        """Yield nonempty blocks, then close the stream exactly once."""
        state = None
        for item in chunks:
            part = self.push(item, state)
            state = part.state
            if part.spectrum.shape[1]:
                yield part
        check(state is not None, "no samples were supplied")
        last = self.finish(state)
        if last.spectrum.shape[1]:
            yield last
