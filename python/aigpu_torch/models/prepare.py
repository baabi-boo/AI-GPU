# SPDX-License-Identifier: Apache-2.0
"""Adapt standard networks without mutating their module trees or training modes."""

from __future__ import annotations

from copy import deepcopy
from typing import NamedTuple

import torch
from torch import nn

from .. import nn as native
from ..channel import ChannelNormNd
from ..kernels import Activation
from ..kernels.execution import check
from ..nn.base import boolean, session_type
from ..vision import ConvNd, PoolNd
from ..vision.layer import _plain
from ..vision.pool_layer import _ADAPTIVE_AVG, _ADAPTIVE_MAX
from .policy import Plan, Policy, _walk, inventory


class PreparedModel(NamedTuple):
    model: nn.Module
    plan: Plan
    shared: bool


_SIMPLE = {
    nn.ReLU: "relu", nn.SiLU: "silu", nn.Mish: "mish",
    nn.Sigmoid: "sigmoid", nn.Tanh: "tanh", nn.Hardswish: "hard_swish",
}


def _activation(layer):
    check(not getattr(layer, "inplace", False), "in-place activations cannot be replaced")
    kind = type(layer)
    if kind in _SIMPLE:
        return Activation(_SIMPLE[kind])
    if kind is nn.Hardtanh:
        return Activation.clamp(layer.min_val, layer.max_val)
    if kind is nn.LeakyReLU:
        return Activation.leaky_relu(layer.negative_slope)
    if kind is nn.ELU:
        return Activation.elu(layer.alpha)
    if kind is nn.Softplus:
        check(layer.beta == 1 and layer.threshold == 20, "only default Softplus is supported")
        return Activation("softplus")
    if kind is nn.GELU:
        check(layer.approximate in ("none", "tanh"), "unrecognized GELU approximation")
        return Activation("gelu_tanh" if layer.approximate == "tanh" else "gelu")
    raise ValueError("unknown activation")


class _RMS(native.Normalization):
    # PyTorch spells the single RMSNorm argument "x" in its public API.
    def forward(self, x):
        return super().forward(x)


def _normalization(session, layer):
    check(len(layer.normalized_shape) == 1, "native layer normalization needs a single final axis")
    check(layer.eps is not None, "specify a fixed epsilon explicitly")
    width = layer.normalized_shape[0]
    rms = type(layer) is nn.RMSNorm
    if layer.weight is not None:
        check(layer.weight.shape == (width,) and layer.weight.dtype in
              (torch.float32, torch.float16, torch.bfloat16), "invalid normalization scale")
    if getattr(layer, "bias", None) is not None:
        check(layer.weight is not None and layer.bias.shape == layer.weight.shape
              and layer.bias.dtype == layer.weight.dtype and layer.bias.device == layer.weight.device,
              "invalid normalization bias")
    projection = _RMS if rms else native.Normalization
    return projection(session, width, rms=rms, epsilon=layer.eps, affine=False, dtype=torch.float32)


def _validate_leaf(module):
    _plain(module)
    check(not module._state_dict_hooks and not module._state_dict_pre_hooks
          and not module._load_state_dict_pre_hooks and not module._load_state_dict_post_hooks,
          "selected leaf has state dictionary hooks")
    check(not module._non_persistent_buffers_set, "selected leaf has nonpersistent buffers")


def _adapt(session, policy, module, family):
    _validate_leaf(module)
    if family == "convolution":
        return ConvNd.from_module(session, module, share=True, algorithm=policy.convolution)
    if family == "channel":
        return ChannelNormNd.from_module(session, module, share=True)
    if family == "pool":
        adaptive = type(module) in (*_ADAPTIVE_AVG, *_ADAPTIVE_MAX)
        return PoolNd.from_module(session, module, indexed=policy.indexed_pool and not adaptive)
    if family == "linear":
        return native.Linear.from_linear(session, module, share=True)
    if family == "pointwise":
        return native.Pointwise(session, _activation(module))
    if family == "layer_norm":
        return _normalization(session, module)
    if family == "softmax":
        check(module.dim == -1, "Softmax requires an explicit final dimension")
        return native.Softmax(session, log=type(module) is nn.LogSoftmax)
    raise ValueError(f"unexpected native family {family}")


