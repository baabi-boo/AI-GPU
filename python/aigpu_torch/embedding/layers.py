# SPDX-License-Identifier: Apache-2.0
"""Trainable B2 embedding modules, weight tying and frozen compact bases."""

from __future__ import annotations

import math

import torch
from torch import nn

from ..kernels.execution import FLOATS, check, dims, integer, scalar, select
from ..kernels.operators import linear
from ..nn.base import Bound, boolean, factory_options, optional, session_type
from ..precision import Plane, encode
from ..precision.recipe import exact
from .functional import embedding, embedding_bag
from .routing import MODES, Renorm, padding


def _options(session, rows, width, pad, maximum, order, freq, sparse,
             device, dtype, weight, freeze):
    session_type(session)
    integer(rows, "vocabulary")
    integer(width, "width")
    boolean(freq, "scale_grad_by_freq")
    boolean(sparse, "sparse")
    boolean(freeze, "freeze")
    if maximum is not None:
        Renorm(maximum, order)
    if weight is not None:
        check(dims(weight, "initial weight") == (rows, width), "initial embedding shape mismatch")
        check(device is None and dtype is None, "initial weights already select device and dtype")
        device = weight.device
        dtype = weight.dtype
    options = factory_options(device, dtype)
    if sparse and device is not None:
        check(torch.device(device).type == "cpu", "sparse autograd requires a CPU table")
    return dict(padding_idx=padding(pad, rows), max_norm=maximum, norm_type=order,
                scale_grad_by_freq=freq, sparse=sparse, _weight=weight, **options)


def _settings(layer):
    fields = ("padding_idx", "max_norm", "norm_type", "scale_grad_by_freq", "sparse")
    return {key: getattr(layer, key) for key in fields}


def _pretrained(cls, session, weight, freeze, options):
    shape = dims(weight, "pretrained table", minimum=2, maximum=2)
    return cls(session, *shape, _weight=weight, freeze=freeze, **options)


def _wrap(cls, session, original, kind, options):
    check(type(original) is kind, "expected an ordinary PyTorch embedding")
    check(not any((original._forward_hooks, original._forward_pre_hooks, original._backward_hooks,
                   original._backward_pre_hooks, original._load_state_dict_pre_hooks,
                   original._load_state_dict_post_hooks, original._state_dict_hooks,
                   original._state_dict_pre_hooks, original._modules, original._buffers)),
          "cannot convert a layer with module hooks, children or buffers")
    check(original._parameters.keys() == {"weight"}, "unsupported embedding parameters")
    weight = original.weight
    result = cls(session, original.num_embeddings, original.embedding_dim, _weight=weight,
                 freeze=not weight.requires_grad, **_settings(original), **options)
    # Keep the exact leaf object. This preserves optimizers as well as
    # ties between the input vocabulary and a language model's output.
    result.weight = weight
    return result.train(original.training)


class Embedding(Bound, nn.Embedding):
    def __init__(self, session, num_embeddings, embedding_dim, *, padding_idx=None, max_norm=None,
                 norm_type=2., scale_grad_by_freq=False, sparse=False, freeze=False,
                 device=None, dtype=None, _weight=None):
        config = _options(session, num_embeddings, embedding_dim, padding_idx, max_norm,
                          norm_type, scale_grad_by_freq, sparse, device, dtype, _weight, freeze)
        super().__init__(num_embeddings, embedding_dim, _freeze=freeze, **config)
        self._bind(session)

    @classmethod
    def from_pretrained(cls, session, embeddings, freeze=True, **options):
        return _pretrained(cls, session, embeddings, freeze, options)

    @classmethod
    def wrap(cls, session, original):
        return _wrap(cls, session, original, nn.Embedding, {})

    def forward(self, input):
        return embedding(self.session, input, self.weight, **_settings(self))


