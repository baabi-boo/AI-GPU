# SPDX-License-Identifier: Apache-2.0
"""Route encoding, immutable typed requests and per-slot work accounting."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
from types import MappingProxyType

import numpy as np

from ..adapters.verify import digest
from ..ir import InvalidIR, Tensor
from ..ir.codec import encode_json
from ..reference import evaluate
from ..training.state import bind
from .plan import Plan
from .resident import Model


def _index(spec, values, labels):
    """Accept a uniform label, a flat sequence in logical order or checked INT32 data."""
    if type(values) is Tensor:
        if values.type != spec:
            raise InvalidIR("routing tensor differs from control shape or index type")
        raw = values.array()
        if int(raw.min()) < 0 or int(raw.max()) >= len(labels):
            raise InvalidIR("routing index outside resident table")
        return values
    if type(values) is str:
        if values not in labels:
            raise InvalidIR(f"unknown adapter label {values!r}")
        return Tensor.splat(spec, labels[values])
    if type(values) not in (tuple, list) or len(values) != spec.numel:
        raise InvalidIR(f"expected {spec.numel} flattened adapter labels")
    encoded = np.empty(spec.numel, dtype="<i4")
    for index, label in enumerate(values):
        if type(label) is not str or label not in labels:
            raise InvalidIR(f"unknown adapter label {label!r}")
        encoded[index] = labels[label]
    return Tensor(spec, encoded.tobytes())


def encode(plan, routes):
    if type(plan) is not Plan:
        raise InvalidIR("expected a routing plan")
    if type(routes) is str:
        routes = {control.name: routes for control in plan.controls}
    if not isinstance(routes, Mapping) or set(routes) != {r.name for r in plan.controls}:
        raise InvalidIR("route keys must match the full set of control names")
    slots = {key: i for i, key in enumerate(plan.labels)}
    return {r.input: _index(r.type, routes[r.name], slots) for r in plan.controls}


def _loads(model, routes):
    counts = {}
    for control in model.plan.controls:
        selected = routes[control.input].array().reshape(-1)
        histogram = np.bincount(selected, minlength=len(model.plan.labels))
        counts[control.name] = MappingProxyType({
            model.plan.labels[i]: int(histogram[i]) for i in np.flatnonzero(histogram)
        })
    return MappingProxyType(counts)


@dataclass(frozen=True, slots=True, init=False)
class Request:
    """One source batch and immutable selection tensors bound to a specific packed model."""

    model: Model = field(repr=False)
    arguments: Mapping[str, Tensor] = field(repr=False)
    routes: Mapping[str, Tensor] = field(repr=False)
    counts: Mapping[str, Mapping[str, int]]
    digest: str

    def __init__(self, model, arguments, routes):
        if type(model) is not Model:
            raise InvalidIR("expected a resident model")
        inputs = bind(arguments, model.plan.arguments, "routed source")
        indices = encode(model.plan, routes)
        key = {"model": model.digest, "source": digest(inputs), "routes": digest(indices)}
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "arguments", MappingProxyType(inputs))
        object.__setattr__(self, "routes", MappingProxyType(indices))
        object.__setattr__(self, "counts", _loads(model, indices))
        object.__setattr__(self, "digest", hashlib.sha256(encode_json(key)).hexdigest())

    @property
    def graph(self):
        return self.model.plan.graph

    @property
    def inputs(self):
        return {**self.arguments, **self.model.parameters, **self.routes}

    def reference(self):
        """Run the actual gather graph using the host TensorIR interpreter."""
        return evaluate(self.graph, self.inputs, limits=self.model.plan.policy.limits)

    def freeze_indices(self):
        """Emit a graph with fixed selection tensors and reusable table arguments."""
        return self.graph.specialize(self.routes)

    def describe(self):
        plan = self.model.plan
        rows = dict.fromkeys(plan.labels, 0)
        for site in plan.accesses:
            for key, count in self.counts[site.control].items():
                rows[key] += count*site.rows_per_selection
        return {
            "model_sha256": self.model.digest, "request_sha256": self.digest,
            "source_sha256": digest(self.arguments), "routes_sha256": digest(self.routes),
            "counts": {k: dict(v) for k, v in self.counts.items()},
            "projection_rows": rows, "request_bytes": plan.request_bytes,
        }

    def write(self, directory, *, include_tables=True, max_shard_bytes=2 << 30):
        """Publish launch inputs for the generic graph or a table-specialized graph."""
        from ..frontend import write_checkpoint

        if type(include_tables) is not bool:
            raise InvalidIR("table inclusion must be boolean")
        data = self.inputs if include_tables else {**self.arguments, **self.routes}
        metadata = {"model_sha256": self.model.digest, "request_sha256": self.digest,
                    "plan_sha256": self.model.plan.digest}
        return write_checkpoint(directory, data, metadata=metadata, max_shard_bytes=max_shard_bytes)