def _memoize_state(source, share, device):
    """Keep parameter ties, including ties across retained and native modules."""
    memo = {}
    storage = set()
    for tensors in (source.parameters(), source.buffers()):
        for tensor in tensors:
            if id(tensor) in memo:
                continue
            if share:
                memo[id(tensor)] = tensor
                continue
            check(type(tensor) in (nn.Parameter, torch.Tensor) and tensor.layout == torch.strided
                  and tensor.is_leaf and tensor.device.type in ("cpu", "aigpu"),
                  "copy requires ordinary leaf state on CPU or aigpu")
            check(not tensor._backward_hooks and not tensor._post_accumulate_grad_hooks,
                  "copy would discard a registered gradient hook")
            # Separate Parameter objects can alias one storage through
            # views. Independent clones would silently break that relation.
            if tensor.numel():
                key = tensor.device, tensor.untyped_storage().data_ptr()
                check(key not in storage, "distinct state views alias storage, use shared state")
                storage.add(key)
            value = tensor.detach().to(device=device or tensor.device, copy=True)
            if type(tensor) is nn.Parameter:
                value = nn.Parameter(value, requires_grad=tensor.requires_grad)
            else:
                value.requires_grad_(tensor.requires_grad)
            memo[id(tensor)] = value
    return memo


def _install_state(source, destination, memo):
    # The normalization adapter defers allocation of standard affine
    # parameters. Other empty slots can enable a native-only feature
    # which the ordinary PyTorch forward would ignore.
    deferred = {nn.LayerNorm: ("weight", "bias"), nn.RMSNorm: ("weight",)}.get(type(source), ())
    for originals, replacements in ((source._parameters, destination._parameters),
                                    (source._buffers, destination._buffers)):
        for name, tensor in originals.items():
            check(name in replacements, f"unexpected registered state {name}")
            if tensor is None:
                check(replacements[name] is None, f"missing source state {name}")
            else:
                check(replacements[name] is not None or
                      (originals is source._parameters and name in deferred),
                      f"unexpected value for native-only slot {name}")
                setattr(destination, name, memo[id(tensor)])
        for name, tensor in replacements.items():
            check(name in originals or tensor is None, f"added native state {name}")
    destination.train(source.training)


def _verify_state(source, target, memo):
    for attr in ("named_parameters", "named_buffers"):
        before = dict(getattr(source, attr)(remove_duplicate=False))
        after = dict(getattr(target, attr)(remove_duplicate=False))
        check(before.keys() == after.keys(), "conversion changed the public state names")
        for key, tensor in before.items():
            check(after[key] is memo[id(tensor)], f"conversion changed tensor identity at {key}")


def prepare(session, source, *, policy=Policy(), share=False, device=None):
    """Return a fresh module tree with selected leaves bound to a native session.

    Use only trusted local models that implement normal deepcopy behavior.
    Shared state retains the original parameter and buffer objects for
    use with existing optimizers. Independent state starts without grads.
    Optionally place that state on a single target device while preserving
    ties across converted and retained layers.
    """
    session_type(session)
    boolean(share, "share")
    if device is not None:
        check(not share, "cannot change device with shared state")
        check(isinstance(device, (str, torch.device)), "expected a CPU or aigpu device")
        device = torch.device(device)
        check(device.type in ("cpu", "aigpu"), "unsupported target device")
    plan, modules = inventory(source, policy)
    memo = _memoize_state(source, share, device)
    for item, layer in zip(plan.leaves, modules, strict=True):
        if item.family is None:
            continue
        try:
            adapted = _adapt(session, policy, layer, item.family)
            _install_state(layer, adapted, memo)
        except (TypeError, ValueError) as exc:
            location = item.paths[0] or "<root>"
            raise ValueError(f"cannot adapt {location} ({item.kind}): {exc}") from exc
        memo[id(layer)] = adapted
    output = deepcopy(source, memo)
    check(output is not source, "source did not return an independent module tree")
    _verify_state(source, output, memo)
    for path, original in _walk(source):
        cloned = output.get_submodule(path)
        check(cloned is not original and cloned is memo.get(id(original)),
              f"conversion changed module identity at {path}")
        check(cloned.training == original.training, f"conversion changed training mode at {path}")
    return PreparedModel(output, plan, share)
