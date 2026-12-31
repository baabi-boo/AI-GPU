# SPDX-License-Identifier: Apache-2.0
"""Keep discrete ATen nearest selections compatible with B2's rational resizing."""

from __future__ import annotations

import torch

from ..kernels.execution import F32, check
from ..vision import GridSample, Resize


_EXACT_FLOAT = 1 << 24
_CHUNK = 16384


def _axis(positions, n, m, exact, factor):
    """ATen computes the reciprocal scale once in FP32 and floors the product."""
    if not exact and (m == n or m == 2 * n):
        return positions if m == n else positions >> 1
    scale = F32(n / m if factor is None else 1. / factor).value
    if exact:
        result = ((positions.double() + .5) * scale).float()
    else:
        result = positions.float() * scale
    return result.floor().clamp_max_(n - 1).long()


def _same_axis(n, m, exact, factor):
    # Identical legacy extents and exact doubling have dedicated ATen paths.
    if not exact and (m == n or m == 2 * n):
        return True
    for start in range(0, m, _CHUNK):
        sites = torch.arange(start, min(start + _CHUNK, m), dtype=torch.int64, device="cpu")
        reference = _axis(sites, n, m, exact, factor)
        if exact:
            native = ((sites * 2 + 1) * n) // (2 * m)
        else:
            native = sites * n // m
        if not torch.equal(reference, native):
            return False
    return True


def nearest_resize(session, x, target, mode, factors):
    """Use a shared pixel field when an FP32 boundary falls in a different bin.

    The host comparison is separable and uses bounded integer chunks.
    Only axis positions are evaluated here. The image and its pullback
    stay on the native resize or native grid-sampling route.
    """
    shape = tuple(x.shape[2:])
    exact = mode == "nearest-exact"
    check(all(0 < n <= _EXACT_FLOAT for n in (*shape, *target)),
          "nearest axes must fit exactly in FP32 pixel coordinates")
    axes = tuple(zip(shape, target, factors, strict=True))
    if all(_same_axis(n, m, exact, factor) for n, m, factor in axes):
        return Resize(target, mode)(session, x)

    # Ask the session for admission using a broadcast scalar before
    # allocating the dense coordinate field. It is shared across batches.
    plan = GridSample(target, "nearest", units="pixels")
    proxy = torch.zeros((), device=x.device, dtype=torch.float32).expand(*target, len(target))
    plan.estimate(session, x, proxy, gradients=())
    vectors = []
    for n, m, factor in axes:
        positions = torch.arange(m, device="cpu", dtype=torch.int64)
        vectors.append(_axis(positions, n, m, exact, factor).float())
    components = torch.meshgrid(*vectors, indexing="ij")
    field = torch.stack(tuple(reversed(components)), dim=-1)
    return plan(session, x, field.to(device=x.device))


def nearest_pixels(grid, shape, aligned):
    """Unnormalize in FP32 on the PyTorch side before the nearest tie decision.

    The general native sampler evaluates a fused FP64 transform. In
    nearest mode even a sub-ulp difference can change the selected pixel.
    Retaining the operations in the graph propagates the zero grid adjoint.
    """
    check(all(0 < n <= _EXACT_FLOAT for n in shape), "nearest spatial extent exceeds FP32 precision")
    widths = torch.tensor(tuple(reversed(shape)), dtype=torch.float32, device="cpu").to(grid.device)
    unit = grid.float() + 1.
    if aligned:
        return (unit * .5) * (widths - 1.)
    return (unit * widths - 1.) * .5