class EmbeddingBag(Bound, nn.EmbeddingBag):
    def __init__(self, session, num_embeddings, embedding_dim, *, mode="mean", padding_idx=None,
                 max_norm=None, norm_type=2., scale_grad_by_freq=False, sparse=False,
                 include_last_offset=False, freeze=False, device=None, dtype=None, _weight=None):
        select(mode, MODES[1:], "bag mode")
        boolean(include_last_offset, "include_last_offset")
        config = _options(session, num_embeddings, embedding_dim, padding_idx, max_norm,
                          norm_type, scale_grad_by_freq, sparse, device, dtype, _weight, freeze)
        super().__init__(num_embeddings, embedding_dim, mode=mode,
                         include_last_offset=include_last_offset, **config)
        self._bind(session)
        if freeze:
            self.weight.requires_grad_(False)

    @classmethod
    def from_pretrained(cls, session, embeddings, freeze=True, **options):
        return _pretrained(cls, session, embeddings, freeze, options)

    @classmethod
    def wrap(cls, session, original):
        check(type(original) is nn.EmbeddingBag, "expected an ordinary PyTorch embedding bag")
        return _wrap(cls, session, original, nn.EmbeddingBag,
                     dict(mode=original.mode, include_last_offset=original.include_last_offset))

    def forward(self, input, offsets=None, per_sample_weights=None):
        return embedding_bag(self.session, input, self.weight, offsets, mode=self.mode,
                             include_last_offset=self.include_last_offset,
                             per_sample_weights=per_sample_weights, **_settings(self))


def convert(module, session):
    """Replace ordinary embedding children in place. Return a possibly new root.

    First construct the complete replacement set without touching the
    module tree. Preserve repeated submodule references and tied leaves.
    """
    session_type(session)
    check(isinstance(module, nn.Module), "expected a PyTorch module")
    replacements = {}
    for item in module.modules():
        if type(item) is nn.Embedding:
            replacements[id(item)] = Embedding.wrap(session, item)
        elif type(item) is nn.EmbeddingBag:
            replacements[id(item)] = EmbeddingBag.wrap(session, item)
    changes = []
    for parent in module.modules():
        for name, child in parent._modules.items():
            if id(child) in replacements:
                changes.append((parent, name, replacements[id(child)]))
    for parent, name, child in changes:
        parent._modules[name] = child
    return replacements.get(id(module), module)


