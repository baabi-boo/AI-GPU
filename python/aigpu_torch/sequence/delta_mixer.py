# SPDX-License-Identifier: Apache-2.0
"""A stateful gated-delta mixer with Qwen3-Next projection interoperability."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict

import torch
from torch import nn

from ..kernels.execution import FLOATS, check
from ..kernels.operators import pointwise
from ..nn import Linear, Normalization
from ..nn.base import Bound, boolean, input_width
from .causal import Causal
from .delta import Delta
from .delta_layout import DeltaLayout
from .layers import Filter, controls
from .mixer import _convert
from .shared import time_shape
from .state import State, Step
from .stream import Stream


_PACKED = ("in_proj_qkvz.weight", "in_proj_ba.weight")
_SEPARATE = ("in_proj_qkv.weight", "in_proj_z.weight", "in_proj_b.weight", "in_proj_a.weight")
_COMMON = {
    "conv1d.weight": "filter.weight",
    "norm.weight": "norm.weight",
    "A_log": "log_a",
    "dt_bias": "dt_bias",
    "out_proj.weight": "out_proj.weight",
}


class DeltaMixer(Bound, nn.Module):
    """Depthwise causal QKV filter, delta memory and gated per-head readout."""

    def __init__(self, session, layout, *, stream=Stream(), checkpoint="auto", device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(type(layout) is DeltaLayout and type(stream) is Stream,
              "expected DeltaLayout and Stream")
        self.layout = layout
        self.stream = stream
        self.rule = Delta(normalize_q=True, normalize_k=True, sigmoid_beta=True, softplus=True,
                          epsilon=layout.qk_epsilon, checkpoint=checkpoint)
        options = dict(device=device, dtype=dtype, bias=False)
        self.in_proj_qkvz = Linear(session, layout.width, layout.projection, **options)
        self.in_proj_ba = Linear(session, layout.width, layout.heads * 2, **options)
        self.filter = Filter(session, layout.features, layout.kernel, stream=stream,
                             spec=Causal(groups=layout.features, activation="silu"), **options)
        self.norm = Normalization(session, layout.values, rms=True, epsilon=layout.epsilon, **options)
        self.out_proj = Linear(session, layout.value_width, layout.width, **options)
        # Retention parameters are independent FP32 vectors. Moving
        # the model to reduced storage later also converts parameters.
        self.log_a = nn.Parameter(torch.zeros(layout.heads, device=device, dtype=torch.float32))
        self.dt_bias = nn.Parameter(torch.ones(layout.heads, device=device, dtype=torch.float32))

    def get_extra_state(self):
        return dict(version=1, layout=asdict(self.layout))

    def set_extra_state(self, state):
        check(state == self.get_extra_state(), "delta mixer layout differs from checkpoint")

    def zero_state(self, batches, *, max_bytes=None):
        return self.layout.geometry.zeros(batches, device=self.log_a.device, max_bytes=max_bytes)

    def _prepare(self, tensors, prefix, separate):
        boolean(separate, "separate projections")
        check(isinstance(tensors, Mapping) and type(prefix) is str, "invalid projection checkpoint")
        values = {k[len(prefix):]: v for k, v in tensors.items() if type(k) is str and k.startswith(prefix)}
        names = _SEPARATE if separate else _PACKED
        check(values.keys() == set(_COMMON).union(names), "missing or unexpected delta checkpoint keys")
        if separate:
            merged = self.layout.pack_rows(*(values.pop(k) for k in names))
            values.update(zip(_PACKED, merged, strict=True))
        result = []
        for key, value in values.items():
            target = self.get_parameter(_COMMON.get(key, key))
            result.append((target, _convert(value, target, prefix + key)))
        return result

    @torch.no_grad()
    def import_weights(self, tensors, *, prefix="", separate=False):
        """Validate the full selected namespace before changing any parameter."""
        for target, value in self._prepare(tensors, prefix, separate):
            target.copy_(value)
        return self

    @torch.no_grad()
    def export_weights(self, *, prefix="", separate=False):
        boolean(separate, "separate projections")
        check(type(prefix) is str, "expected a text prefix")
        values = {key: self.get_parameter(key) for key in _PACKED}
        if separate:
            parts = self.layout.split_rows(*(values[key] for key in _PACKED))
            values = dict(zip(_SEPARATE, parts, strict=True))
        values.update({key: self.get_parameter(target) for key, target in _COMMON.items()})
        return {prefix + name: value.detach().to(device="cpu", memory_format=torch.contiguous_format, copy=True)
                for name, value in values.items()}

    def _validate(self, input, state, boundaries, residual):
        batches, tokens, _ = time_shape(input, "mixer input")
        layout = self.layout
        input_width(input, layout.width)
        if state is not None:
            layout.geometry.validate(state, batches, input.device)
        if residual is not None:
            check(time_shape(residual, "delta residual") == tuple(input.shape) and
                  residual.device == input.device and residual.dtype in FLOATS, "invalid residual")
        masks = controls(boundaries)
        if boundaries is not None:
            boundaries.validate((batches, tokens), input.device)
        return masks

    def forward(self, input, *, state=None, boundaries=None, final=False, residual=None):
        boolean(final, "return final state")
        layout = self.layout
        masks = self._validate(input, state, boundaries, residual)
        joined, gate, beta, decay = layout.unpack_projection(self.in_proj_qkvz(input), self.in_proj_ba(input))
        filtered = self.filter(joined, initial=state.history if state is not None else None,
                               boundaries=boundaries, final=final and layout.kernel > 1)
        q, k, v = layout.split_filter(filtered.output)
        memory = layout.memory(state) if state is not None else None
        result = self.stream(self.session, self.rule, q, k, v, beta=beta, decay=decay,
                             initial=memory, log_a=self.log_a, dt_bias=self.dt_bias, final=final, **masks)
        multiplier = pointwise(self.session, gate, "silu")
        scaled = self.norm(result.output, gate=multiplier)
        output = self.out_proj(scaled.flatten(2), residual=residual)
        if boundaries is not None:
            output = output.masked_fill(~boundaries.enabled.bool().unsqueeze(-1), 0.)
        carry = State(result.carry().flatten(1, 2), filtered.final) if final else None
        return Step(output, carry)
