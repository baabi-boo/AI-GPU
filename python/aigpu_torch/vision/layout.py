# SPDX-License-Identifier: Apache-2.0
"""Translate PyTorch image axes, strides and optional batch dimensions."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..kernels.execution import check, dims, select


LAYOUTS = ("preserve", "channels_first", "channels_last")


def image_shape(batch, channels, extent, last):
    return (batch, *extent, channels) if last else (batch, channels, *extent)


def _packed(tensor):
    if tensor.ndim == 4:
        fmt = torch.channels_last
    elif tensor.ndim == 5:
        fmt = torch.channels_last_3d
    else:
        return False
    return not tensor.is_contiguous() and tensor.is_contiguous(memory_format=fmt)


@dataclass(frozen=True, slots=True)
class Image:
    """A batch in native layout. Reorder is a view, staging copies logical values."""

    batch: int
    channels: int
    extent: tuple[int, ...]
    single: bool
    last: bool
    reorder: bool

    @classmethod
    def describe(cls, tensor, layout, rank=None):
        select(layout, LAYOUTS, "layout")
        shape = dims(tensor, "image", minimum=2, maximum=5)
        single = rank is not None and len(shape) == rank + 1
        if single:
            shape = (1, *shape)
        check(3 <= len(shape) <= 5 and (rank is None or len(shape) == rank + 2),
              "image rank and spatial operator differ")
        reorder = layout == "preserve" and not single and _packed(tensor)
        last = layout == "channels_last"
        spatial = shape[1:-1] if last else shape[2:]
        channels = shape[-1] if last else shape[1]
        return cls(shape[0], channels, spatial, single, last or reorder, reorder)

    @property
    def native_shape(self):
        return self.shape(self.extent)

    def shape(self, target, channels=None):
        return image_shape(self.batch, self.channels if channels is None else channels, target, self.last)

    def pack(self, value, *, mask=False):
        if value is None:
            return None
        rank = len(self.extent) + 2 - int(self.single) - int(mask)
        dims(value, "mask" if mask else "image", minimum=rank, maximum=rank)
        if self.single:
            return value.unsqueeze(0)
        if self.reorder and not mask:
            return value.movedim(1, -1)
        return value

    def unpack(self, tensor):
        if self.single:
            return tensor.squeeze(0)
        if self.reorder:
            return tensor.movedim(-1, 1)
        return tensor

    def output_size(self, requested, channels):
        if requested is None or type(requested) is int:
            return requested
        check(isinstance(requested, (list, tuple)), "expected spatial or full output size")
        rank = len(self.extent)
        if len(requested) == rank:
            return tuple(requested)
        check(len(requested) == rank + 2 - self.single, "invalid full output size")
        shape = (1, *requested) if self.single else tuple(requested)
        last = self.last and not self.reorder
        check(all(type(n) is int for n in shape)
              and self.batch == shape[0] and channels == shape[-1 if last else 1],
              "requested batch or channel count cannot be produced")
        return shape[1:-1] if last else shape[2:]
