# SPDX-License-Identifier: Apache-2.0
"""Trainable master parameters and compact frozen weights for B2 projections."""

from __future__ import annotations

from dataclasses import asdict
import math

import torch
from torch import nn

from ..kernels.execution import check, integer, scalar
from ..kernels.operators import Operator
from ..nn.base import Bound, boolean, factory_options, input_width, optional, session_type
from ..nn.linear import Linear as Dense
from ..precision import Plane, Recipe, ScaleBank, encode
from ..precision.recipe import exact
from .operands import names
from .projection import linear


def fp8(*, history=16, interval=1, margin=0, power_of_two=False):
    """A hybrid E4M3FN forward and E5M2 pullback with independent histories."""
    options = dict(history=history, interval=interval, margin=margin, power_of_two=power_of_two)
    return {"input": Recipe("e4m3fn", **options), "weight": Recipe("e4m3fn", **options),
            "upstream": Recipe("e5m2", **options)}


def _channels(session, recipes, columns, phase, allowed):
    check(type(recipes) is dict and recipes.keys() <= allowed, "inapplicable packed layer recipe")
    selected = names(columns, "column-major")
    check(selected <= recipes.keys(), "column storage requires a recipe")
    bank = ScaleBank(session, recipes, phase=phase) if recipes else None
    check(bank is not None or phase == "train", "an empty precision policy has no phases")
    return bank, tuple(sorted(selected))


def _configuration(layer):
    return dict(version=1, columns=layer.columns, activation=asdict(layer.activation),
                arithmetic=layer.arithmetic, adapter_scale=layer.adapter_scale)


def _verify_configuration(layer, state):
    expected = _configuration(layer)
    exact(state, expected, "projection state")
    integer(state["version"], "projection state version", 1, 1)
    check(state == expected, "projection configuration differs from checkpoint")


class Linear(Dense):
    """Train a B2 projection through packed operands with FP32 derivatives.

    The full-precision model parameters remain ordinary PyTorch parameters.
    An omitted policy selects hybrid FP8. An empty dictionary requests an
    unquantized matrix operation over the same native interface.
    """

    def __init__(self, session, in_features, out_features, bias=True, *,
                 recipes=None, columns=(), phase="train", **options):
        super().__init__(session, in_features, out_features, bias, **options)
        self._configure(recipes, columns, phase)

    def _configure(self, recipes, columns, phase):
        allowed = {"input", "weight", "upstream"}
        if self.rank:
            allowed.update(("down", "up"))
        self.bank, self.columns = _channels(self.session, fp8() if recipes is None else recipes,
                                            columns, phase, allowed)

    def forward(self, input, *, residual=None, gate=None, gain=None,
                row_gain=None, row_bias=None, peers=None):
        input_width(input, self.in_features)
        return linear(self.session, input, self.weight, self.bias, bank=self.bank,
                      columns=self.columns, down=self.down, up=self.up, adapter=self.adapter_scale,
                      activation=self.activation, arithmetic=self.arithmetic, residual=residual,
                      gate=gate, gain=gain, row_gain=row_gain, row_bias=row_bias, peers=peers)

    @classmethod
    def wrap(cls, session, layer, *, recipes=None, columns=(), phase="train"):
        """Reuse the actual parameters without allocating or initializing replacements."""
        session_type(session)
        check(type(layer) in (Dense, nn.Linear), "expected an ordinary or B2 dense Linear")
        check(not any((layer._forward_hooks, layer._forward_pre_hooks, layer._backward_hooks,
                       layer._backward_pre_hooks, layer._load_state_dict_pre_hooks,
                       layer._load_state_dict_post_hooks, layer._state_dict_hooks,
                       layer._state_dict_pre_hooks, layer._modules, layer._buffers)),
              "cannot convert a layer with module hooks, children or buffers")
        known = {"weight", "bias", "down", "up"} if isinstance(layer, Dense) else {"weight", "bias"}
        check(layer._parameters.keys() == known, "unsupported projection parameters")
        factory_options(layer.weight.device, layer.weight.dtype)
        result = cls.__new__(cls)
        nn.Module.__init__(result)
        result._bind(session)
        result.in_features = layer.in_features
        result.out_features = layer.out_features
        native = isinstance(layer, Dense)
        result.rank = layer.rank if native else 0
        result.adapter_scale = layer.adapter_scale if native else 0.
        spec = Operator("linear", activation=layer.activation if native else "identity",
                        arithmetic=layer.arithmetic if native else "fma")
        result.activation = spec.activation
        result.arithmetic = spec.arithmetic
        for key in ("weight", "bias", "down", "up"):
            result.register_parameter(key, layer._parameters.get(key))
        result._configure(recipes, columns, phase)
        return result.train(layer.training)

    def get_extra_state(self):
        return _configuration(self)

    def set_extra_state(self, state):
        _verify_configuration(self, state)


