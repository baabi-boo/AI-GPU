# SPDX-License-Identifier: Apache-2.0
"""Pack variable client requests into a fixed TensorIR batch after an independence proof."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np

from ..ir import InvalidIR, Tensor, TensorType
from ..ir.tensor import storage_dtype
from ..ir.types import check_name, integer
from ..training.state import bind
from .independence import Independence, prove
from .packing import _words
from .plan import Plan
from .request import Request, _index
from .resident import Model


def _resize(spec, rows):
    return TensorType((rows, *spec.shape[1:]), spec.dtype, spec.layout)


def _join(spec, values):
    """Join logical leading rows, retaining storage bits and the declared physical layout."""
    data = np.empty(spec.physical_shape, dtype=storage_dtype(spec.dtype))
    logical = data.transpose(spec.storage_order)
    offset = 0
    for value in values:
        stop = offset+value.type.shape[0]
        logical[offset:stop] = _words(value)
        offset = stop
    # Padding duplicates a valid example and its exact route. All-zero
    # input would, for instance, be an invalid denominator in some graphs.
    if offset < spec.shape[0]:
        logical[offset:] = logical[offset-1]
    return Tensor(spec, data.tobytes())


def _part(tensor, start, stop):
    spec = _resize(tensor.type, stop-start)
    array = _words(tensor)[start:stop]
    return Tensor(spec, array.transpose(spec.storage_order).tobytes())


@dataclass(frozen=True, slots=True, init=False)
class Item:
    """An indivisible client submission checked for a particular batch contract."""

    batcher: Batcher = field(repr=False)
    key: str
    rows: int
    arguments: Mapping[str, Tensor] = field(repr=False)
    routes: Mapping[str, Tensor] = field(repr=False)

    def __init__(self, batcher, key, arguments, routes):
        if type(batcher) is not Batcher:
            raise InvalidIR("expected a checked batch contract")
        check_name(key, "client")
        proof = batcher.proof
        names = proof.batched
        if not isinstance(arguments, Mapping) or set(arguments) != set(names):
            raise InvalidIR("client arguments must exactly cover the per-example inputs")
        values = dict(arguments)
        head = values[names[0]]
        if type(head) is not Tensor or not head.type.rank:
            raise InvalidIR("expected a tensor with one or more client rows")
        rows = integer(head.type.shape[0], "client rows", 1, proof.capacity)
        types = {name: _resize(batcher.arguments[name], rows) for name in names}
        inputs = bind(values, types, "client")
        if type(routes) is str:
            routes = {ctl.name: routes for ctl in batcher.plan.controls}
        if not isinstance(routes, Mapping) or set(routes) != {c.name for c in batcher.plan.controls}:
            raise InvalidIR("expected one client selection per route control")
        indices = {
            c.name: _index(_resize(c.type, rows), routes[c.name], batcher.labels)
            for c in batcher.plan.controls
        }
        object.__setattr__(self, "batcher", batcher)
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "rows", rows)
        object.__setattr__(self, "arguments", MappingProxyType(inputs))
        object.__setattr__(self, "routes", MappingProxyType(indices))

    @property
    def nbytes(self):
        return sum(t.type.nbytes for t in (*self.arguments.values(), *self.routes.values()))


def _validated(batcher, items):
    if type(batcher) is not Batcher or type(items) not in (list, tuple):
        raise InvalidIR("expected a batch contract and bounded submission sequence")
    integer(len(items), "submission count", 1, 65536)
    sequence = tuple(items)
    keys = set()
    for item in sequence:
        if type(item) is not Item or item.batcher is not batcher:
            raise InvalidIR("item belongs to another batch contract")
        if item.key in keys:
            raise InvalidIR(f"repeated client key {item.key!r}")
        keys.add(item.key)
    return sequence


@dataclass(frozen=True, slots=True, init=False)
class Batch:
    """One padded invocation and its exact client row ranges."""

    request: Request = field(repr=False)
    ranges: Mapping[str, tuple[int, int]]
    padding: int

    def __init__(self, batcher, model, items, shared=None):
        sequence = _validated(batcher, items)
        if type(model) is not Model or model.plan is not batcher.plan:
            raise InvalidIR("resident image was compiled for a different batch plan")
        if shared is None:
            shared = {}
        values = bind(shared, batcher.shared, "shared source")
        ranges = {}
        offset = 0
        for item in sequence:
            ranges[item.key] = (offset, offset+item.rows)
            offset += item.rows
        if offset > batcher.proof.capacity:
            raise InvalidIR("assembled batch exceeds the compiled leading extent")
        for name in batcher.proof.batched:
            values[name] = _join(batcher.arguments[name], (item.arguments[name] for item in sequence))
        routes = {}
        for ctl in batcher.plan.controls:
            routes[ctl.name] = _join(ctl.type, (item.routes[ctl.name] for item in sequence))
        request = model.request(values, routes)
        object.__setattr__(self, "request", request)
        object.__setattr__(self, "ranges", MappingProxyType(ranges))
        object.__setattr__(self, "padding", batcher.proof.capacity-offset)

    def split(self, outputs):
        """Validate the complete result set before delivering any private client slices."""
        graph = self.request.graph
        specs = {k: graph.types[k] for k in graph.outputs}
        data = bind(outputs, specs, "packed output")
        return {
            client: {name: _part(data[name], start, stop) for name in graph.outputs}
            for client, (start, stop) in self.ranges.items()
        }

    def deliver(self, result):
        """Demultiplex only a passing comparison for this exact request digest."""
        from .verify import Check
        if type(result) is not Check or result.request.digest != self.request.digest:
            raise InvalidIR("comparison belongs to a different packed request")
        return self.split(result.require().outputs)

    def describe(self):
        return {"request": self.request.describe(), "ranges": dict(self.ranges), "padding": self.padding}


@dataclass(frozen=True, slots=True, init=False)
class Batcher:
    """An immutable set of names, shapes and routing constraints shared across revisions."""

    plan: Plan = field(repr=False)
    proof: Independence
    arguments: Mapping[str, TensorType] = field(repr=False)
    shared: Mapping[str, TensorType] = field(repr=False)
    labels: Mapping[str, int] = field(repr=False)

    def __init__(self, plan, *, shared=()):
        proof = prove(plan, shared=shared)
        inputs = plan.arguments
        fixed = {key: inputs[key] for key in proof.shared}
        slots = {key: index for index, key in enumerate(plan.labels)}
        object.__setattr__(self, "plan", plan)
        object.__setattr__(self, "proof", proof)
        object.__setattr__(self, "arguments", MappingProxyType(inputs))
        object.__setattr__(self, "shared", MappingProxyType(fixed))
        object.__setattr__(self, "labels", MappingProxyType(slots))

    def item(self, key, arguments, routes):
        return Item(self, key, arguments, routes)

    def pack(self, model, items, *, shared=None):
        return Batch(self, model, items, shared)

    def schedule(self, items, *, strategy="ordered", max_states=65536):
        from .schedule import Schedule
        return Schedule(self, items, strategy=strategy, max_states=max_states)
