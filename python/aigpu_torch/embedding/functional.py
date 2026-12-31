# SPDX-License-Identifier: Apache-2.0
"""Embedding functions with explicit or PyTorch-managed pullbacks."""

from __future__ import annotations

from dataclasses import replace

import torch
from torch.autograd.function import once_differentiable

from ..kernels.execution import check
from ..nn.base import boolean, session_type
from ..precision import Plane
from .native import Job
from .routing import Derivatives, Layout, Renorm
from .rows import Rows, convert


def _job(weight, indices, offsets, mode, padding_idx, include_last_offset,
         per_sample_weights, renorm, derivatives, winners):
    layout = Layout.infer(weight, indices, offsets, per_sample_weights, mode=mode,
                          padding_idx=padding_idx, include_last_offset=include_last_offset,
                          renorm=renorm)
    check(isinstance(derivatives, Derivatives), "expected embedding Derivatives")
    return Job(layout, derivatives, winners)


def estimate(session, indices, weight, offsets=None, *, mode="lookup", padding_idx=None,
             include_last_offset=False, per_sample_weights=None, renorm=None,
             derivatives=Derivatives(), winners=False):
    """Admit an explicit job and return its staging volumes without reading token contents."""
    session_type(session)
    job = _job(weight, indices, offsets, mode, padding_idx, include_last_offset,
               per_sample_weights, renorm, derivatives, winners)
    return job.submit(session, estimate=True)


def evaluate(session, indices, weight, offsets=None, *, mode="lookup", padding_idx=None,
             include_last_offset=False, per_sample_weights=None, renorm=None,
             derivatives=Derivatives(), upstream=None, winners=False):
    """Perform one nonmutating forward and optional explicit backward in FP32.

    Packed and dense inputs can supply a table derivative. For a packed
    input it is with respect to the represented floating rows. A norm
    request returns replacements separately, treating the clipped values
    as leaves. Use embedding or embedding_bag for automatic derivatives.
    """
    session_type(session)
    job = _job(weight, indices, offsets, mode, padding_idx, include_last_offset,
               per_sample_weights, renorm, derivatives, winners)
    check(bool(derivatives.names) == (upstream is not None), "upstream and derivatives must agree")
    args = weight, indices, offsets, per_sample_weights, upstream
    job.layout.verify(*args)
    return job.submit(session, args)


@torch.no_grad()
def renorm_(session, indices, weight, max_norm, norm_type=2., *, epsilon=1e-7):
    """Normalize referenced dense rows in place after staging all replacements."""
    check(not isinstance(weight, Plane), "renorm_ needs a mutable floating table")
    config = Renorm(max_norm, norm_type, epsilon)
    result = evaluate(session, indices, weight, renorm=config)
    if result.report.clipped:
        result.updates.replace_(weight)
    return result.report


def _save(ctx, weight, indices, offsets, samples, snapshot):
    packed = isinstance(weight, Plane)
    data = weight.payload if packed else weight
    scales = weight.scales if packed else None
    if snapshot:
        # Future forwards with max_norm may clip additional rows before
        # backward. The earlier derivative must see its own normalized
        # values, particularly for weights of individual SUM samples.
        data = data.detach().clone()
    ctx.save_for_backward(data, scales, indices, offsets, samples)


def _restore(ctx):
    data, scales, indices, offsets, samples = ctx.saved_tensors
    table = ctx.layout.table
    if table.format is None:
        weight = data
    else:
        weight = Plane(table.format, table.shape, table.columns, table.multiplier, data, scales)
    return weight, indices, offsets, samples


class _Embedding(torch.autograd.Function):
    @staticmethod
    def forward(ctx, weight, samples, indices, offsets, session, layout, derivatives, snapshot):
        result = Job(layout, Derivatives(), False).submit(
            session, (weight, indices, offsets, samples, None))
        ctx.session = session
        ctx.layout = layout
        ctx.derivatives = derivatives
        if derivatives.names:
            _save(ctx, weight, indices, offsets, samples, snapshot)
        return convert(result.output, layout.device, layout.table.dtype, "embedding activation")

    @staticmethod
    @once_differentiable
    def backward(ctx, upstream):
        layout = ctx.layout
        operands = (*_restore(ctx), upstream)
        result = Job(layout, ctx.derivatives, False).submit(ctx.session, operands)
        table = result.table_gradient
        if isinstance(table, Rows):
            table = table.to(layout.device, layout.table.dtype).sparse()
        elif table is not None:
            table = convert(table, layout.device, layout.table.dtype, "embedding derivative")
        samples = result.sample_gradient
        if samples is not None:
            samples = convert(samples, layout.device, layout.sample_dtype, "sample derivative")
        return table, samples, None, None, None, None, None, None


def _needs(value):
    return torch.is_grad_enabled() and isinstance(value, torch.Tensor) and value.requires_grad


def _apply(session, indices, weight, offsets, mode, padding_idx, max_norm, norm_type,
           scale_grad_by_freq, sparse, per_sample_weights, include_last_offset):
    session_type(session)
    boolean(scale_grad_by_freq, "scale_grad_by_freq")
    boolean(sparse, "sparse")
    layout = Layout.infer(weight, indices, offsets, per_sample_weights, mode=mode,
                          padding_idx=padding_idx, include_last_offset=include_last_offset, renorm=None)
    table_grad = _needs(weight)
    samples_grad = _needs(per_sample_weights)
    if sparse:
        check(layout.table.format is None, "packed tables use explicit row derivatives")
        check(layout.device.type == "cpu", "sparse autograd needs CPU weights, use evaluate for compact rows")
    derivatives = Derivatives(table_grad, samples_grad, sparse and table_grad,
                              scale_grad_by_freq and table_grad)
    if max_norm is not None:
        check(layout.table.format is None, "mutable max_norm requires a dense table")
        for other in (indices, offsets, per_sample_weights):
            if other is not None:
                check(not torch._C._overlaps(weight, other), "mutable weights alias another input")
        norm = Renorm(max_norm, norm_type)
        # Check the complete forward, including bag boundaries, before
        # publishing any row. A second read uses the rounded storage
        # dtype of the table as the source of the training operation.
        preview = Job(replace(layout, renorm=norm), Derivatives(), False)
        clipped = preview.submit(session, (weight, indices, offsets, per_sample_weights, None))
        if clipped.report.clipped:
            clipped.updates.replace_(weight)
    return _Embedding.apply(weight, per_sample_weights, indices, offsets, session, layout,
                            derivatives, max_norm is not None)


def embedding(session, indices, weight, *, padding_idx=None, max_norm=None, norm_type=2.,
              scale_grad_by_freq=False, sparse=False):
    """Select rows in arbitrary index shape, preserving stored padding values."""
    return _apply(session, indices, weight, None, "lookup", padding_idx, max_norm, norm_type,
                  scale_grad_by_freq, sparse, None, False)


def embedding_bag(session, indices, weight, offsets=None, *, mode="mean", padding_idx=None,
                  max_norm=None, norm_type=2., scale_grad_by_freq=False, sparse=False,
                  per_sample_weights=None, include_last_offset=False):
    """Pool fixed or variable token segments. Empty and all-padding segments produce zeros."""
    check(mode in ("sum", "mean", "max"), "bag mode must be sum, mean or max")
    return _apply(session, indices, weight, offsets, mode, padding_idx, max_norm, norm_type,
                  scale_grad_by_freq, sparse, per_sample_weights, include_last_offset)