def convert(module, session, *, recipes=None, columns=(), phase="train"):
    """Replace supported dense children in place while preserving parameter ties.

    Always use the return value. If the root itself is a projection the
    function returns its replacement. Convert before recording graphs.
    """
    check(isinstance(module, nn.Module), "expected an nn.Module")
    session_type(session)
    layers = (Dense, nn.Linear)
    targets = [child for child in module.modules() if type(child) in layers]
    replacements = {layer: Linear.wrap(session, layer, recipes=recipes, columns=columns, phase=phase)
                    for layer in targets}
    if type(module) in layers:
        return replacements[module]
    updates = []
    for parent in module.modules():
        for name, child in parent._modules.items():
            if type(child) in layers:
                updates.append((parent, name, replacements[child]))
    for parent, name, replacement in updates:
        parent._modules[name] = replacement
    return module


class FrozenLinear(Bound, nn.Module):
    """A compact immutable base with optional trainable bias and low-rank factors.

    The byte plane lives on CPU and is checkpointed separately from
    parameters. Moving the layer changes only its floating parameters.
    """

    def __init__(self, session, weight, bias=None, *, train_bias=False, rank=0, adapter_scale=None,
                 activation="identity", arithmetic="fma", recipes=None, columns=(),
                 phase="train", device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(isinstance(weight, Plane) and len(weight.shape) == 2, "expected a packed weight matrix")
        self._weight = Plane.from_record(weight.as_record())
        self.out_features, self.in_features = weight.shape
        self.rank = integer(rank, "rank", 0)
        if adapter_scale is None:
            adapter_scale = 1 / self.rank if self.rank else 0.
        self.adapter_scale = scalar(adapter_scale, "adapter scale")
        check(bool(self.adapter_scale) == bool(self.rank), "rank and adapter scale must agree")
        spec = Operator("linear", activation=activation, arithmetic=arithmetic, adapter=self.adapter_scale)
        self.activation = spec.activation
        self.arithmetic = spec.arithmetic
        boolean(train_bias, "train_bias")
        if bias is not None:
            check(type(bias) in (nn.Parameter, torch.Tensor) and bias.layout == torch.strided
                  and bias.shape == (self.out_features,), "invalid packed projection bias")
            device = device if device is not None else bias.device
            dtype = dtype if dtype is not None else bias.dtype
        options = factory_options(device, dtype)
        if bias is not None:
            value = bias.detach().to(**options, copy=True)
            check(bool(value.isfinite().all()), "nonfinite frozen projection bias")
            self.bias = nn.Parameter(value, requires_grad=train_bias)
        else:
            check(not train_bias, "train_bias requires bias data")
            self.register_parameter("bias", None)
        optional(self, "down", (rank, self.in_features), options, self.rank)
        optional(self, "up", (self.out_features, rank), options, self.rank)
        if self.rank:
            self.reset_adapter()
        allowed = {"input", "upstream"}
        if self.rank:
            allowed.update(("down", "up"))
        self.bank, self.columns = _channels(session, {} if recipes is None else recipes,
                                            columns, phase, allowed)

    def reset_adapter(self):
        if self.rank:
            nn.init.kaiming_uniform_(self.down, a=math.sqrt(5))
            nn.init.zeros_(self.up)

    @property
    def packed_bytes(self):
        return self._weight.nbytes

    def weight_plane(self):
        return Plane.from_record(self._weight.as_record())

    def forward(self, input, *, residual=None, gate=None, gain=None,
                row_gain=None, row_bias=None, peers=None):
        input_width(input, self.in_features)
        return linear(self.session, input, self._weight, self.bias, bank=self.bank, peers=peers,
                      columns=self.columns, down=self.down, up=self.up, adapter=self.adapter_scale,
                      activation=self.activation, arithmetic=self.arithmetic, gate=gate,
                      residual=residual, gain=gain, row_gain=row_gain, row_bias=row_bias)

    def get_extra_state(self):
        return {"op": _configuration(self), "weight": self._weight.as_record()}

    def set_extra_state(self, state):
        exact(state, ("op", "weight"), "packed weight state")
        _verify_configuration(self, state["op"])
        candidate = Plane.from_record(state["weight"])
        check(candidate.shape == self._weight.shape and candidate.format == self._weight.format
              and candidate.column_major == self._weight.column_major, "packed weight contract changed")
        self._weight = candidate

    @classmethod
    @torch.no_grad()
    def from_linear(cls, session, layer, recipe, *, column_major=False, **options):
        """Materialize an effective base, folding an existing dense adapter if present."""
        boolean(column_major, "column_major")
        check(type(layer) in (Dense, Linear, nn.Linear), "expected a dense projection")
        native = isinstance(layer, Dense)
        matrix = layer.effective_weight() if native else layer.weight
        encoded = encode(session, matrix, recipe, columns=column_major, restore=False)
        weight = encoded.columns if column_major else encoded.rows
        output = cls(session, weight, layer.bias, device=layer.weight.device, dtype=layer.weight.dtype,
                     activation=layer.activation if native else "identity",
                     arithmetic=layer.arithmetic if native else "fma", **options)
        return output.train(layer.training)

    def extra_repr(self):
        return (f"in_features={self.in_features}, out_features={self.out_features}, "
                f"format={self._weight.format}, bytes={self.packed_bytes}, rank={self.rank}")
