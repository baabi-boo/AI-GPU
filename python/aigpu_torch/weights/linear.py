# SPDX-License-Identifier: Apache-2.0
"""Stateful low-bit PyTorch projections with optional trainable residual adapters."""

from __future__ import annotations

from dataclasses import asdict, replace
import math
import threading

import torch
from torch import nn

from ..kernels.execution import check, integer, scalar
from ..kernels.operators import linear, pointwise
from ..nn.base import Bound, boolean, factory_options, input_width, optional, session_type
from .image import Format, Image, pack
from .projection import Projection


def _validate_image(session, image):
    check(type(image) is Image, "expected a packed Image")
    session._control(lambda ctx: image._verify(ctx))


def _check_layer(layer):
    check(type(layer) is nn.Linear, "expected an ordinary torch.nn.Linear")
    check(not any((layer._modules, layer._buffers, layer._forward_hooks, layer._forward_pre_hooks,
                   layer._backward_hooks, layer._backward_pre_hooks, layer._state_dict_hooks,
                   layer._state_dict_pre_hooks, layer._load_state_dict_pre_hooks,
                   layer._load_state_dict_post_hooks)), "cannot freeze a customized projection")
    check(layer._parameters.keys() == {"weight", "bias"} and
          tuple(layer.weight.shape) == (layer.out_features, layer.in_features),
          "unexpected projection parameter layout")
    check(layer.bias is None or (tuple(layer.bias.shape) == (layer.out_features,) and
          layer.bias.dtype == layer.weight.dtype and layer.bias.device == layer.weight.device),
          "incompatible source bias")
    return factory_options(layer.weight.device, layer.weight.dtype)


