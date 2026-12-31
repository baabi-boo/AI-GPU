# SPDX-License-Identifier: Apache-2.0
"""Length-aware acoustic tensors, normalization statistics and frame splicing."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..kernels.execution import FLOATS, check, dims, integer, scalar, select
from ..nn.base import boolean
from ..speech.text import FrameClock
from .common import valid_lengths


def _lengths(values, batch, time, device):
    if values is None:
        return torch.full((batch,), time, device=device, dtype=torch.long)
    check(isinstance(values, torch.Tensor) and values.shape == (batch,), "expected one length per utterance")
    return valid_lengths(values, time).to(device, copy=True)


@dataclass(frozen=True, slots=True, eq=False)
class FeatureBatch:
    """Padded acoustic frames with true lengths and an optional map to sample positions."""

    data: torch.Tensor
    lengths: torch.Tensor | None = None
    clock: FrameClock | None = None

    def __post_init__(self):
        b, t, _ = dims(self.data, "features", minimum=3, maximum=3)
        check(self.data.dtype in FLOATS and self.data.device.type in ("cpu", "aigpu"),
              "expected floating CPU or aigpu features")
        check(self.clock is None or isinstance(self.clock, FrameClock), "expected an acoustic clock")
        object.__setattr__(self, "lengths", _lengths(self.lengths, b, t, self.data.device))

    @property
    def batch(self):
        return self.data.shape[0]

    @property
    def time(self):
        return self.data.shape[1]

    @property
    def width(self):
        return self.data.shape[2]

    @property
    def mask(self):
        frames = torch.arange(self.time, device=self.data.device)
        return frames[None, :] < self.lengths[:, None]

    def padded(self, value=0.):
        fill = scalar(value, "padding value")
        return torch.where(self.mask[:, :, None], self.data, fill)

    def replace(self, data):
        check(isinstance(data, torch.Tensor) and data.shape[:2] == self.data.shape[:2],
              "replacement changes frame layout")
        return FeatureBatch(data, self.lengths, self.clock)

    def to(self, *args, **kwargs):
        return self.replace(self.data.to(*args, **kwargs))

    def segments(self):
        """Yield unpadded row views in their original batch order."""
        for row, size in enumerate(self.lengths.cpu().tolist()):
            yield self.data[row, :size]

    def concatenate(self, other):
        """Join valid prefixes without inserting the first batch's tail padding."""
        check(isinstance(other, FeatureBatch) and self.batch == other.batch and self.width == other.width,
              "feature rows and channels must agree")
        check(self.data.dtype == other.data.dtype and self.data.device == other.data.device
              and self.clock == other.clock, "incompatible feature grids or types")
        lengths = self.lengths + other.lengths
        maximum = max(1, int(lengths.max().item()))
        integer(maximum, "combined time")
        frames = torch.arange(maximum, device=self.data.device)[None, :]
        second = frames - self.lengths[:, None]
        i = torch.where(second < 0, frames, second + self.time)
        # Map unused positions to a known physical row before gather.
        valid = frames < lengths[:, None]
        safe = torch.where(valid, i, 0)
        both = torch.cat((self.data, other.data), dim=1)
        selected = both.gather(1, safe[:, :, None].expand(-1, -1, self.width))
        return FeatureBatch(torch.where(valid[:, :, None], selected, 0.), lengths, self.clock)

    def statistics(self):
        """Detached population moments over all active rows, in host FP64."""
        selected = self.data.detach().to("cpu", torch.float64)[self.mask.cpu()]
        return Moments.measure(selected)

    def normalize(self, *, variance=True, epsilon=1.e-5, global_stats=None):
        """Normalize each utterance independently or apply supplied population statistics."""
        boolean(variance, "variance")
        eps = scalar(epsilon, "normalization epsilon", low=0.)
        check(eps > 0., "normalization epsilon must be positive")
        mask = self.mask[:, :, None]
        x = torch.where(mask, self.data.double(), 0.)
        if global_stats is None:
            counts = self.lengths.clamp_min(1)[:, None, None]
            mean = x.sum(dim=1, keepdim=True) / counts
            center = torch.where(mask, x - mean, 0.)
            if variance:
                var = center.square().sum(dim=1, keepdim=True) / counts
        else:
            check(isinstance(global_stats, Moments) and global_stats.count and global_stats.width == self.width,
                  "incompatible global statistics")
            center = torch.where(mask, x - global_stats.mean.to(x.device), 0.)
            if variance:
                var = global_stats.variance.to(x.device)
        result = center * (var + eps).rsqrt() if variance else center
        return self.replace(result.to(self.data.dtype))


