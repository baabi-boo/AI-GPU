# SPDX-License-Identifier: Apache-2.0
"""Acoustic feature pipelines and replayable time/frequency masking."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

import torch
from torch import nn

from ..kernels.execution import check, dims, integer, scalar, select
from ..nn.base import boolean
from .features import FeatureBatch, Moments, Splice
from .mel import FilterBank
from .spectral import Fourier


@dataclass(frozen=True, slots=True, eq=False)
class Masks:
    """Only one time vector and channel vector per row are retained."""

    frames: torch.Tensor
    channels: torch.Tensor

    def __post_init__(self):
        b, _ = dims(self.frames, "frame keep mask", minimum=2, maximum=2)
        n, _ = dims(self.channels, "channel keep mask", minimum=2, maximum=2)
        check(n == b and self.frames.device == self.channels.device
              and self.frames.dtype == self.channels.dtype == torch.bool, "incompatible feature masks")

    def to(self, device):
        return Masks(self.frames.to(device), self.channels.to(device))

    def apply(self, source, *, value=0.):
        check(isinstance(source, FeatureBatch), "expected features")
        check(self.frames.device == source.data.device and self.frames.shape == (source.batch, source.time)
              and self.channels.shape == (source.batch, source.width), "mask and feature layout differ")
        keep = self.frames[:, :, None] & self.channels[:, None, :]
        fill = scalar(value, "mask value")
        values = torch.where(keep, source.data, fill)
        return source.replace(torch.where(source.mask[:, :, None], values, 0.))


def _sample(widths, size, maximum, repeats, fraction, generator):
    keep = torch.ones((len(widths), size), dtype=torch.bool, device="cpu")
    for i, n in enumerate(widths):
        high = min(maximum, int(n * fraction))
        if not high:
            continue
        for _ in range(repeats):
            extent = int(torch.randint(high + 1, (), generator=generator, device="cpu"))
            if extent:
                offset = int(torch.randint(n - extent + 1, (), generator=generator, device="cpu"))
                keep[i, offset:offset + extent] = False
    return keep


@dataclass(frozen=True, slots=True)
class Augment:
    """Draw independent variable-width masks within each valid time and frequency prefix."""

    frames: int = 0
    bands: int = 0
    time_masks: int = 1
    frequency_masks: int = 1
    fraction: float = 1.
    value: float = 0.

    def __post_init__(self):
        integer(self.frames, "maximum masked time", low=0)
        integer(self.bands, "maximum masked channels", low=0)
        integer(self.time_masks, "time masks", low=0, high=1024)
        integer(self.frequency_masks, "channel masks", low=0, high=1024)
        object.__setattr__(self, "fraction", scalar(self.fraction, "time fraction", low=0., high=1.))
        object.__setattr__(self, "value", scalar(self.value, "fill value"))

    def sample(self, source, *, generator=None, components=1):
        check(isinstance(source, FeatureBatch), "expected a feature batch")
        integer(components, "feature components")
        check(source.width % components == 0, "component count must divide the feature width")
        if generator is not None:
            check(isinstance(generator, torch.Generator) and generator.device.type == "cpu",
                  "feature masking uses a CPU generator")
        times = _sample(source.lengths.cpu().tolist(), source.time, self.frames, self.time_masks,
                        self.fraction, generator)
        width = source.width // components
        channels = _sample([width] * source.batch, width, self.bands, self.frequency_masks, 1., generator)
        return Masks(times, channels.repeat(1, components)).to(source.data.device)

    def __call__(self, source, *, generator=None, components=1):
        return self.sample(source, generator=generator, components=components).apply(source, value=self.value)


class Prepared(NamedTuple):
    features: FeatureBatch
    masks: Masks | None


class Frontend(nn.Module):
    """Compose native analysis and filter banks with padding-aware PyTorch feature operations."""

    def __init__(self, transform, bank, *, rate=None, normalize="none", epsilon=1.e-5,
                 splice=Splice(), augment=None):
        super().__init__()
        check(isinstance(transform, Fourier) and isinstance(bank, FilterBank), "expected native Fourier and bank")
        check(transform.spec.fft == bank.spec.fft and transform.spec.one_sided,
              "frontend requires matching one-sided transforms")
        check(transform.session is bank.session, "analysis and features must share a session")
        check(isinstance(splice, Splice), "expected frame splice settings")
        check(augment is None or isinstance(augment, Augment), "expected feature mask settings")
        rate_spec = bank.spec.sample_rate
        if rate is None:
            check(rate_spec is not None and rate_spec.is_integer(), "supply the integral audio sample rate")
            rate = int(rate_spec)
        self.rate = integer(rate, "sample rate")
        check(rate_spec is None or rate == rate_spec, "sample rate disagrees with filter bank")
        self.transform = transform
        self.bank = bank
        self.augment = augment
        self.splice = splice
        select(normalize, ("none", "mean", "variance", "global_mean", "global_variance"), "normalization")
        self.normalize = normalize
        self.epsilon = scalar(epsilon, "variance epsilon", low=0.)
        check(self.epsilon > 0., "variance epsilon must be positive")

    @property
    def output_size(self):
        return self.splice.width(self.bank.width)

    @property
    def clock(self):
        s = self.splice
        return self.transform.spec.clock(self.rate).downsample(
            s.stride, kernel=s.context, dilation=s.dilation, left=s.left * s.dilation)

    def extract(self, signal, lengths=None):
        """Get raw channels for calibration before normalization, masking or splicing."""
        spectra = self.transform(signal, lengths)
        frames = self.transform.spec.frame_lengths(lengths, samples=signal.shape[1]) if lengths is not None else None
        values = self.bank(spectra, frames)
        return FeatureBatch(values, frames, self.transform.spec.clock(self.rate))

    def prepare(self, features, *, stats=None, masks=None, generator=None):
        """Apply postprocessing, returning masks for deterministic recomputation."""
        check(isinstance(features, FeatureBatch) and features.width == self.bank.width,
              "feature width differs from the filter bank")
        check(features.clock == self.transform.spec.clock(self.rate), "feature time grid differs")
        global_mode = self.normalize.startswith("global_")
        check((stats is not None) == global_mode, "global normalization requires matching statistics")
        if self.normalize != "none":
            features = features.normalize(variance=self.normalize.endswith("variance"),
                                          epsilon=self.epsilon, global_stats=stats)
        if self.augment is None or not self.training:
            check(masks is None and generator is None, "mask controls require training with augmentation")
        else:
            check(masks is None or generator is None, "choose mask sampling or replay")
            if masks is None:
                masks = self.augment.sample(features, generator=generator, components=self.bank.spec.order + 1)
            check(isinstance(masks, Masks), "expected masks")
            features = masks.apply(features, value=self.augment.value)
        return Prepared(self.splice(features), masks)

    def forward(self, signal, lengths=None, *, stats=None, masks=None, generator=None, return_masks=False):
        boolean(return_masks, "return_masks")
        prepared = self.prepare(self.extract(signal, lengths), stats=stats, masks=masks, generator=generator)
        return prepared if return_masks else prepared.features

    @torch.no_grad()
    def calibrate(self, batches, *, initial=None):
        """Accumulate fixed normalization statistics without any training-time masks."""
        result = Moments.empty(self.bank.width) if initial is None else initial
        check(isinstance(result, Moments) and result.width == self.bank.width, "incompatible initial statistics")
        for batch in batches:
            if isinstance(batch, torch.Tensor):
                values = self.extract(batch)
            else:
                check(type(batch) in (list, tuple) and len(batch) == 2, "expected (signal, lengths)")
                values = self.extract(*batch)
            result = result.merge(values.statistics())
        check(result.count > 0, "calibration saw no valid frames")
        return result

    def extra_repr(self):
        return f"rate={self.rate}, output_size={self.output_size}, normalize={self.normalize}"


@dataclass(frozen=True, slots=True)
class CausalNormalization:
    """Compute statistics over the last N valid frames with differentiable chunk history."""

    frames: int
    variance: bool = True
    epsilon: float = 1.e-5
    max_elements: int = 1 << 25

    def __post_init__(self):
        integer(self.frames, "history length")
        integer(self.max_elements, "window element budget", high=(1 << 63) - 1)
        boolean(self.variance, "variance")
        object.__setattr__(self, "epsilon", scalar(self.epsilon, "variance epsilon", low=0.))
        check(self.epsilon > 0., "variance epsilon must be positive")

    def _normalize(self, segment, previous):
        # Use explicit centered differences to avoid subtracting two
        # nearly equal squared moments. Tile the sliding views so the
        # largest individual reduction fits the configured limit.
        width = segment.shape[1]
        # A single sample contributes to several windows and can
        # survive into the next push. Keep the shared graph in FP32
        # so opposing gradients combine before conversion to FP16.
        joined = torch.cat((previous.float(), segment.float()), dim=0)
        keep = min(joined.shape[0], self.frames - 1)
        tail = joined[-keep:].clone() if keep else joined[:0].clone()
        if not segment.shape[0]:
            return segment, tail
        count = min(self.frames, joined.shape[0])
        step = self.max_elements // (count * width)
        check(step, "one normalization window exceeds the element budget")
        offset = previous.shape[0]
        blocks = []
        for first in range(offset, joined.shape[0], step):
            last = min(first + step, joined.shape[0])
            begin = first - count + 1
            leading = max(0, -begin)
            matrix = joined[max(0, begin):last].double()
            if leading:
                matrix = torch.nn.functional.pad(matrix, (0, 0, leading, 0))
            windows = matrix.unfold(0, count, 1)
            end = torch.arange(first, last, device=joined.device)
            starts = torch.arange(count - 1, -1, -1, device=joined.device)
            valid = starts[None, :] <= end[:, None]
            divisor = valid.sum(dim=-1, keepdim=True)
            mean = windows.sum(dim=-1) / divisor
            center = windows[:, :, -1] - mean
            if self.variance:
                delta = torch.where(valid[:, None, :], windows - mean[:, :, None], 0.)
                var = delta.square().sum(dim=-1) / divisor
                center = center * (var + self.epsilon).rsqrt()
            blocks.append(center.to(segment.dtype))
        return torch.cat(blocks, dim=0), tail

    def __call__(self, batch, history=None, *, detach=False):
        check(isinstance(batch, FeatureBatch), "expected input features")
        boolean(detach, "detach")
        if history is None:
            histories = [batch.data[i, :0] for i in range(batch.batch)]
        else:
            check(isinstance(history, FeatureBatch) and history.batch == batch.batch and history.width == batch.width
                  and history.clock == batch.clock and history.data.device == batch.data.device
                  and history.data.dtype == torch.float32, "incompatible feature history")
            check(history.lengths.max().item() < self.frames, "too much frame history")
            histories = history.segments()
        blocks, tails = [], []
        for row, previous in zip(batch.segments(), histories, strict=True):
            values, tail = self._normalize(row, previous)
            blocks.append(torch.nn.functional.pad(values, (0, 0, 0, batch.time - len(row))))
            tails.append(tail.detach() if detach else tail)
        sizes = [len(row) for row in tails]
        maximum = max(1, max(sizes))
        memory = torch.stack([torch.nn.functional.pad(row, (0, 0, 0, maximum - len(row))) for row in tails])
        lengths = torch.tensor(sizes, dtype=torch.long, device=batch.data.device)
        return batch.replace(torch.stack(blocks)), FeatureBatch(memory, lengths, batch.clock)
