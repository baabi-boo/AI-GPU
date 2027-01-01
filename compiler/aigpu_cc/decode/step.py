# SPDX-License-Identifier: Apache-2.0
"""Bind the old cache, hidden rows and dynamic adapter selections to one physical program."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .. import kv, routing
from ..ir import InvalidIR, Tensor
from ..ir.tensor import storage_dtype
from ..kv.plan import coefficients
from ..kv.state import _finite, counter, identity
from ..reference import evaluate
from .request import Placement, Turn, place
from .state import Snapshot, padded


def _gather(before, assignment):
    spec = before.plan.spec
    order = assignment.parents
    if order == tuple(range(spec.batch)):
        return before.cache
    cache = before.cache.remap(order)
    if cache.position == assignment.starts:
        return cache
    # Fresh nonzero origins use the same zeroed buffers as a reset.
    origins = padded([l.origin for l in assignment.lanes], spec.batch)
    return kv.State(spec, cache.buffers, assignment.starts, origin=origins)


def _tokens(plan, turn):
    source = plan.source.type
    raw = np.zeros(source.physical_shape, dtype=storage_dtype(source.dtype))
    target = raw.transpose(source.storage_order)
    for lane, request in enumerate(turn.requests):
        x = request.tokens
        if x is None:
            continue
        _finite(request.key, x)
        target[lane, :request.active] = np.frombuffer(x.data, dtype=raw.dtype).reshape(x.type.shape)
    return Tensor(source, raw.tobytes())


def _project(plan, turn, layout):
    arguments = {plan.source.name: _tokens(plan, turn)}
    controls = {entry.name: layout.labels for entry in plan.router.controls}
    return turn.model.request(arguments, controls)


@dataclass(frozen=True, slots=True)
class Step:
    before: Snapshot = field(repr=False)
    turn: Turn = field(repr=False)
    placement: Placement = field(init=False)
    cache: kv.State = field(init=False, repr=False)
    projection: routing.Request = field(init=False, repr=False)
    digest: str = field(init=False)

    def __post_init__(self):
        if type(self.before) is not Snapshot:
            raise InvalidIR("expected a sequence-owned KV snapshot")
        layout = place(self.before.plan, self.before.lanes, self.turn)
        object.__setattr__(self, "placement", layout)
        object.__setattr__(self, "projection", _project(self.plan, self.turn, layout))
        object.__setattr__(self, "cache", _gather(self.before, layout))
        object.__setattr__(self, "digest", identity(self.describe()))

    @property
    def plan(self):
        return self.before.plan

    @property
    def inputs(self):
        spec = self.plan.spec
        return {
            **{self.plan.ports[k]: v for k, v in self.projection.inputs.items()},
            **self.cache.inputs, **coefficients(spec, self.cache.position),
            "active": counter(spec, self.placement.loads),
            "accept": counter(spec, self.placement.accepted),
        }

    def reference(self):
        """Evaluate the complete physical graph, including table gathers and prefix commitment."""
        return evaluate(self.plan.graph, self.inputs, limits=self.plan.limits)

    def attention(self, components):
        """Construct the independent streaming invocation for already projected features."""
        chunk = kv.Chunk(self.plan.spec, components, active=self.placement.loads,
                         accept=self.placement.accepted)
        bound = self.plan.layer.step(self.cache, chunk)
        count = self.plan.spec.batch
        if (bound.scores != self.placement.visible
                or bound.position != padded([l.position for l in self.placement.lanes], count)):
            raise InvalidIR("decoder chronology differs from attention geometry")
        return bound

    def describe(self):
        return {
            "plan_sha256": self.plan.digest, "turn_sha256": self.turn.digest,
            "predecessor_sha256": self.before.digest, "selected_cache_sha256": self.cache.digest,
            "projection": self.projection.describe(), "placement": self.placement.describe(),
        }

    def write(self, directory, *, max_shard_bytes=2 << 30):
        """Publish complete graph inputs, including adapter tables and rotary coefficients."""
        from ..frontend import write_checkpoint
        return write_checkpoint(directory, self.inputs, max_shard_bytes=max_shard_bytes,
                                metadata={"plan_sha256": self.plan.digest, "step_sha256": self.digest})
