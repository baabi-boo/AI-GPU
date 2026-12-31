# SPDX-License-Identifier: Apache-2.0
"""Generate a joint loss, reverse, accumulation and all-or-nothing optimizer graph."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Mapping

from ..autodiff import Pullback, Statistics, gradient_type, vjp
from ..autodiff.emit import Emitter
from ..ir import DType, Graph, InvalidIR, TensorType
from ..ir.codec import type_record
from .config import Adafactor, AdamW, Recipe, SGD
from .factor import buffers
from .optimizer import clip, finite, fold, proposal


@dataclass(frozen=True, slots=True)
class Cell:
    """A named component of a parameter's persistent state, carried between calls."""

    parameter: str
    role: str
    read: str
    write: str
    type: TensorType

    def describe(self):
        return {
            "parameter": self.parameter, "role": self.role, "read": self.read,
            "write": self.write, "type": type_record(self.type),
        }


@dataclass(frozen=True, slots=True)
class Controls:
    scale: str
    boundary: str | None
    first: str | None
    groups: tuple[Mapping[str, str], ...]

    def describe(self):
        return {
            "scale": self.scale, "boundary": self.boundary, "first": self.first,
            "groups": [dict(g) for g in self.groups],
        }


@dataclass(frozen=True, slots=True)
class Measures:
    finite: str
    applied: str
    peak: str
    length: str
    clipped: str

    def names(self):
        return (self.finite, self.applied, self.peak, self.length, self.clipped)

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Lowered:
    graph: Graph
    pullback: Pullback
    controls: Controls
    measures: Measures
    cells: tuple[Cell, ...]
    stats: Statistics


_BOOL = TensorType((), DType.BOOL)
_FLOAT = TensorType((), DType.FP32)


def _validate(source, recipe):
    if type(source) is not Graph or type(recipe) is not Recipe:
        raise InvalidIR("expected a checked graph and training recipe")
    if recipe.loss not in source.outputs or source.types[recipe.loss] != _FLOAT:
        raise InvalidIR("training requires a public rank-zero FP32 loss")
    inputs = {item.name: item.type for item in source.inputs}
    for name in recipe.parameters:
        if name not in inputs or not inputs[name].dtype.floating:
            raise InvalidIR(f"{name}: trainable parameters must be floating graph inputs")


def _controls(e, recipe, scale):
    boundary = e.seed(_BOOL, "boundary") if recipe.accumulation > 1 else None
    needs_first = any(isinstance(g.method, SGD) and g.method.momentum for g in recipe.groups)
    first = e.seed(_BOOL, "first") if needs_first else None
    groups = []
    for group in recipe.groups:
        keys = {"rate": e.seed(_FLOAT, "rate")}
        if isinstance(group.method, AdamW):
            keys["bias1"] = e.seed(_FLOAT, "bias1")
            keys["root2"] = e.seed(_FLOAT, "root2")
        if isinstance(group.method, Adafactor):
            keys["contribution"] = e.seed(_FLOAT, "contribution")
        groups.append(MappingProxyType(keys))
    return Controls(scale, boundary, first, tuple(groups))


def _buffers(e, recipe):
    values = {}
    for group in recipe.groups:
        for name in group.parameters:
            spec = e.type(name)
            wide = gradient_type(spec)
            slots = {"parameter": name}
            if spec.dtype != DType.FP32:
                slots["master"] = e.seed(wide, "master")
            if isinstance(group.method, Adafactor):
                slots.update(buffers(e, group.method, wide))
            else:
                for role in group.method.slots:
                    slots[role] = e.seed(wide, role)
            if recipe.accumulation > 1:
                slots["pending"] = e.seed(wide, "pending")
            values[name] = slots
    return values


def _gradients(e, recipe, buffers, program, controls):
    """Drop the entire window on any nonfinite source or accumulated gradient."""
    checks = [finite(e, recipe.loss)]
    accepted = {}
    for name, key in program.gradients.items():
        grad = e.op("div", key, controls.scale)
        if recipe.accumulation > 1:
            grad = e.op("div", grad, e.fill(float(recipe.accumulation)))
            grad = e.op("add", grad, buffers[name]["pending"])
        valid = finite(e, grad)
        checks.append(valid)
        # Keep nonfinite inputs out of the optimizer even though the
        # eventual transaction is masked on all parameters.
        accepted[name] = e.op("where", valid, grad, e.fill(0.))
    return accepted, fold(e, "logical_and", checks)


def _candidates(e, recipe, controls, buffers, gradients):
    plans = {}
    flags = []
    for group, group_ports in zip(recipe.groups, controls.groups, strict=True):
        knobs = dict(group_ports)
        if controls.first:
            knobs["first"] = controls.first
        for name in group.parameters:
            states = proposal(e, group, gradients[name], buffers[name], knobs)
            flags.extend(finite(e, value) for value in states.values())
            plans[name] = states
    return plans, fold(e, "logical_and", flags)


def _select(e, old, new, pending, valid, apply):
    cells = []
    for name, slots in old.items():
        for role, key in slots.items():
            spec = e.type(key)
            if role == "pending":
                keep = e.op("logical_and", valid, e.op("logical_not", apply))
                value = e.op("where", keep, pending[name], e.fill(0.))
            else:
                value = e.op("where", apply, new[name][role], key)
            result = e.op("copy", e.relayout(value, spec.layout), distinct=True)
            if e.type(result) != spec:
                raise InvalidIR(f"{name}: {role} state type changed during lowering")
            cells.append(Cell(name, role, key, result, spec))
    return tuple(cells)


def lower(source: Graph, recipe: Recipe):
    """Generate a single pure transfer. Publication and step indexing remain explicit."""
    _validate(source, recipe)
    pb = vjp(source, recipe.parameters, recipe.loss, policy=recipe.policy)
    e = Emitter(pb.graph, recipe.policy)
    controls = _controls(e, recipe, pb.seeds[recipe.loss])
    buffers = _buffers(e, recipe)
    merged, finite_batch = _gradients(e, recipe, buffers, pb, controls)
    gradients, peak, length, clipped = clip(e, merged, recipe.clip_norm)
    candidates, finite_update = _candidates(e, recipe, controls, buffers, gradients)
    if controls.boundary:
        safe = e.op("logical_or", e.op("logical_not", controls.boundary), finite_update)
        good = e.op("logical_and", finite_batch, safe)
        apply = e.op("logical_and", good, controls.boundary)
    else:
        good = e.op("logical_and", finite_batch, finite_update)
        apply = good
    cells = _select(e, buffers, candidates, merged, good, apply)
    # Keep each metadata port distinct even when the two acceptance
    # flags equal each other for a one-microbatch recipe.
    measures = Measures(*(e.op("copy", value, distinct=True)
                          for value in (good, apply, peak, length, clipped)))
    outputs = (*source.outputs, *(c.write for c in cells), *measures.names())
    graph, stats = e.finish(outputs)
    return Lowered(graph, pb, controls, measures, cells, stats)
