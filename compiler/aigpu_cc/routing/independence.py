# SPDX-License-Identifier: Apache-2.0
"""Conservative proof that leading rows of a routed graph can be scheduled independently."""

from __future__ import annotations

from dataclasses import dataclass

from ..ir import InvalidIR
from ..ir.infer import ELEMENTWISE
from ..ir.shape import REDUCTIONS
from ..ir.types import check_name
from .plan import Plan


def _require(node, condition, reason):
    if not condition:
        raise InvalidIR(f"{node.name} ({node.kind}): {reason}")


def _broadcast(node, source, varying, rank):
    if varying:
        _require(node, source.rank == rank, "broadcast would move the batch dimension")
    else:
        _require(node, source.rank < rank or source.shape[0] == 1,
                 "shared operand indexes a fixed physical batch position")


def _product(node, inputs, varying):
    x, w = inputs[:2]
    _require(node, varying[0] and not varying[1], "projection needs batched data and shared weights")
    if node.kind == "conv2d":
        _require(node, not any(varying[2:]), "convolution bias must be shared")
        return
    _require(node, x.rank == node.type.rank, "matrix broadcast changes the batch prefix")
    _require(node, x.rank > 2 or not node.options["transpose_a"],
             "matrix contraction consumes independent rows")
    if w.rank > 2:
        _broadcast(node, w, False, x.rank)
    if len(inputs) == 3:
        _broadcast(node, inputs[2], varying[2], x.rank)


def _attention(node, inputs, varying):
    _require(node, all(varying[:3]), "queries, keys and values must share the batch")
    if len(inputs) == 4:
        _broadcast(node, inputs[3], varying[3], 4)


def _reindex(node, varying):
    kind = node.kind
    attrs = node.options
    if kind == "transpose":
        _require(node, attrs["axes"][0] == 0, "transpose moves the batch axis")
    elif kind in ("reverse", "squeeze"):
        _require(node, 0 not in attrs["axes"], "reorders or removes the batch axis")
    elif kind in ("unsqueeze", "repeat"):
        _require(node, attrs["axis"] != 0, "inserts or replicates batches")
    elif kind in ("concat", "stack"):
        _require(node, all(varying) and attrs["axis"] != 0, "joining independent batches is unsafe")
    elif kind == "slice":
        _require(node, attrs["starts"][0] == 0 and attrs["steps"][0] == 1, "slices batch rows")
    elif kind == "pad":
        _require(node, attrs["before"][0] == attrs["after"][0] == 0, "pads batch rows")
    elif kind == "gather":
        if attrs["axis"] == 0:
            _require(node, varying == (False, True), "cannot gather across batch rows")
        else:
            _require(node, varying == (True, False), "gather indices must be shared on inner axes")
    elif kind in ("take_along_axis", "scatter_add"):
        _require(node, all(varying) and attrs["axis"] != 0, "indirect access can mix batches")
    elif kind not in ("reshape", "relayout", "copy"):
        raise InvalidIR(f"{node.name}: cannot prove independent batches for {kind}")


def _prove(node, types, batched, routed, capacity):
    varying = tuple(k in batched for k in node.inputs)
    if not any(varying) and node.name not in routed:
        return False
    _require(node, node.type.shape[:1] == (capacity,), "output loses the leading batch dimension")
    inputs = tuple(types[k] for k in node.inputs)
    kind = node.kind
    attrs = node.options
    if kind in ELEMENTWISE or kind in ("broadcast", "geglu", "swiglu", "quantize", "dequantize"):
        for source, flag in zip(inputs, varying, strict=True):
            _broadcast(node, source, flag, node.type.rank)
    elif kind in ("matmul", "conv2d"):
        _product(node, inputs, varying)
    elif kind in REDUCTIONS:
        axes = attrs["axes"] if "axes" in attrs else (attrs["axis"],)
        _require(node, 0 not in axes, "a reduction spans independent examples")
        if kind == "segmented_sum":
            _require(node, varying[0], "scan data must carry the leading batch dimension")
            _broadcast(node, inputs[1], varying[1], node.type.rank)
            if len(inputs) == 3:
                _broadcast(node, inputs[2], varying[2], node.type.rank-1)
    elif kind in ("softmax", "log_softmax", "layer_norm", "rms_norm"):
        _require(node, attrs["axis"] > 0 and varying[0] and not any(varying[1:]),
                 "normalization must act within examples with shared parameters")
    elif kind == "attention":
        _attention(node, inputs, varying)
    elif kind == "rope":
        _require(node, varying[0], "rotary input must carry independent rows")
        for spec, flag in zip(inputs[1:], varying[1:], strict=True):
            _broadcast(node, spec, flag, node.type.rank)
    elif kind in ("avg_pool2d", "max_pool2d", "requantize"):
        _require(node, varying == (True,), "expected a batched unary operator")
    else:
        _reindex(node, varying)
    return True


@dataclass(frozen=True, slots=True)
class Independence:
    capacity: int
    batched: tuple[str, ...]
    shared: tuple[str, ...]
    varying: tuple[str, ...]
    routed: tuple[str, ...]

    def describe(self):
        return {name: getattr(self, name) for name in self.__slots__}


def prove(plan, *, shared=()):
    """Reject graphs with any unproved row dependence or position-dependent side input."""
    if type(plan) is not Plan or type(shared) not in (tuple, list):
        raise InvalidIR("expected routing plan and names of shared arguments")
    names = {check_name(k, "shared argument") for k in shared}
    arguments = plan.arguments
    if len(names) != len(shared) or not names <= arguments.keys():
        raise InvalidIR("shared argument is repeated or absent from the source")
    batched = tuple(key for key in arguments if key not in names)
    if not batched or not arguments[batched[0]].shape:
        raise InvalidIR("need at least one tensor with a leading batch dimension")
    capacity = arguments[batched[0]].shape[0]
    if any(arguments[key].shape[:1] != (capacity,) for key in batched):
        raise InvalidIR("source arguments have inconsistent leading extents")
    if any(c.type.shape[:1] != (capacity,) for c in plan.controls):
        raise InvalidIR("controls must address each example separately")
    graph = plan.original
    live = graph.reachable()
    varying = set(batched)
    routed = plan.site_control
    for node in graph.nodes:
        if node.name in live and _prove(node, graph.types, varying, routed, capacity):
            varying.add(node.name)
    if not set(graph.outputs) <= varying:
        raise InvalidIR("each public output must carry independent examples")
    return Independence(capacity, batched, tuple(sorted(names)),
                        tuple(k for k in graph.values if k in varying), tuple(routed))