class Linear(Bound, nn.Module):
    """Lazily retain an immutable projection on each bound session.

    The dense base is never registered as a trainable parameter. Optional
    adapters start with a zero up matrix and use two B2 linear kernels.
    """

    def __init__(self, session, image, bias=True, *, rank=0, adapter_scale=None, train_bias=False,
                 projection=Projection(), device=None, dtype=None):
        super().__init__()
        self._bind(session)
        _validate_image(session, image)
        self.in_features = image.layout.cols
        self.out_features = image.layout.rows
        self._image = image
        self._leases = {}
        self._mutex = threading.RLock()
        self.rank = integer(rank, "adapter rank", 0)
        if adapter_scale is None:
            adapter_scale = 1. / rank if rank else 0.
        self.adapter_scale = scalar(adapter_scale, "adapter_scale")
        check(bool(rank) == bool(self.adapter_scale), "adapter scale must be nonzero exactly with rank")
        check(type(projection) is Projection, "expected a Projection")
        check(projection.partitions <= image.layout.groups, "too many projection partitions")
        self.projection = projection
        options = factory_options(device, dtype)
        optional(self, "bias", (self.out_features,), options, boolean(bias, "bias"))
        optional(self, "down", (rank, self.in_features), options, rank)
        optional(self, "up", (self.out_features, rank), options, rank)
        boolean(train_bias, "train_bias")
        if bias:
            nn.init.zeros_(self.bias)
            self.bias.requires_grad_(train_bias)
        if rank:
            nn.init.kaiming_uniform_(self.down, a=math.sqrt(5))
            nn.init.zeros_(self.up)

    @property
    def image(self):
        return self._image

    @property
    def resident(self):
        """Get a valid lease or upload on first use after release or rebind."""
        session = session_type(self.session)
        with self._mutex:
            resident = self._leases.get(session)
            if resident is None or resident.closed:
                self._leases = {k: v for k, v in self._leases.items() if not v.closed}
                resident = self.image.load(session)
                self._leases[session] = resident
            return resident

    def release(self):
        """Evict all retained copies. Finish pending backward calls first."""
        with self._mutex:
            for lease in self._leases.values():
                lease.close()
            self._leases.clear()

    def replace_image(self, image):
        """Install a verified snapshot of the same logical shape."""
        check(type(image) is Image and self.image.layout.shape == image.layout.shape,
              "incompatible projection shape")
        check(image.layout.groups >= self.projection.partitions, "incompatible partition count")
        _validate_image(self.session, image)
        with self._mutex:
            if self._image != image:
                self.release()
                self._image = image

    def forward(self, input, *, gate=None, residual=None, enabled=None):
        input_width(input, self.in_features)
        spec = self.projection
        if not self.rank:
            return spec(self.resident, input, self.bias, gate=gate, residual=residual, enabled=enabled)
        check(residual is not None or spec.beta is None, "beta requires a residual")
        handle = self.resident
        session = handle.session
        hidden = linear(session, input, self.down)
        update = linear(session, hidden, self.up)
        base = replace(spec, activation="identity", beta=self.adapter_scale)
        result = base(handle, input, self.bias, residual=update, enabled=enabled)
        if gate is not None or spec.activation != "identity":
            result = pointwise(session, result, spec.activation, gate=gate)
        if residual is not None:
            result = pointwise(session, result, "identity", residual=residual, beta=spec.beta)
        if enabled is not None:
            # The zero projection of a disabled token may acquire a
            # nonzero activation or residual after the adapter combine.
            result = torch.where(enabled.bool().unsqueeze(-1), result, 0.)
        return result

    @classmethod
    def from_linear(cls, session, layer, format=Format(), *, importance=None, order=None, **options):
        """Freeze a disjoint copy of an ordinary projection, including its bias."""
        _check_layer(layer)
        packed = pack(session, layer.weight, format, importance=importance, order=order)
        return cls.from_image(session, layer, packed.image, **options)

    @classmethod
    def from_image(cls, session, layer, image, **options):
        settings = _check_layer(layer)
        check(type(image) is Image and tuple(layer.weight.shape) == image.layout.shape,
              "image and layer shapes differ")
        result = cls(session, image, bias=layer.bias is not None, **settings, **options)
        if layer.bias is not None:
            with torch.no_grad():
                result.bias.copy_(layer.bias)
        return result.train(layer.training)

    @torch.no_grad()
    def dense_weight(self):
        """Export the adapted FP32 matrix on the host, including alpha."""
        check(self.projection.input_type == self.projection.weight_type == "fp32",
              "dense export would lose operand rounding")
        with torch.autocast(device_type="cpu", enabled=False):
            weight = self.image.unpack(self.session)
            weight.mul_(self.projection.alpha)
            if self.rank:
                down = self.down.detach().cpu().float()
                up = self.up.detach().cpu().float()
                weight.addmm_(up, down, alpha=self.adapter_scale)
            return weight

    @torch.no_grad()
    def export_linear(self):
        check(self.projection.activation == "identity" and self.projection.beta is None,
              "dense export requires an unfused projection")
        weight = self.dense_weight()
        result = nn.Linear(self.in_features, self.out_features, bias=self.bias is not None,
                           device="meta", dtype=torch.float32)
        result.weight = nn.Parameter(weight, requires_grad=False)
        if self.bias is not None:
            result.bias = nn.Parameter(self.bias.detach().cpu().float().clone(), requires_grad=False)
        return result.train(self.training)

    @torch.no_grad()
    def merge(self, format, *, importance=None, order=None):
        """Requantize the merged matrix and return an independent frozen module and fit error."""
        packed = pack(self.session, self.dense_weight(), format, importance=importance, order=order)
        value = self.bias if self.bias is not None else self.down
        factory = {} if value is None else dict(device=value.device, dtype=value.dtype)
        result = type(self)(self.session, packed.image, self.bias is not None,
                            projection=replace(self.projection, alpha=1.), **factory)
        if self.bias is not None:
            result.bias.copy_(self.bias)
        return result.train(self.training), packed.error

    def _config(self):
        return dict(version=1, projection=asdict(self.projection), rank=self.rank,
                    adapter_scale=self.adapter_scale, bias=self.bias is not None)

    def get_extra_state(self):
        return dict(config=self._config(), image=self.image.tensor())

    def _decode(self, state):
        check(type(state) is dict and state.keys() == {"config", "image"} and
              state["config"] == self._config(), "incompatible packed projection state")
        image = Image.read(self.session, state["image"])
        check(image.layout.shape == self.image.layout.shape and
              image.layout.groups >= self.projection.partitions, "incompatible packed projection image")
        return image

    def set_extra_state(self, state):
        self.replace_image(self._decode(state))

    def _load_from_state_dict(self, state_dict, prefix, *args, **kwargs):
        # A corrupt weight must not mutate the bias or the adapter
        # before failing in Module.set_extra_state.
        key = prefix + "_extra_state"
        if key in state_dict:
            self._decode(state_dict[key])
        super()._load_from_state_dict(state_dict, prefix, *args, **kwargs)

    def extra_repr(self):
        layout = self.image.layout
        return (f"in_features={self.in_features}, out_features={self.out_features}, "
                f"bias={self.bias is not None}, encoding={layout.encoding}, "
                f"bits={layout.bits}, group={layout.group}, rank={self.rank}, "
                f"activation={self.projection.activation}")


def release(model):
    """Evict all packed descendants, preserving the model's portable weights."""
    check(isinstance(model, nn.Module), "expected a PyTorch module")
    for layer in model.modules():
        if isinstance(layer, Linear):
            layer.release()