@dataclass(frozen=True, slots=True, eq=False)
class Moments:
    """Mergeable feature statistics as a count, mean and sum of squared deviations."""

    count: int
    mean: torch.Tensor
    squared: torch.Tensor

    def __post_init__(self):
        integer(self.count, "moment count", low=0, high=(1 << 53) - 1)
        for data in (self.mean, self.squared):
            dims(data, "moments", minimum=1, maximum=1)
            check(data.dtype == torch.float64 and data.device.type == "cpu" and not data.requires_grad,
                  "moments must use detached CPU FP64 data")
            check(bool(data.isfinite().all()), "nonfinite moments")
        check(self.squared.shape == self.mean.shape and bool((self.squared >= 0.).all()),
              "invalid sum of squares")
        if self.count < 2:
            check(not bool(self.squared.any()), "fewer than two observations cannot have dispersion")
        if not self.count:
            check(not bool(self.mean.any()), "empty statistics must use zero mean")

    @property
    def width(self):
        return self.mean.numel()

    @property
    def variance(self):
        check(self.count, "variance is undefined for an empty sample")
        return self.squared / self.count

    @classmethod
    def empty(cls, width):
        integer(width, "features")
        zero = torch.zeros(width, dtype=torch.float64, device="cpu")
        return cls(0, zero, zero.clone())

    @classmethod
    def measure(cls, data):
        check(type(data) is torch.Tensor and data.ndim == 2 and data.shape[1] > 0
              and data.layout == torch.strided and not data.is_nested and data.is_floating_point(),
              "expected a dense floating frame matrix")
        if not data.shape[0]:
            return cls.empty(data.shape[1])
        observations = data.detach().to(device="cpu", dtype=torch.float64)
        mean = observations.mean(dim=0)
        squared = (observations - mean).square().sum(dim=0)
        return cls(data.shape[0], mean, squared)

    def merge(self, other):
        check(isinstance(other, Moments) and other.width == self.width, "incompatible feature statistics")
        if not self.count:
            return other
        if not other.count:
            return self
        total = self.count + other.count
        delta = other.mean - self.mean
        shift = other.count / total
        # Weight before dividing to preserve cancellation between
        # opposite group sums. Avoid overflowing an intermediate
        # product when a supplied FP64 mean is close to its limit.
        numerator = self.mean * self.count + other.mean * other.count
        mean = torch.where(numerator.isfinite(), numerator / total, self.mean + delta * shift)
        squared = self.squared + other.squared + delta.square() * (self.count * shift)
        return Moments(total, mean, squared)

    def state_dict(self):
        return dict(count=self.count, mean=self.mean.clone(), squared=self.squared.clone())

    @classmethod
    def from_state_dict(cls, data):
        check(isinstance(data, dict) and set(data) == {"count", "mean", "squared"},
              "invalid moment state")
        value = cls(**data)
        return cls(value.count, value.mean.clone(), value.squared.clone())


@dataclass(frozen=True, slots=True)
class Splice:
    """Collect left and right context at a fixed sampling step, then decimate."""

    left: int = 0
    right: int = 0
    dilation: int = 1
    stride: int = 1
    padding: str = "zero"
    max_elements: int = 1 << 27

    def __post_init__(self):
        integer(self.left, "left context", low=0)
        integer(self.right, "right context", low=0)
        integer(self.context, "total context")
        integer(self.dilation, "context dilation")
        integer(self.stride, "feature stride")
        integer(self.max_elements, "spliced element budget", high=(1 << 63) - 1)
        integer(max(self.left, self.right) * self.dilation, "context span", low=0)
        select(self.padding, ("zero", "border", "reflect"), "context padding")

    @property
    def context(self):
        return self.left + 1 + self.right

    def width(self, input_size):
        return integer(self.context * integer(input_size, "feature width"), "spliced width")

    def __call__(self, source):
        check(isinstance(source, FeatureBatch), "expected a feature batch")
        b, t, d = source.data.shape
        time = (t + self.stride - 1) // self.stride
        width = self.width(d)
        check(b * time * width <= self.max_elements, "spliced batch exceeds budget")
        clock = source.clock
        if clock is not None:
            clock = clock.downsample(self.stride, kernel=self.context,
                                      dilation=self.dilation, left=self.left * self.dilation)
        device = source.data.device
        centers = torch.arange(time, device=device) * self.stride
        context = torch.arange(-self.left, self.right + 1, device=device) * self.dilation
        locations = centers[None, :, None] + context[None, None, :]
        lengths = source.lengths[:, None, None]
        active = centers[None, :, None] < lengths
        if self.padding == "zero":
            active = active & (locations >= 0) & (locations < lengths)
        if self.padding == "reflect":
            last = (lengths - 1).clamp_min(0)
            cycle = locations % (last * 2).clamp_min(1)
            indices = last - (cycle - last).abs()
        else:
            indices = torch.minimum(locations, lengths - 1).clamp_min(0)
        index = indices.reshape(b, -1, 1).expand(-1, -1, d)
        gathered = source.data.gather(1, index).reshape(b, time, self.context, d)
        values = torch.where(active[:, :, :, None], gathered, 0.)
        output_lengths = (source.lengths + self.stride - 1) // self.stride
        return FeatureBatch(values.flatten(2), output_lengths, clock)
