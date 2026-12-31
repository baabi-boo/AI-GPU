# SPDX-License-Identifier: Apache-2.0
"""Convert functional ATen GraphModules into typed, bounded TensorIR programs."""

from __future__ import annotations

from dataclasses import dataclass
import operator

import torch
from torch.utils import _pytree as tree

from aigpu_cc import Graph, fingerprint

from .builder import Call, Context
from .convolution import CONVOLUTIONS, convolution
from .elementwise import ELEMENTS, elementwise
from .movement import MOVEMENT, movement
from .neural import NEURAL, neural
from .objectives import OBJECTIVES, objective
from .pooling import POOLING, pooling
from .spatial_norm import NORMALIZATIONS, normalize
from .types import EmptyStats, Fixed, Port, Unsupported, Value, Uninitialized, need, static_shape, strides


@dataclass(frozen=True, slots=True)
class Limits:
    nodes: int = 4096
    inputs: int = 512
    outputs: int = 1024
    payload_bytes: int = 1 << 28
    temporary_bytes: int = 1 << 30

    def __post_init__(self):
        for name in self.__slots__:
            value = getattr(self, name)
            need(type(value) is int and 0 < value < 1 << 63, f"invalid {name} budget")


@dataclass(frozen=True, slots=True)
class Program:
    """A TensorIR body and the metadata needed for PyTorch call reconstruction."""

    phase: str
    ports: tuple[Port | Fixed | EmptyStats, ...]
    graph: Graph | None
    returned: tuple[Value | EmptyStats | int | float | bool | None, ...]
    structure: tree.TreeSpec
    layouts: tuple[tuple[str, tuple[int, ...]], ...]
    wide_outputs: frozenset[str]
    device: torch.device

    @property
    def digest(self):
        return fingerprint(self.graph) if self.graph is not None else None

    def arguments(self, args):
        need(len(self.ports) == len(args), "wrong PyTorch argument count")
        required = {arg.name for arg in self.graph.inputs} if self.graph else set()
        incoming = {}
        for value, port in zip(args, self.ports, strict=True):
            if port.name in required:
                incoming[port.name] = port.pack(value)
            else:
                port.check(value)
        return incoming

    def restore(self, args, results):
        from .types import unpack

        roots = {p.name: arg for p, arg in zip(self.ports, args, strict=True)}
        if self.graph is not None:
            need(set(results) == set(self.graph.outputs), "compiler result names differ from captured outputs")
            layouts = dict(self.layouts)
            for name, value in results.items():
                need(value.type == self.graph.types[name], f"compiler result type for {name} changed")
                logical = torch.long if name in self.wide_outputs else None
                roots[name] = unpack(value, self.device, layouts.get(name), logical)
        values = []
        views = {}
        for item in self.returned:
            if isinstance(item, Value):
                if item not in views:
                    value = roots[item.root]
                    for operation in item.views:
                        value = operation.apply(value)
                    item.check(value)
                    views[item] = value
                values.append(views[item])
            elif isinstance(item, EmptyStats):
                if item.name not in roots:
                    roots[item.name] = item.allocate()
                values.append(roots[item.name])
            else:
                values.append(item)
        return tree.tree_unflatten(values, self.structure)


def _record(ctx, result, meta):
    if isinstance(result, Value):
        if meta is not None:
            result.check(meta)
            need(meta.device == ctx.device, "operation crosses devices")
            if not result.views:
                ctx.layouts[result.name] = strides(meta)
    elif isinstance(result, EmptyStats):
        if meta is not None:
            result.check(meta)
    elif isinstance(result, Uninitialized):
        if meta is not None:
            need(result.spec.shape == static_shape(meta), "uninitialized allocation shape mismatch")
    elif isinstance(result, (tuple, list)):
        if meta is not None:
            need(isinstance(meta, (tuple, list)) and len(result) == len(meta), "different result arity")
            for item, expected in zip(result, meta, strict=True):
                _record(ctx, item, expected)
    else:
        need(result is None and meta is None, "unexpected result")


