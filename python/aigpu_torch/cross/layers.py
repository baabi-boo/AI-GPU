# SPDX-License-Identifier: Apache-2.0
"""Batched encoder-decoder attention modules and packed MHA parameter import."""

from __future__ import annotations

from dataclasses import asdict, replace

import torch
from torch import nn

from ..kernels.execution import check, dims, integer, scalar
from ..nn.base import Bound, boolean, factory_options, optional
from ..nn.conversion import projection_options
from .native import Attention
from .partition import Partition
from .visibility import Visibility


def _activation(tensor, name):
    return dims(tensor, name, minimum=3, maximum=3)


def _probability(value):
    rounded = scalar(value, "dropout probability", low=0.)
    check(rounded < 1., "dropout probability must be smaller than one")
    return rounded


def _projection(layer, heads, features):
    weight = layer.weight.reshape(heads, features, layer.in_features)
    bias = None if layer.bias is None else layer.bias.reshape(heads, features)
    return weight, bias


def _mha_projections(layer):
    if layer.in_proj_weight is None:
        weights = layer.q_proj_weight, layer.k_proj_weight, layer.v_proj_weight
    else:
        weights = layer.in_proj_weight.chunk(3, dim=0)
    if layer.in_proj_bias is None:
        biases = (None,) * 3
    else:
        biases = layer.in_proj_bias.chunk(3, dim=0)
    return (*zip(weights, biases, strict=True), (layer.out_proj.weight, layer.out_proj.bias))


def _copy_projection(layer, weight, bias):
    check(weight is not None and layer.weight.shape == weight.shape, "inconsistent input projection")
    check((layer.bias is None) == (bias is None), "inconsistent projection bias")
    layer.weight.copy_(weight).requires_grad_(weight.requires_grad)
    if layer.bias is not None:
        layer.bias.copy_(bias).requires_grad_(bias.requires_grad)


def _validate_mha(layer):
    check(type(layer) is nn.MultiheadAttention, "expected an unmodified torch.nn.MultiheadAttention")
    check(layer.batch_first, "expected a batch-first module")
    check(layer.kdim == layer.vdim, "key and value projections must consume the same memory width")
    check(not layer.add_zero_attn and layer.bias_k is None and layer.bias_v is None,
          "synthetic key/value tokens cannot be fused")
    return projection_options(layer, "MHA")


