# SPDX-License-Identifier: Apache-2.0
"""Optimizer state dictionaries that preserve FP32 accumulators for half-precision models."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict

import torch

from ..kernels.execution import check, integer
from .parameters import check_state
from .policy import ALGORITHMS, Clipping, Rule, Scale


_FORMAT = 1


def metadata(optimizer):
    return {
        "version": _FORMAT,
        "clipping": asdict(optimizer.clipping),
        "scale": None if optimizer.scaling is None else optimizer.scaling.as_record(),
        "skip_nonfinite": optimizer.skip_nonfinite,
    }


def _options(raw):
    check(type(raw) is dict and raw.keys() == {"version", "clipping", "scale", "skip_nonfinite"},
          "malformed optimizer configuration")
    integer(raw["version"], "optimizer format", _FORMAT, _FORMAT)
    check(type(raw["clipping"]) is dict and raw["clipping"].keys() == asdict(Clipping()).keys(),
          "incomplete clipping configuration")
    clipping = Clipping(**raw["clipping"])
    scale = None if raw["scale"] is None else Scale.from_record(raw["scale"])
    skip = raw["skip_nonfinite"]
    check(type(skip) is bool and (scale is None or skip), "inconsistent nonfinite handling")
    return clipping, scale, skip


def _retained_rule(rule, state):
    if not rule.held or not state:
        return rule
    # A HOLD schedule can suspend a parameter with populated momentum.
    # Recreate the channel contract without reconstructing discarded
    # hyperparameters from the previous group.
    name = state.get("algorithm")
    check(name in ALGORITHMS[1:], "invalid suspended update rule")
    flags = (8 if name == "rmsprop" else 4) if "third" in state else 0
    first = .5 if "first" in state else 0.
    return Rule(name, flags, 0., first, 0., 0., 0., 0., 0.)


def _copy_entry(param, rule, state):
    check(type(state) is dict, "malformed accumulator record")
    expected = _retained_rule(rule, state)
    result = {}
    for name, value in state.items():
        if isinstance(value, torch.Tensor):
            check(type(value) is torch.Tensor and value.layout == torch.strided
                  and value.dtype == torch.float32 and value.shape == param.shape
                  and value.device.type in ("aigpu", "cpu") and not value.requires_grad,
                  f"incompatible optimizer tensor {name}")
            value = value.detach().to(device="cpu", copy=True, memory_format=torch.contiguous_format)
        result[name] = value
    check_state(param, expected, result, scan=True)
    if "master" in result:
        rounded = result["master"].to(dtype=param.dtype)
        check(bool(rounded.isfinite().all()) and torch.equal(rounded, param.detach().cpu()),
              "load the matching model parameters before the optimizer state")
    return result


def restore(optimizer, checkpoint):
    """Check the complete candidate before changing groups, scale or live state."""
    check(isinstance(checkpoint, dict), "expected an optimizer state dictionary")
    data = checkpoint.copy()
    for hook in optimizer._optimizer_load_state_dict_pre_hooks.values():
        replacement = hook(optimizer, data)
        if replacement is not None:
            data = replacement
    check(isinstance(data, dict) and {"param_groups", "state", "b2"} <= data.keys(),
          "expected a B2 optimizer checkpoint")
    clipping, scaling, skip = _options(data["b2"])
    incoming = data["param_groups"]
    states = data["state"]
    check(isinstance(incoming, list) and len(incoming) == len(optimizer.param_groups)
          and isinstance(states, dict), "wrong optimizer group or state structure")
    groups = []
    entries = defaultdict(dict)
    ids = set()
    for previous, raw in zip(optimizer.param_groups, incoming, strict=True):
        check(type(raw) is dict and "params" in raw and optimizer.defaults.keys() <= raw.keys(),
              "missing group fields")
        keys = raw["params"]
        actual = previous["params"]
        check(type(keys) is list and len(keys) == len(actual), "wrong parameter group length")
        rule = Rule.parse(raw)
        group = deepcopy({key: value for key, value in raw.items() if key != "params"})
        group["params"] = actual
        if "param_names" in group:
            names = group["param_names"]
            check(type(names) in (tuple, list) and len(names) == len(actual)
                  and all(isinstance(n, str) for n in names), "malformed parameter names")
            if "param_names" in previous:
                check(tuple(names) == tuple(previous["param_names"]), "parameter names or order differ")
        elif "param_names" in previous:
            group["param_names"] = previous["param_names"]
        for key, param in zip(keys, actual, strict=True):
            integer(key, "parameter identifier", 0)
            check(key not in ids, "repeated checkpoint parameter identifier")
            ids.add(key)
            if key in states:
                entries[param] = _copy_entry(param, rule, states[key])
        groups.append(group)
    check(all(type(key) is int and key in ids for key in states), "orphaned optimizer state")
    optimizer.__setstate__({"param_groups": groups, "state": entries})
    optimizer.clipping = clipping
    optimizer._scaling = scaling
    optimizer.skip_nonfinite = skip
    optimizer._last_report = None
    for hook in optimizer._optimizer_load_state_dict_post_hooks.values():
        hook(optimizer)
