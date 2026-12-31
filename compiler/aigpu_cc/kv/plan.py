# SPDX-License-Identifier: Apache-2.0
"""Static executable layer and a bound streaming invocation."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..adapters.lower import graph_work
from ..ir import Graph, InvalidIR, Tensor, fingerprint
from ..ir.codec import type_record
from ..ir.types import integer
from ..reference import Limits, evaluate
from ..training.state import bind
from .chunk import Chunk
from .config import MAX_POSITION, Spec
from .lower import lower
from .state import State, identity


def coefficients(spec, position):
    """Use binary64 absolute positions before storing shared FP32 trigonometric coefficients."""
    if spec.rotary is None:
        return {}
    rotary = spec.rotary
    pairs = rotary.width//2
    rates = np.fromiter((rotary.frequency(i) for i in range(pairs)), dtype=np.float64, count=pairs)
    locations = np.arange(spec.chunk, dtype=np.float64)[None, :]+np.asarray(position)[:, None]
    angle = locations[:, None, :, None]*rates
    return {k: Tensor.from_array(fn(angle), spec.angles[k])
            for k, fn in (("cosine", np.cos), ("sine", np.sin))}


@dataclass(frozen=True, slots=True)
class Plan:
    spec: Spec
    limits: Limits = Limits()
    graph: Graph = field(init=False, repr=False)
    digest: str = field(init=False)
    work: int = field(init=False)

    def __post_init__(self):
        if type(self.spec) is not Spec or type(self.limits) is not Limits:
            raise InvalidIR("expected streaming geometry and interpreter limits")
        graph = lower(self.spec)
        self.limits.check(graph)
        object.__setattr__(self, "graph", graph)
        object.__setattr__(self, "work", graph_work(graph))
        object.__setattr__(self, "digest", identity(self.describe()))

    @property
    def io_bytes(self):
        return sum(t.nbytes for t in (*self.spec.inputs.values(), *self.spec.outputs.values()))

    def empty(self, **options):
        return State.empty(self.spec, **options)

    def step(self, state, chunk):
        return Step(self, state, chunk)

    def describe(self):
        return {
            "spec": self.spec.describe(), "spec_sha256": self.spec.digest,
            "graph_sha256": fingerprint(self.graph), "definitions": len(self.graph.nodes),
            "inputs": {k: type_record(t) for k, t in self.spec.inputs.items()},
            "outputs": {k: type_record(t) for k, t in self.spec.outputs.items()},
            "work": self.work, "io_bytes": self.io_bytes,
            "limits": {k: getattr(self.limits, k) for k in self.limits.__slots__},
        }


@dataclass(frozen=True, slots=True)
class Step:
    plan: Plan = field(repr=False)
    state: State = field(repr=False)
    chunk: Chunk = field(repr=False)
    position: tuple[int, ...] = field(init=False)
    valid: tuple[int, ...] = field(init=False)
    digest: str = field(init=False)

    def __post_init__(self):
        plan, state, chunk = self.plan, self.state, self.chunk
        if type(plan) is not Plan or type(state) is not State or type(chunk) is not Chunk:
            raise InvalidIR("expected a checked stream plan, incoming cache and chunk")
        if state.spec != plan.spec or chunk.spec != plan.spec:
            raise InvalidIR("cache or chunk belongs to a different layer")
        end, retained = [], []
        for i, (pos, n) in enumerate(zip(state.position, chunk.accept, strict=True)):
            if pos+chunk.active[i] > MAX_POSITION:
                raise InvalidIR(f"lane {i}: proposal crosses the absolute token limit")
            end.append(pos+n)
            retained.append(min(plan.spec.capacity, state.valid[i]+n))
        object.__setattr__(self, "position", tuple(end))
        object.__setattr__(self, "valid", tuple(retained))
        object.__setattr__(self, "digest", identity({
            "plan": plan.digest, "incoming": state.digest, "chunk": chunk.digest,
        }))

    @property
    def spec(self):
        return self.plan.spec

    @property
    def inputs(self):
        return {**self.state.inputs, **self.chunk.inputs, **coefficients(self.spec, self.state.position)}

    def visible(self, lane, row):
        """Return a half-open interval of *absolute* source token positions."""
        i = integer(lane, "query lane", 0, self.spec.batch-1)
        t = integer(row, "query offset", 0, self.spec.chunk-1)
        if t >= self.chunk.active[i]:
            return None
        current = self.state.position[i]+t
        return max(self.state.interval(i)[0], current-self.spec.history), current+1

    @property
    def scores(self):
        """Number of visible query-key pairs across heads, independent of physical issue count."""
        total = 0
        for valid, active in zip(self.state.valid, self.chunk.active, strict=True):
            growing = min(active, max(0, self.spec.history-valid))
            total += growing*(valid+1)+growing*(growing-1)//2
            total += (active-growing)*(self.spec.history+1)
        return total*self.spec.heads

    def reference(self):
        return evaluate(self.plan.graph, self.inputs, limits=self.plan.limits)

    def transition(self, outputs):
        """Validate the returned state schema and counters. Full verification also checks values."""
        values = bind(outputs, self.spec.outputs, "stream outputs")
        found = tuple(values["next_valid"].array().tolist())
        if found != self.valid:
            raise InvalidIR("returned occupancy differs from the accepted prefix")
        buffers = {"past_key": values["next_key"], "past_value": values["next_value"]}
        return State(self.spec, buffers, self.position, origin=self.state.origin)

    def describe(self):
        return {
            "step_sha256": self.digest, "plan_sha256": self.plan.digest,
            "cache_sha256": self.state.digest, "chunk_sha256": self.chunk.digest,
            "active": self.chunk.active, "accepted": self.chunk.accept,
            "begin": self.state.position, "end": self.position, "valid": self.valid,
            "visible_scores": self.scores,
        }
