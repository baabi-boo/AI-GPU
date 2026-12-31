# SPDX-License-Identifier: Apache-2.0
"""Convolution, pooling, indexed reconstruction and patch ATen adapters."""

from __future__ import annotations

from functools import partial

import torch

from ..kernels.execution import check
from ..vision import Convolution, Patches, Pooling, Unpool
from ..vision.window import vector


def _repeat(value, rank, label, minimum=1):
    # ATen accepts both a single value and a vector for these parameters.
    if isinstance(value, (tuple, list)) and len(value) == 1:
        value = value[0]
    return vector(value, rank, label, minimum)


def _convolution(session, input, weight, bias, stride, padding, dilation,
                 transposed, output_padding, groups):
    rank = input.ndim - 2
    check(1 <= rank <= 3 and weight.ndim == input.ndim, "invalid convolution rank")
    check(weight.dtype == input.dtype and (bias is None or bias.dtype == input.dtype),
          "convolution inputs must have matching dtypes")
    spec = Convolution(stride=_repeat(stride, rank, "stride"),
                       padding=_repeat(padding, rank, "padding", 0),
                       dilation=_repeat(dilation, rank, "dilation"), groups=groups,
                       transpose=transposed,
                       output_padding=_repeat(output_padding, rank, "output_padding", 0))
    return spec(session, input, weight, bias)


def _pool_spec(rank, mode, kernel_size, stride, padding, ceil_mode, **options):
    kernel = _repeat(kernel_size, rank, "kernel")
    steps = _repeat(stride, rank, "stride") if stride else kernel
    widths = _repeat(padding, rank, "padding", 0)
    check(all(2 * p <= k for p, k in zip(widths, kernel, strict=True)),
          "padding cannot exceed half the pooling kernel size")
    return Pooling(mode, kernel, steps, widths, ceil_mode=ceil_mode, **options)


def _average(rank, session, self, kernel_size, stride, padding,
             ceil_mode, count_include_pad, divisor_override):
    plan = _pool_spec(rank, "mean", kernel_size, stride, padding, ceil_mode,
                      include_pad=count_include_pad, divisor=divisor_override)
    return plan(session, self)


def _maximum(rank, session, self, kernel_size, stride, padding, dilation, ceil_mode):
    gaps = _repeat(dilation, rank, "dilation")
    plan = _pool_spec(rank, "max", kernel_size, stride, padding, ceil_mode,
                      dilation=gaps, return_indices=True)
    # A gap larger than the input can create a completely empty padded
    # window. Such a case has no representable finite argmax.
    check(all(gap <= n or k == 1 for n, gap, k in
              zip(self.shape[-rank:], gaps, plan.kernel_size, strict=True)),
          "pooling dilation can skip every input sample")
    return tuple(plan(session, self))


def _adaptive(rank, mode, session, self, output_size):
    maximum = mode == "max"
    plan = Pooling(mode, output_size=vector(output_size, rank, "output_size"),
                   return_indices=maximum)
    result = plan(session, self)
    return tuple(result) if maximum else result


def _unpool(rank, session, self, indices, output_size, stride=None, padding=None):
    if stride is not None:
        vector(stride, rank, "stride")
        vector(padding, rank, "padding", 0)
    check(indices.shape == self.shape and indices.dtype == torch.int64,
          "unpool requires same-shape int64 indices")
    # The native scatter API has an explicit skip marker (-1). ATen
    # unpool has no such marker. Reject it before the native call.
    plan = Unpool(vector(output_size, rank, "output_size"), collision="reject")
    plan.estimate(session, self, indices, gradients=())
    check(indices.min().item() >= 0, "invalid negative unpool index")
    return plan(session, self, indices)


def _unfold(session, self, kernel_size, dilation, padding, stride):
    check(self.ndim in (3, 4), "im2col requires a single image or a batch")
    patches = Patches.resolve(tuple(self.shape[-2:]), kernel_size, dilation=dilation,
                              padding=padding, stride=stride)
    return patches.extract(session, self)


def _fold(session, self, output_size, kernel_size, dilation, padding, stride):
    check(self.ndim in (2, 3), "col2im requires a matrix or batched matrices")
    patches = Patches.resolve(vector(output_size, 2, "output_size"), kernel_size,
                              dilation=dilation, padding=padding, stride=stride)
    return patches.fold(session, self)


def handlers():
    yield "convolution", _convolution
    yield "im2col", _unfold
    yield "col2im", _fold
    # The one-dimensional pooling composites promote to a singleton
    # spatial dimension and redispatch to these same 2D primitives.
    for rank in (2, 3):
        yield f"avg_pool{rank}d", partial(_average, rank)
        yield f"max_pool{rank}d_with_indices", partial(_maximum, rank)
        yield f"_adaptive_avg_pool{rank}d", partial(_adaptive, rank, "mean")
        yield f"adaptive_max_pool{rank}d", partial(_adaptive, rank, "max")
        yield f"max_unpool{rank}d", partial(_unpool, rank)
