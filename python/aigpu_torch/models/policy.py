# SPDX-License-Identifier: Apache-2.0
"""Choose standard PyTorch leaves for explicit native execution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

from torch import nn

from ..kernels.execution import check, select
from ..nn.base import Bound, boolean
from ..vision.layer import _DIRECT, _REVERSE
from ..vision.pool_layer import _ADAPTIVE_AVG, _ADAPTIVE_MAX, _AVG, _MAX


_CHANNELS = (
    nn.BatchNorm1d, nn.BatchNorm2d, nn.BatchNorm3d,
    nn.InstanceNorm1d, nn.InstanceNorm2d, nn.InstanceNorm3d, nn.GroupNorm,
)
_POINTWISE = (
    nn.ReLU, nn.LeakyReLU, nn.SiLU, nn.Sigmoid, nn.Tanh, nn.GELU,
    nn.ELU, nn.Mish, nn.Hardswish, nn.Hardtanh, nn.Softplus,
)
FAMILIES = {
    "convolution": (*_DIRECT, *_REVERSE),
    "pool": (*_MAX, *_AVG, *_ADAPTIVE_MAX, *_ADAPTIVE_AVG),
    "channel": _CHANNELS,
    "linear": (nn.Linear,),
    "layer_norm": (nn.LayerNorm, nn.RMSNorm),
    "pointwise": _POINTWISE,
    "softmax": (nn.Softmax, nn.LogSoftmax),
}
TYPES = {kind: name for name, kinds in FAMILIES.items() for kind in kinds}


def _paths(names):
    check(isinstance(names, (tuple, list)), "module paths must be a list or tuple")
    for name in names:
        check(type(name) is str and name and all(name.split(".")), "invalid module path")
    check(len(names) == len(set(names)), "duplicate module path")
    return tuple(names)


@dataclass(frozen=True, slots=True)
class Policy:
    """Select families and exact module subtrees to keep in PyTorch."""

    families: tuple[str, ...] = tuple(FAMILIES)
    exclude: tuple[str, ...] = ()
    convolution: str = "direct"
    indexed_pool: bool = False

    def __post_init__(self):
        check(isinstance(self.families, (tuple, list)), "expected an ordered list of families")
        for name in self.families:
            select(name, tuple(FAMILIES), "layer family")
        check(len(self.families) == len(set(self.families)), "duplicate layer family")
        object.__setattr__(self, "families", tuple(self.families))
        object.__setattr__(self, "exclude", _paths(self.exclude))
        select(self.convolution, ("direct", "indexed", "lowered"), "convolution algorithm")
        boolean(self.indexed_pool, "indexed_pool")

    def choose(self, path, module):
        if any(path == name or path.startswith(name + ".") for name in self.exclude):
            return None
        family = TYPES.get(type(module))
        return family if family in self.families else None


class Leaf(NamedTuple):
    """A distinct module and every path that refers to it."""

    paths: tuple[str, ...]
    kind: str
    family: str | None
    local_parameters: int
    local_buffers: int


class Plan(NamedTuple):
    leaves: tuple[Leaf, ...]
    parameters: int
    buffers: int

    @property
    def converted(self):
        return tuple(leaf for leaf in self.leaves if leaf.family is not None)

    @property
    def retained(self):
        return tuple(leaf for leaf in self.leaves if leaf.family is None)

    def as_record(self):
        return {"parameters": self.parameters, "buffers": self.buffers,
                "leaves": [dict(leaf._asdict()) for leaf in self.leaves]}


def _walk(root):
    pending = [("", root, frozenset())]
    while pending:
        path, node, parents = pending.pop()
        check(id(node) not in parents, f"cyclic module at {path}")
        check(not isinstance(node, Bound), "cannot convert an already bound tree")
        yield path, node
        for key, child in reversed(tuple(node._modules.items())):
            if child is not None:
                child_path = f"{path}.{key}" if path else key
                pending.append((child_path, child, parents | {id(node)}))


def _size(items):
    return sum(item.numel() for item in items)


def inventory(root, policy):
    check(isinstance(root, nn.Module), "expected a torch.nn.Module")
    check(type(policy) is Policy, "expected a Policy")
    remaining = set(policy.exclude)
    entries = {}
    for path, module in _walk(root):
        remaining.discard(path)
        if any(child is not None for child in module._modules.values()):
            check(policy.choose(path, module) is None, f"native leaf has unexpected children at {path}")
            continue
        if id(module) not in entries:
            entries[id(module)] = (module, [])
        entries[id(module)][1].append(path)
    check(not remaining, f"unknown exclusions {sorted(remaining)}")
    leaves = []
    for module, paths in entries.values():
        choices = {policy.choose(path, module) for path in paths}
        check(len(choices) == 1, f"conflicting selection for shared module {paths}")
        leaves.append(Leaf(tuple(paths), type(module).__qualname__, choices.pop(),
                           _size(module.parameters(recurse=False)), _size(module.buffers(recurse=False))))
    plan = Plan(tuple(leaves), _size(root.parameters()), _size(root.buffers()))
    return plan, tuple(module for module, _ in entries.values())


def inspect_model(root, policy=Policy()):
    """List candidate module replacements without opening a native session."""
    return inventory(root, policy)[0]
