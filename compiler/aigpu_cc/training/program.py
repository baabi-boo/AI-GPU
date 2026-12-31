# SPDX-License-Identifier: Apache-2.0
"""A static TensorIR training step and its immutable launch bindings."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import math
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..ir import Graph, InvalidIR, Tensor, fingerprint
from ..ir.codec import encode_json
from ..ir.types import MAX_ADDRESS, integer
from ..reference import Limits, evaluate
from .clock import Action
from .config import Adafactor, AdamW, MAX_STEPS, Recipe
from .lowering import Lowered, lower
from .state import State, bind


def _input_types(source):
    return {arg.name: arg.type for arg in source.inputs}


@dataclass(frozen=True, slots=True, init=False)
class Program:
    """The graph, port roles and schedule policy for any number of accepted steps."""

    source: Graph
    recipe: Recipe
    lowered: Lowered
    digest: str

    def __init__(self, source: Graph, recipe: Recipe, *, max_state_bytes=256 << 20):
        integer(max_state_bytes, "training state limit", 1, MAX_ADDRESS)
        lowered = lower(source, recipe)
        if sum(cell.type.nbytes for cell in lowered.cells) > max_state_bytes:
            raise InvalidIR("compiled parameter and optimizer state exceed the byte limit")
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "recipe", recipe)
        object.__setattr__(self, "lowered", lowered)
        digest = hashlib.sha256(encode_json(self.describe())).hexdigest()
        object.__setattr__(self, "digest", digest)

    @property
    def graph(self):
        return self.lowered.graph

    @property
    def cells(self):
        return self.lowered.cells

    @property
    def controls(self):
        return self.lowered.controls

    @property
    def measures(self):
        return self.lowered.measures

    @property
    def state_types(self):
        return {c.read: c.type for c in self.cells}

    @property
    def state_bytes(self):
        return sum(c.type.nbytes for c in self.cells)

    @property
    def parameter_types(self):
        return {name: self.source.types[name] for name in self.recipe.parameters}

    @property
    def batch_types(self):
        trainable = set(self.recipe.parameters)
        return {i.name: i.type for i in self.source.inputs if i.name not in trainable}

    def initial(self, parameters, *, masters=None):
        return State.initial(self, parameters, masters=masters)

    def read(self, directory, **options):
        return State.read(self, directory, **options)

    def prepare(self, state: State, batch):
        return Attempt(self, state, batch)

    def run(self, state: State, batch, *, limits: Limits = Limits()):
        """Execute exactly one training call through the reference interpreter."""
        return self.prepare(state, batch).run(limits=limits)

    def describe(self):
        return {
            "schema": "aigpu.training.program.v1", "source_sha256": fingerprint(self.source),
            "graph_sha256": fingerprint(self.graph), "recipe": self.recipe.describe(),
            "pullback_sha256": self.lowered.pullback.digest, "state_bytes": self.state_bytes,
            "batch": tuple(self.batch_types), "retained": self.source.outputs,
            "controls": self.controls.describe(), "measures": self.measures.describe(),
            "state": [cell.describe() for cell in self.cells], "nodes": len(self.graph.nodes),
            "optimizer_expansion": asdict(self.lowered.stats),
        }


@dataclass(frozen=True, slots=True)
class Step:
    """A checked transfer. The original state remains usable, including on a skip."""

    before_sha256: str
    state: State
    action: Action
    outputs: Mapping[str, Tensor]
    loss: float
    norm: float | None
    clipped: bool
    rates: tuple[float, ...]
    scale: float

    def describe(self):
        return {
            "before_sha256": self.before_sha256, "after_sha256": self.state.digest,
            "clock": self.state.clock.describe(), "action": self.action.value,
            "loss": self.loss if math.isfinite(self.loss) else None,
            "gradient_norm": self.norm, "clipped": self.clipped,
            "rates": self.rates, "loss_scale": self.scale,
            "outputs": {name: tensor.digest() for name, tensor in self.outputs.items()},
        }


def _controls(program, state):
    clock = state.clock
    ports = program.controls
    data, rates = {}, []

    def put(key, value):
        data[key] = Tensor.splat(program.graph.types[key], value)

    put(ports.scale, clock.scale)
    if ports.boundary is not None:
        put(ports.boundary, clock.boundary(program.recipe))
    if ports.first is not None:
        put(ports.first, clock.steps == 0)
    for group, keys in zip(program.recipe.groups, ports.groups, strict=True):
        rate = group.schedule.at(clock.steps)
        if isinstance(group.method, Adafactor):
            rate = group.method.rate(rate, clock.steps+1)
            put(keys["contribution"], group.method.contribution(clock.steps+1))
        rates.append(rate)
        put(keys["rate"], rate)
        if isinstance(group.method, AdamW):
            first, second = group.method.corrections(clock.steps+1)
            put(keys["bias1"], first)
            put(keys["root2"], second)
    return data, tuple(rates)


@dataclass(frozen=True, slots=True, init=False)
class Attempt:
    """One bound transfer. The stage owner chooses reference or device execution."""

    program: Program
    before: State
    feed: Mapping[str, Tensor]
    rates: tuple[float, ...]
    batch: Mapping[str, Tensor]

    def __init__(self, program: Program, state: State, batch):
        if type(program) is not Program or type(state) is not State or state.program_sha256 != program.digest:
            raise InvalidIR("training state belongs to another program")
        if state.clock.attempts == MAX_STEPS:
            raise InvalidIR("training attempt counter exhausted")
        batch = bind(batch, program.batch_types, "microbatch")
        controls, rates = _controls(program, state)
        feed = {**state.values, **batch, **controls}
        typed = bind(feed, _input_types(program.graph), "training feed")
        object.__setattr__(self, "program", program)
        object.__setattr__(self, "before", state)
        object.__setattr__(self, "feed", MappingProxyType(typed))
        object.__setattr__(self, "rates", rates)
        object.__setattr__(self, "batch", MappingProxyType(batch))

    def complete(self, outputs) -> Step:
        """Check metadata and the full next state before exposing a single accepted update."""
        p = self.program
        graph = p.graph
        data = bind(outputs, {k: graph.types[k] for k in graph.outputs}, "training output")
        flags = p.measures
        good = data[flags.finite].array().item()
        applied = data[flags.applied].array().item()
        clipped = data[flags.clipped].array().item()
        loss = float(data[p.recipe.loss].array().item())
        peak = float(data[flags.peak].array().item())
        length = float(data[flags.length].array().item())
        if good and not math.isfinite(loss):
            raise InvalidIR("training result accepted a nonfinite loss")
        if (not 0 <= peak < math.inf or not 0 <= length < math.inf or (peak == 0.) != (length == 0.)
                or (length and length < 1.)):
            raise InvalidIR("inconsistent gradient norm statistics")
        # Match the graph's single-precision quotient. Comparing a
        # widened norm to the cap can disagree at a rounded boundary.
        cap = p.recipe.clip_norm
        with np.errstate(under="ignore"):
            expected = cap is not None and peak > float(np.float32(cap)/np.float32(length or 1.))
        if clipped != expected:
            raise InvalidIR("clip flag disagrees with the gradient norm and cap")
        clock, action = self.before.clock.advance(p.recipe, good)
        if applied != (action is Action.APPLIED):
            raise InvalidIR("optimizer transaction disagrees with accumulation boundary")
        next_values = {}
        for cell in p.cells:
            value = data[cell.write]
            if cell.role != "pending" and not applied and value != self.before.values[cell.read]:
                raise InvalidIR(f"{cell.parameter}: uncommitted optimizer state changed")
            next_values[cell.read] = value
        after = State(p, clock, next_values)
        returned = MappingProxyType({k: data[k] for k in p.source.outputs})
        return Step(self.before.digest, after, action, returned, loss,
                    peak*length if good else None, clipped and applied, self.rates, self.before.clock.scale)

    def run(self, *, limits: Limits = Limits()):
        return self.complete(evaluate(self.program.graph, self.feed, limits=limits))
