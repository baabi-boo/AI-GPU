# SPDX-License-Identifier: Apache-2.0
"""Bounded differentiation requests and activity analysis over a typed TensorIR graph."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, fields
from types import MappingProxyType
from typing import Mapping

from ..ir import DType, Graph, InvalidIR, Node
from ..ir.graph import MAX_USES, MAX_VALUES
from ..ir.types import check_name, integer


def names(items, role, *, empty=False):
    if type(items) is str:
        items = (items,)
    if type(items) not in (tuple, list) or len(items) > MAX_VALUES or not (empty or items):
        raise InvalidIR(f"expected a bounded sequence of {role} names")
    result = tuple(check_name(x, role) for x in items)
    if len(set(result)) != len(result):
        raise InvalidIR(f"duplicate {role}")
    return result


def _boolean(value, role):
    if type(value) is not bool:
        raise InvalidIR(f"expected boolean {role}")


def _object(cls, data):
    if type(data) is not dict or set(data) != {f.name for f in fields(cls)}:
        raise InvalidIR(f"expected all and only the fields of {cls.__name__}")
    return data


@dataclass(frozen=True, slots=True)
class Policy:
    """Control accumulator order, contraction precision and expansion work."""

    accumulation: str = "pairwise"
    low_precision_products: bool = False
    max_nodes: int = 32768
    max_uses: int = MAX_USES
    max_elements: int = 8388608
    max_work: int = 500000000
    max_scores: int = 4194304
    max_pool_taps: int = 256

    def __post_init__(self):
        if type(self.accumulation) is not str or self.accumulation not in ("pairwise", "linear"):
            raise InvalidIR("gradient accumulation requires pairwise or linear order")
        _boolean(self.low_precision_products, "low-precision product selection")
        integer(self.max_nodes, "generated node limit", 1, MAX_VALUES)
        integer(self.max_uses, "generated operand limit", 1, MAX_USES)
        integer(self.max_elements, "differentiation element limit", 1, (1 << 48)-1)
        integer(self.max_work, "differentiation work limit", 1, (1 << 63)-1)
        integer(self.max_scores, "expanded attention scores", 1, (1 << 48)-1)
        integer(self.max_pool_taps, "expanded pool taps", 1, 4096)

    @classmethod
    def parse(cls, record):
        return cls(**_object(cls, record))


@dataclass(frozen=True, slots=True)
class Request:
    """Variables and roots of one reverse pass, with explicit treatment of unused values."""

    wrt: tuple[str, ...]
    outputs: tuple[str, ...] = ()
    stop: tuple[str, ...] = ()
    seed: str = "inputs"
    retain: bool = True
    allow_unused: bool = False
    policy: Policy = Policy()

    def __post_init__(self):
        object.__setattr__(self, "wrt", names(self.wrt, "differentiation target"))
        object.__setattr__(self, "outputs", names(self.outputs, "cotangent root", empty=True))
        object.__setattr__(self, "stop", names(self.stop, "detached value", empty=True))
        if type(self.seed) is not str or self.seed not in ("inputs", "scalar", "ones"):
            raise InvalidIR("expected inputs, scalar or ones as seed policy")
        _boolean(self.retain, "forward output retention")
        _boolean(self.allow_unused, "unused-gradient selection")
        if type(self.policy) is not Policy:
            raise InvalidIR("expected an autodiff policy")

    @classmethod
    def parse(cls, record):
        values = _object(cls, record)
        return cls(**{**values, "policy": Policy.parse(values["policy"])})

    def describe(self):
        return asdict(self)

    def resolve(self, source: Graph):
        if type(source) is not Graph:
            raise InvalidIR("differentiation requires a checked TensorIR graph")
        outputs = self.outputs or source.outputs
        for key in (*self.wrt, *self.stop, *outputs):
            if key not in source.values:
                raise InvalidIR(f"unknown differentiation value {key!r}")
            if not source.types[key].dtype.floating:
                raise InvalidIR(f"{key}: derivatives require floating values")
            if source.types[key].numel > self.policy.max_elements:
                raise InvalidIR(f"{key}: requested derivative exceeds the element budget")
        if self.seed == "scalar" and (len(outputs) != 1 or source.types[outputs[0]].rank):
            raise InvalidIR("scalar seed requires one rank-zero root")
        return outputs


@dataclass(frozen=True, slots=True)
class Activity:
    roots: tuple[str, ...]
    targets: tuple[str, ...]
    nodes: tuple[str, ...]
    operands: Mapping[str, tuple[bool, ...]]
    uses: Mapping[str, int]
    disconnected: tuple[str, ...]
    stopped: tuple[str, ...]

    def describe(self):
        return {
            "roots": self.roots, "targets": self.targets, "active_nodes": self.nodes,
            "gradient_edges": sum(self.uses.values()),
            "peak_fan_in": max(self.uses.values(), default=0),
            "unconnected": self.disconnected, "stopped": self.stopped,
        }


def _differentiable(source: Graph, node: Node):
    """Only real-valued edges carry derivatives. Discrete selectors are fixed."""
    if not node.type.dtype.floating:
        return (False,)*len(node.inputs)
    return tuple(source.types[k].dtype.floating for k in node.inputs)


def analyze(source: Graph, request: Request):
    """Intersect forward dependence and backward liveness, including intermediate targets.

    A stop value can itself receive a gradient. Its defining operation
    cannot propagate it. Non-floating results, masks and indices always
    terminate activity, regardless of which earlier values they read.
    """
    if type(request) is not Request:
        raise InvalidIR("expected an autodiff request")
    roots = request.resolve(source)
    wanted = set(request.wrt)
    stop = set(request.stop)
    depends = set(wanted)
    paths = {}
    for op in source.nodes:
        if op.name in stop:
            continue
        edges = tuple(name in depends and real
                      for name, real in zip(op.inputs, _differentiable(source, op), strict=True))
        if any(edges):
            depends.add(op.name)
            paths[op.name] = edges

    needed = {name for name in roots if name in depends}
    incoming = Counter(needed)
    active = []
    for op in reversed(source.nodes):
        name = op.name
        if name not in needed or name not in paths:
            continue
        active.append(name)
        for parent, include in zip(op.inputs, paths[name], strict=True):
            if include:
                needed.add(parent)
                incoming[parent] += 1
    missing = tuple(k for k in request.wrt if k not in needed)
    if missing and not request.allow_unused:
        raise InvalidIR("no floating path to selected outputs from " + ", ".join(missing[:16]))
    live = tuple(reversed(active))
    return Activity(roots, request.wrt, live, MappingProxyType({name: paths[name] for name in live}),
                    MappingProxyType(dict(incoming)), missing,
                    tuple(s for s in request.stop if s in needed))


def gradient_type(spec):
    """Public adjoints retain the variable's logical shape and physical layout."""
    return spec.cast(DType.FP32)
