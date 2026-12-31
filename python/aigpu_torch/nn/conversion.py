# SPDX-License-Identifier: Apache-2.0
"""Admission rules for modules whose projections become one fused native call."""

from __future__ import annotations

from torch import nn

from ..kernels.execution import check
from .base import factory_options


def projection_options(module, label, *, shared=False):
    """Reject source behavior or storage topology a parameter conversion cannot carry.

    shared means the exact Parameter is retained in the fused module.
    Even in that case module hooks cannot follow a bypassed child.
    """
    for child in module.modules():
        check(not getattr(child, "parametrizations", None), "parametrized weights cannot be converted")
        check(not any((child._forward_hooks, child._forward_pre_hooks, child._backward_hooks,
                       child._backward_pre_hooks)), "module hooks cannot follow a fused projection")
    parameters = list(module.named_parameters(remove_duplicate=False))
    check(bool(parameters), f"missing {label} parameters")
    first = parameters[0][1]
    factory = factory_options(first.device, first.dtype)
    storage = []
    for name, param in parameters:
        check(type(param) is nn.Parameter and param.numel() and not param.is_sparse,
              f"unsupported {label} parameter {name}")
        check(param.device == first.device and param.dtype == first.dtype,
              f"{label} parameters must share device and dtype")
        if not shared:
            check(not param._backward_hooks and not param._post_accumulate_grad_hooks,
                  f"cannot copy parameter hooks on {name}")
            # Different storage objects can still cover the same
            # memory, e.g. tensors created from overlapping arrays.
            data = param.untyped_storage()
            start = data.data_ptr()
            storage.append((start, start + data.nbytes(), name))
    storage.sort()
    for (_, stop, name), (start, _, other) in zip(storage, storage[1:]):
        check(start >= stop, f"cannot split tied {label} storage for {name} and {other}")
    return factory