def _apply(ctx, target, args, kwargs):
    if target is operator.getitem:
        need(len(args) == 2 and not kwargs and type(args[1]) is int and
             isinstance(args[0], (tuple, list)), "getitem requires a static multi-result index")
        return args[0][args[1]]
    call = Call.bind(target, args, kwargs)
    if call.name != "native_batch_norm_backward":
        need(not any(isinstance(v, EmptyStats) for v in tree.tree_leaves(call.values)),
             "empty saved statistics can only feed evaluation batch normalization backward")
    if call.name != "fill":
        need(not any(isinstance(v, Uninitialized) for v in tree.tree_leaves(call.values)),
             "read of uninitialized tensor storage")
    if call.name in MOVEMENT:
        return movement(ctx, call)
    if call.name in ELEMENTS:
        return elementwise(ctx, call)
    if call.name in CONVOLUTIONS:
        return convolution(ctx, call)
    if call.name in POOLING:
        return pooling(ctx, call)
    if call.name in NORMALIZATIONS:
        return normalize(ctx, call)
    if call.name in NEURAL:
        return neural(ctx, call)
    if call.name in OBJECTIVES:
        return objective(ctx, call)
    raise Unsupported(f"no TensorIR lowering for {call.name}.{call.overload}")


def _finish(ctx, phase, returns, limits):
    flat, structure = tree.tree_flatten(returns)
    need(len(flat) <= limits.outputs, "too many graph outputs")
    values = []
    for item in flat:
        if isinstance(item, Value):
            values.append(item)
        elif isinstance(item, EmptyStats):
            need(phase != "backward", "cannot return a saved empty statistic from a backward graph")
        else:
            need(item is None or type(item) in (int, float, bool), "unsupported graph output")
    given = {p.name for p in ctx.ports}
    roots = tuple(dict.fromkeys(item.root for item in values if item.root not in given))
    wide = frozenset(item.root for item in values if item.index64)
    graph = None
    payload = 0
    if roots:
        graph = ctx.builder.finish(*roots).slice(roots)
        need(len(graph.nodes) <= limits.nodes, "TensorIR node budget exceeded")
        payload = sum(graph.types[key].nbytes * (2 if key in wide else 1) for key in graph.outputs)
        payload += sum(arg.type.nbytes for arg in graph.inputs)
        temporary = sum(v.type.nbytes for v in (*graph.constants, *graph.nodes))
        need(temporary <= limits.temporary_bytes, "TensorIR temporary value budget exceeded")
    need(payload <= limits.payload_bytes, "TensorIR input and output staging budget exceeded")
    return Program(phase, tuple(ctx.ports), graph, tuple(flat), structure, tuple(ctx.layouts.items()),
                   wide, ctx.device)


def capture(module, example_inputs, *, phase="inference", limits=Limits()):
    """Lower a static, functional ATen graph, without running its Python forward."""
    need(isinstance(module, torch.fx.GraphModule), "expected a torch.fx.GraphModule")
    need(isinstance(limits, Limits), "expected compiler Limits")
    need(phase in ("inference", "forward", "backward"), "unknown PyTorch graph phase")
    need(len(module.graph.nodes) <= limits.inputs + limits.nodes + 1, "FX node budget exceeded")
    need(0 < len(example_inputs) <= limits.inputs, "expected a bounded nonempty input list")
    ctx = Context(phase)
    values = {}
    finished = False
    result = None
    for node in module.graph.nodes:
        need(not finished, "FX node after output")
        try:
            if node.op == "placeholder":
                need(len(ctx.ports) < len(example_inputs), "missing input example")
                values[node] = ctx.input(example_inputs[len(ctx.ports)])
            elif node.op == "call_function":
                args, kwargs = torch.fx.map_arg((node.args, node.kwargs), values.__getitem__)
                out = _apply(ctx, node.target, args, kwargs)
                _record(ctx, out, node.meta.get("val"))
                values[node] = out
            elif node.op == "output":
                need(len(node.args) == 1 and not node.kwargs, "malformed FX output")
                result = torch.fx.map_arg(node.args[0], values.__getitem__)
                finished = True
            else:
                raise Unsupported(f"unsupported FX operation {node.op}, lift tensors with AOTAutograd")
        except (TypeError, KeyError, IndexError, AttributeError, OverflowError, ValueError) as exc:
            raise Unsupported(f"{phase} node {node.name} ({node.target}): {exc}") from exc
    need(finished and len(ctx.ports) == len(example_inputs), "incomplete graph or argument mismatch")
    need(ctx.device is not None, "expected a tensor input")
    return _finish(ctx, phase, result, limits)