class FrozenEmbedding(Bound, nn.Module):
    """Packed base and optional factorized trainable vocabulary delta.

    The base stays encoded on the CPU. B2 reads its physical payload
    during lookup. For linear pooling, reduce the low-rank token factors
    before projecting them, so the projection has one row per bag.
    """

    def __init__(self, session, plane, *, mode="lookup", padding_idx=None, include_last_offset=False,
                 rank=0, adapter_scale=None, sparse=False, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(isinstance(plane, Plane) and len(plane.shape) == 2, "expected a packed vocabulary")
        select(mode, MODES, "mode")
        boolean(include_last_offset, "include_last_offset")
        boolean(sparse, "sparse")
        integer(rank, "adapter rank", 0)
        check(mode != "lookup" or not include_last_offset, "lookup does not use offsets")
        check(not rank or mode != "max", "a linear adapter cannot commute with max pooling")
        check(rank or not sparse, "sparse gradients need an adapter")
        if adapter_scale is None:
            adapter_scale = 1. / rank if rank else 0.
        self.adapter_scale = scalar(adapter_scale, "adapter scale")
        check(bool(self.adapter_scale) == bool(rank), "adapter rank and scale disagree")
        self.num_embeddings, self.embedding_dim = plane.shape
        self.mode = mode
        self.padding_idx = padding(padding_idx, self.num_embeddings)
        self.include_last_offset = include_last_offset
        self.sparse = sparse
        self.rank = rank
        self._plane = Plane.from_record(plane.as_record())
        options = factory_options(device, dtype)
        if sparse and device is not None:
            check(torch.device(device).type == "cpu", "sparse adapter gradients require the CPU")
        optional(self, "factors", (self.num_embeddings, rank), options, rank)
        optional(self, "basis", (self.embedding_dim, rank), options, rank)
        self.reset_adapter()

    @classmethod
    @torch.no_grad()
    def from_embedding(cls, session, module, recipe, *, column_major=False, **options):
        boolean(column_major, "column_major")
        check(type(module) in (nn.Embedding, Embedding, nn.EmbeddingBag, EmbeddingBag),
              "expected a supported dense embedding module")
        check(module.max_norm is None, "materialize norm updates before packing a table")
        check(not module.scale_grad_by_freq, "factorized adapters do not scale by frequency")
        bag = isinstance(module, nn.EmbeddingBag)
        encoded = encode(session, module.weight, recipe, columns=column_major, restore=False)
        out = cls(session, encoded.columns if column_major else encoded.rows,
                  padding_idx=module.padding_idx, mode=module.mode if bag else "lookup",
                  include_last_offset=module.include_last_offset if bag else False,
                  device=module.weight.device, dtype=module.weight.dtype, **options)
        return out.train(module.training)

    def reset_adapter(self):
        if self.rank:
            nn.init.zeros_(self.factors)
            nn.init.kaiming_uniform_(self.basis, a=math.sqrt(5))

    @property
    def packed_bytes(self):
        return self._plane.nbytes

    def weight_plane(self):
        return Plane.from_record(self._plane.as_record())

    @torch.no_grad()
    def effective_weight(self):
        """Export one detached FP32 table using the represented base."""
        base = self._plane.dequantize()
        if self.rank:
            with torch.autocast(device_type="cpu", enabled=False):
                delta = self.factors.cpu().float() @ self.basis.cpu().float().T
                base.add_(delta, alpha=self.adapter_scale)
            if not bool(base.isfinite().all()):
                raise FloatingPointError("cannot export nonfinite embedding adapter")
        return base

    def _lookup(self, input, table, offsets, samples, sparse):
        if self.mode == "lookup":
            check(offsets is None and samples is None, "lookup accepts only indices")
            return embedding(self.session, input, table, padding_idx=self.padding_idx, sparse=sparse)
        return embedding_bag(self.session, input, table, offsets, mode=self.mode, sparse=sparse,
                             padding_idx=self.padding_idx, per_sample_weights=samples,
                             include_last_offset=self.include_last_offset)

    def forward(self, input, offsets=None, per_sample_weights=None):
        if self.rank:
            check(self.factors.device == input.device and self.basis.device == input.device,
                  "adapter and token devices differ")
            check(self.factors.dtype == self.basis.dtype and self.basis.dtype in FLOATS,
                  "adapter operands require matching floating types")
        base = self._lookup(input, self._plane, offsets, per_sample_weights, False)
        if not self.rank:
            return base
        reduced = self._lookup(input, self.factors, offsets, per_sample_weights, self.sparse)
        if reduced.numel():
            delta = linear(self.session, reduced.float(), self.basis.float())
        else:
            # Preserve both gradient edges when there are no rows and
            # the fixed-shape matrix kernel has no valid work to launch.
            delta = reduced.float() @ self.basis.float().T
        if self.mode == "lookup" and self.padding_idx is not None:
            # A checkpoint can contain a nonzero padding factor. Read
            # its value, but suppress even the shared basis derivative
            # at these positions, just like the original vocabulary.
            pad = input.eq(self.padding_idx).unsqueeze(-1)
            delta = torch.where(pad, delta.detach(), delta)
        return base + self.adapter_scale * delta

    def _config(self):
        return dict(version=1, mode=self.mode, padding=self.padding_idx, rank=self.rank,
                    scale=self.adapter_scale, explicit_end=self.include_last_offset, sparse=self.sparse)

    def get_extra_state(self):
        return {"config": self._config(), "weight": self._plane.as_record()}

    def set_extra_state(self, state):
        exact(state, ("config", "weight"), "packed embedding state")
        expected = self._config()
        config = state["config"]
        exact(config, tuple(expected), "packed embedding configuration")
        check(all(type(config[k]) is type(v) and config[k] == v for k, v in expected.items()),
              "packed embedding configuration mismatch")
        candidate = Plane.from_record(state["weight"])
        check((candidate.format, candidate.shape, candidate.column_major)
              == (self._plane.format, self._plane.shape, self._plane.column_major),
              "packed embedding layout changed")
        self._plane = candidate

    def extra_repr(self):
        return (f"rows={self.num_embeddings}, width={self.embedding_dim}, "
                f"mode={self.mode}, format={self._plane.format}, rank={self.rank}")
