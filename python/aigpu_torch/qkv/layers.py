# SPDX-License-Identifier: Apache-2.0
"""PyTorch modules for fused QKV activation preparation and projection."""

from __future__ import annotations

from dataclasses import asdict, replace

import torch
from torch import nn

from ..kernels.execution import FLOATS, check, dims, integer
from ..nn.base import Bound, boolean, factory_options, optional
from ..nn.linear import Linear
from .layout import Layout, Streams
from .native import Transform
from .rotary import PositionMap


def _validate_record(record, reference):
    check(type(record) is type(reference), "unsupported head metadata")
    if type(reference) is dict:
        check(record.keys() == reference.keys(), "missing or extra head metadata")
        for key in reference:
            _validate_record(record[key], reference[key])
    else:
        check(reference == record, "incompatible head configuration")


class HeadTransform(Bound, nn.Module):
    """Transform an already projected tensor into three attention operands."""

    def __init__(self, session, spec, *, gain=None, shift=None, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(isinstance(spec, Transform), "expected a QKV Transform")
        self.spec = spec
        if gain is None:
            gain = spec.normalization != "linear"
        if shift is None:
            shift = spec.normalization == "layer"
        self.gain = boolean(gain, "gain")
        self.shift = boolean(shift, "shift")
        check(gain or not spec.unit_offset, "unit offset needs a gain")
        check(gain or shift or not spec.per_head, "per-head mode requires affine parameters")
        options = factory_options(device, dtype)
        for name, shape in spec.parameter_shapes().items():
            optional(self, name, shape, options, gain if name.endswith("gain") else shift)
        self.reset_parameters()

    @property
    def layout(self):
        return self.spec.layout

    def reset_parameters(self):
        if self.gain:
            initial = 0. if self.spec.unit_offset else 1.
            nn.init.constant_(self.q_gain, initial)
            nn.init.constant_(self.k_gain, initial)
        if self.shift:
            nn.init.zeros_(self.q_bias)
            nn.init.zeros_(self.k_bias)

    def _operands(self, positions, controls):
        if positions is not None:
            check(isinstance(positions, PositionMap), "expected a compact position map")
            check(self.spec.rotation == positions.rotation, "position map and projection rotation differ")
            check("rotary" not in controls and "position_ids" not in controls,
                  "compact positions already include a table")
            controls.update(positions.arguments())
        for name in self.spec.parameter_shapes():
            check(name not in controls, "head parameters belong to the layer")
            controls[name] = getattr(self, name)
        return controls

    def forward(self, input, *, positions=None, **controls):
        return self.spec(self.session, input, **self._operands(positions, controls))

    def estimate(self, input, *, positions=None, **controls):
        return self.spec.estimate(self.session, input, **self._operands(positions, controls))

    def get_extra_state(self):
        return dict(version=1, spec=asdict(self.spec), gain=self.gain, shift=self.shift)

    def set_extra_state(self, data):
        _validate_record(data, self.get_extra_state())

    def extra_repr(self):
        cfg = self.spec
        g = cfg.layout
        return (f"heads={g.heads}, kv_heads={g.kv_heads}, head_dim={g.width}, "
                f"value_dim={g.values}, order={cfg.order}, normalization={cfg.normalization}")


def _copyable(source, target, label):
    check(dims(source, label) == tuple(target.shape) and source.dtype in FLOATS
          and source.device.type in ("cpu", "aigpu"), f"incompatible {label} tensor")
    candidate = source.detach().to(device=target.device, dtype=target.dtype, copy=True)
    if not bool(candidate.isfinite().all()):
        raise FloatingPointError(f"nonfinite or unrepresentable {label}")
    return candidate


def _tensors(pieces, label):
    check(isinstance(pieces, (list, tuple)) and len(pieces) == 3,
          f"supply three separate {label} tensors")
    return Streams(*pieces)


class Projection(Bound, nn.Module):
    """One B2 matrix product followed by a B2 head transform.

    The projection bias belongs to the transform. Its accumulation
    follows an optional scaled residual and precedes head normalization.
    The matrix itself can train with a low-rank adapter.
    """

    def __init__(self, session, in_features, spec, *, bias=False, gain=None, shift=None, rank=0,
                 adapter_scale=None, freeze_base=False, arithmetic="fma", device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.in_features = integer(in_features, "projection input width")
        options = factory_options(device, dtype)
        self.transform = HeadTransform(session, spec, gain=gain, shift=shift, **options)
        self.matrix = Linear(session, in_features, self.layout.channels, bias=False, rank=rank,
                             adapter_scale=adapter_scale, freeze_base=freeze_base,
                             arithmetic=arithmetic, **options)
        optional(self, "bias", (self.layout.channels,), options, boolean(bias, "bias"))
        if self.bias is not None:
            nn.init.zeros_(self.bias)
            self.bias.requires_grad_(not freeze_base)

    @property
    def layout(self):
        return self.transform.layout

    @property
    def spec(self):
        return self.transform.spec

    def forward(self, input, *, residual=None, beta=None, **controls):
        dims(input, "projection input", minimum=3, maximum=3)
        projected = self.matrix(input)
        return self.transform(projected, bias=self.bias, residual=residual, beta=beta, **controls)

    @torch.no_grad()
    def import_packed_(self, weight, bias=None, *, grouped=None):
        """Replace the base, leaving trainability and adapter factors unchanged."""
        check(isinstance(self.matrix, Linear), "packed import requires a dense master projection")
        check((self.bias is None) == (bias is None), "packed bias presence differs from the layer")
        prepared = _copyable(weight, self.matrix.weight, "projection weight")
        offset = None if bias is None else _copyable(bias, self.bias, "projection bias")
        if grouped is not None and boolean(grouped, "grouped") != self.layout.grouped:
            layout = self.layout
            source = Layout(layout.heads, layout.kv_heads, layout.width, layout.values, grouped)
            prepared = source.reorder(prepared, grouped=layout.grouped, axis=0)
            if offset is not None:
                offset = source.reorder(offset, grouped=layout.grouped)
        self.matrix.weight.copy_(prepared)
        if offset is not None:
            self.bias.copy_(offset)
        return self

    @torch.no_grad()
    def import_separate_(self, weights, biases=None):
        """Load three [out,in] tensors and, if configured, three flat biases."""
        weight = self.layout.pack(*_tensors(weights, "weight"), axis=0)
        bias = None if biases is None else self.layout.pack(*_tensors(biases, "bias"))
        return self.import_packed_(weight, bias)

    @torch.no_grad()
    def export_packed(self, *, grouped=None):
        """Fold the adapter into a detached copy of the projection matrix."""
        weight = self.matrix.effective_weight().detach()
        bias = None if self.bias is None else self.bias.detach()
        if grouped is None or boolean(grouped, "grouped") == self.layout.grouped:
            return weight.clone(), None if bias is None else bias.clone()
        weight = self.layout.reorder(weight, grouped=grouped, axis=0)
        if bias is not None:
            bias = self.layout.reorder(bias, grouped=grouped)
        return weight, bias

    def export_separate(self):
        weight, bias = self.export_packed()
        return (self.layout.unpack(weight, axis=0),
                None if bias is None else self.layout.unpack(bias))

    def head_shard(self, rank, world_size, *, grouped=None):
        """Export one detached head slice, including the applied adapter.

        The local projection has its own trainable base. Keep replicated
        parameters synchronized when training independent rank copies.
        """
        shard = self.layout.shard(rank, world_size, grouped=grouped)
        spec = replace(self.spec, layout=shard.local)
        weight, bias = self.export_packed()
        result = Projection(self.session, self.in_features, spec, bias=bias is not None,
                            gain=self.transform.gain, shift=self.transform.shift,
                            arithmetic=self.matrix.arithmetic, device=weight.device, dtype=weight.dtype)
        result.import_packed_(shard.split(weight, axis=0), None if bias is None else shard.split(bias))
        with torch.no_grad():
            for name, param in self.transform.named_parameters():
                value = param
                if spec.per_head:
                    value = shard.head_parameter(param, query=name.startswith("q_"))
                getattr(result.transform, name).copy_(value)
        return result.train(self.training)