class CrossAttention(Bound, nn.Module):
    """Fused native grouped attention, optional independent RMS norms and residual.

    Query and memory tensors use batch-first layout. An absent memory
    makes this self-attention when query and memory widths agree. Keys
    and values always share an input, even with separate projection widths.
    """

    def __init__(self, session, width, heads, *, memory_width=None, output_width=None,
                 groups=None, depth=None, values=None, bias=True, spec=Attention(),
                 dropout=0., gains=True, learn_temperature=False, slopes=False,
                 layer_scale=None, partition=None, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "input width")
        self.heads = integer(heads, "heads")
        self.memory_width = width if memory_width is None else integer(memory_width, "memory width")
        self.output_width = width if output_width is None else integer(output_width, "output width")
        self.groups = heads if groups is None else integer(groups, "groups")
        check(heads % self.groups == 0, "heads must be divisible by groups")
        if depth is None:
            check(width % heads == 0, "a non-divisible input width requires an explicit head depth")
            depth = width // heads
        self.depth = integer(depth, "query/key depth")
        self.values = self.depth if values is None else integer(values, "value depth")
        self.bias = boolean(bias, "bias")
        self.dropout = _probability(dropout)
        check(isinstance(spec, Attention) and spec.multiplier is None,
              "use the dropout argument to configure the layer's keep multiplier")
        check(partition is None or isinstance(partition, Partition), "expected a Partition")
        self.spec = spec
        self.partition = partition
        boolean(gains, "gains")
        boolean(learn_temperature, "learn_temperature")
        boolean(slopes, "slopes")
        options = factory_options(device, dtype)
        initial_scale = None if layer_scale is None else scalar(layer_scale, "initial layer scale")
        q = integer(heads * depth, "query features")
        k = integer(self.groups * depth, "key features")
        v = integer(self.groups * self.values, "value features")
        joined = integer(heads * self.values, "context features")
        self.q_proj = nn.Linear(width, q, bias=bias, **options)
        self.k_proj = nn.Linear(self.memory_width, k, bias=bias, **options)
        self.v_proj = nn.Linear(self.memory_width, v, bias=bias, **options)
        self.out_proj = nn.Linear(joined, self.output_width, bias=bias, **options)
        optional(self, "input_gain", (width,), options, spec.normalize_input and gains)
        optional(self, "memory_gain", (self.memory_width,), options, spec.normalize_memory and gains)
        optional(self, "log_head_scale", (heads,), options, learn_temperature)
        optional(self, "slope", (heads,), options, slopes)
        optional(self, "layer_scale", (self.output_width,), options, initial_scale is not None)
        with torch.no_grad():
            for field in (self.input_gain, self.memory_gain):
                if field is not None:
                    field.fill_(1.)
            for field in (self.log_head_scale, self.slope):
                if field is not None:
                    field.zero_()
            if self.layer_scale is not None:
                self.layer_scale.fill_(initial_scale)

    @classmethod
    @torch.no_grad()
    def from_multihead(cls, session, layer, *, partition=None, recompute=False):
        """Copy ordinary MHA parameters, preserving mode and trainability."""
        options = _validate_mha(layer)
        # Initialize on CPU with a restored RNG before copying. Import
        # must not change the next dropout decision on either device.
        with torch.random.fork_rng(devices=[]):
            result = cls(session, layer.embed_dim, layer.num_heads, memory_width=layer.kdim,
                         bias=layer.in_proj_bias is not None, dropout=layer.dropout,
                         spec=Attention(recompute=recompute), partition=partition,
                         device="cpu", dtype=options["dtype"])
        result.to(device=options["device"])
        projections = result.q_proj, result.k_proj, result.v_proj, result.out_proj
        for target, (weight, bias) in zip(projections, _mha_projections(layer), strict=True):
            _copy_projection(target, weight, bias)
        return result.train(layer.training)

    def _shape(self, input, memory):
        b, q, w = _activation(input, "input")
        banks, keys, channels = _activation(memory, "memory")
        check(w == self.width and channels == self.memory_width, "input or memory width mismatch")
        check(banks == (1 if self.spec.shared else b), "incorrect memory batch count")
        check(input.device == memory.device, "query and memory must share device")
        return b, q, keys

    def sample_keep(self, input, memory=None, *, generator=None):
        """Draw and retain the mask externally to replay a checkpoint."""
        batch, length, keys = self._shape(input, input if memory is None else memory)
        if not self.training or not self.dropout:
            check(generator is None, "a generator requires active dropout")
            return None
        draw = torch.rand((batch, length, self.heads, keys), device=input.device,
                          dtype=torch.float32, generator=generator)
        return draw >= self.dropout

    def _operands(self, input, memory, residual, visibility, keep):
        b, q, k = self._shape(input, memory)
        check(isinstance(visibility, Visibility), "expected a Visibility")
        masks = visibility.arguments(b, q, k, input.device)
        q_weight, bq = _projection(self.q_proj, self.heads, self.depth)
        k_weight, bk = _projection(self.k_proj, self.groups, self.depth)
        v_weight, bv = _projection(self.v_proj, self.groups, self.values)
        out = self.out_proj.weight.reshape(self.output_width, self.heads, self.values)
        scales = None if self.log_head_scale is None else self.log_head_scale.float().exp()
        return dict(input=input, memory=memory, wq=q_weight, wk=k_weight, wv=v_weight, wo=out,
                    bq=bq, bk=bk, bv=bv, bo=self.out_proj.bias, input_gain=self.input_gain,
                    memory_gain=self.memory_gain, head_scale=scales, slope=self.slope,
                    layer_scale=self.layer_scale, residual=residual, keep=keep, **masks)

    def _descriptor(self, offset):
        spec = self.spec if offset is None else replace(self.spec, offset=offset)
        if self.training and self.dropout:
            spec = replace(spec, multiplier=1. / (1. - self.dropout))
        return spec

    def estimate(self, input, memory=None, *, residual=None, visibility=Visibility(),
                 offset=None, gradients=None):
        """Estimate the active request without drawing dropout decisions."""
        spec = self._descriptor(offset)
        memory = input if memory is None else memory
        b, q, k = self._shape(input, memory)
        keep = None
        if spec.multiplier is not None:
            keep = torch.ones((), device=input.device, dtype=torch.bool).expand(b, q, self.heads, k)
        args = self._operands(input, memory, residual, visibility, keep)
        if gradients is None and not torch.is_grad_enabled():
            gradients = ()
        if self.partition is None:
            return spec.estimate(self.session, **args, gradients=gradients)
        return self.partition.estimate(self.session, spec, **args, gradients=gradients)

    def forward(self, input, memory=None, *, residual=None, visibility=Visibility(), offset=None,
                keep=None, generator=None):
        spec = self._descriptor(offset)
        memory = input if memory is None else memory
        if keep is not None:
            check(generator is None and spec.multiplier is not None, "unexpected explicit dropout mask")
        else:
            keep = self.sample_keep(input, memory, generator=generator)
        args = self._operands(input, memory, residual, visibility, keep)
        if self.partition is None:
            return spec(self.session, **args)
        return self.partition(self.session, spec, **args)

    def get_extra_state(self):
        return dict(version=1, spec=asdict(self.spec), dropout=self.dropout,
                    heads=self.heads, groups=self.groups, depth=self.depth, values=self.values)

    def set_extra_state(self, state):
        check(state == self.get_extra_state(), "cross-attention geometry or training policy changed")

    def extra_repr(self):
        return (f"width={self.width}, memory_width={self.memory_width}, output_width={self.output_width}, "
                f"heads={self.heads}, groups={self.groups}, depth={self.depth}, values={self.values}, "
                f"dropout={self.dropout:g}, shared={self.spec.shared}")
