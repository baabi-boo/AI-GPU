# SPDX-License-Identifier: Apache-2.0
"""Reusable pointwise device functions for prefix and reduction kernels.

Import these names into kernel scope. The frontend captures each
transitively used definition in the specialization archive.
"""

from .. import language as tl
from ..linker import inline


@inline(effects="pure")
def compose(previous_scale: tl.float32, previous_shift: tl.float32,
            next_scale: tl.float32, next_shift: tl.float32):
    """Compose FP32 affine state updates in temporal order."""
    return next_scale * previous_scale, next_scale * previous_shift + next_shift


@inline(effects="pure")
def compose_complex(ar: tl.float32, ai: tl.float32, br: tl.float32, bi: tl.float32,
                    cr: tl.float32, ci: tl.float32, dr: tl.float32, di: tl.float32):
    """Compose complex affine updates in split real and imaginary representation."""
    return cr*ar - ci*ai, cr*ai + ci*ar, (cr*br - ci*bi) + dr, (cr*bi + ci*br) + di


@inline(effects="pure")
def largest(left, left_id: tl.int32, right, right_id: tl.int32):
    """Choose maximum score and smaller row ID on ties for finite values."""
    prefer = (left > right) | ((left == right) & (left_id < right_id))
    return tl.where(prefer, left, right), tl.where(prefer, left_id, right_id)


@inline(effects="pure")
def merge_norm(a: tl.float32, u: tl.float32, b: tl.float32, v: tl.float32):
    """Merge finite (scale, sum of scaled squares) pairs without squaring the scale."""
    scale = tl.maximum(a, b)
    safe = tl.where(scale == 0., 1., scale)
    left = tl.square(a/safe) * u
    right = tl.square(b/safe) * v
    return scale, left + right


@inline(effects="pure")
def merge_moments(nx: tl.float32, mx: tl.float32, sx: tl.float32,
                  ny: tl.float32, my: tl.float32, sy: tl.float32):
    """Merge positive counts, means and sums of squared deviations in FP32."""
    n = nx + ny
    delta = my - mx
    ratio = ny / n
    return n, mx + delta * ratio, (sx + sy) + tl.square(delta) * (nx * ratio)


@inline(effects="pure")
def merge_logsumexp(left: tl.float32, u: tl.float32, right: tl.float32, v: tl.float32):
    """Merge maxima and sums of shifted exponentials. Inputs must be finite."""
    peak = tl.maximum(left, right)
    return peak, u * tl.exp(left - peak) + v * tl.exp(right - peak)


@inline(effects="pure")
def merge_softmax(m0: tl.float32, d0: tl.float32, v0: tl.float32,
                  m1: tl.float32, d1: tl.float32, v1: tl.float32):
    """Merge finite logit maxima, exponential sums and normalized weighted means."""
    peak = tl.maximum(m0, m1)
    a = d0 * tl.exp(m0 - peak)
    b = d1 * tl.exp(m1 - peak)
    total = a + b
    return peak, total, v0 * (a / total) + v1 * (b / total)


@inline(effects="pure")
def prefix_norm(value, axis: tl.constexpr, *, reverse: tl.constexpr = False,
                strategy: tl.constexpr = "tree"):
    """Euclidean norms of every nonempty prefix of a finite FP32 block."""
    state = tl.abs(value), tl.full(value.shape, 1., tl.float32)
    scale, sums = tl.associative_scan(state, axis, merge_norm, reverse, strategy=strategy)
    return scale * tl.sqrt(sums)


@inline(effects="pure")
def prefix_stats(value, axis: tl.constexpr, *, reverse: tl.constexpr = False,
                 strategy: tl.constexpr = "tree"):
    """Mean and population variance of nonempty prefixes with finite FP32 intermediates."""
    count = tl.full(value.shape, 1., tl.float32)
    initial = count, value, tl.zeros_like(value)
    n, mean, scatter = tl.associative_scan(initial, axis, merge_moments, reverse, strategy=strategy)
    return mean, scatter / n


@inline(effects="pure")
def prefix_logsumexp(value, axis: tl.constexpr, *, reverse: tl.constexpr = False,
                     strategy: tl.constexpr = "tree"):
    """Cumulative log of a sum of exponentials of finite FP32 values."""
    initial = value, tl.full(value.shape, 1., tl.float32)
    peak, sums = tl.associative_scan(initial, axis, merge_logsumexp, reverse, strategy=strategy)
    return peak + tl.log(sums)


@inline(effects="pure")
def prefix_softmax(logits, values, axis: tl.constexpr, *, reverse: tl.constexpr = False,
                   strategy: tl.constexpr = "tree"):
    """One scalar feature pooled by softmax over every prefix of finite FP32 logits."""
    initial = logits, tl.full(logits.shape, 1., tl.float32), values
    peak, sums, mean = tl.associative_scan(initial, axis, merge_softmax, reverse, strategy=strategy)
    return mean
