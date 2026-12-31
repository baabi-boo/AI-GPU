# SPDX-License-Identifier: Apache-2.0
"""Explicit forward/backward graph splitting with a bounded activation checkpoint planner."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
from types import MappingProxyType
from typing import Mapping

from ..ir import Graph, Input, InvalidIR, Node, Tensor, fingerprint
from ..ir.types import MAX_ADDRESS, integer
from ..reference import Limits, element_work, evaluate
from .request import names
from .reverse import Pullback, Result, _checked


def _live(graph, outputs, cuts):
    """Find the exact reverse inputs required when selected definitions become ports."""
    pending = list(outputs)
    seen = set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        definition = graph.values[key]
        if key not in cuts and isinstance(definition, Node):
            pending.extend(definition.inputs)
    return seen


def _bytes(graph, keys):
    return sum(graph.types[key].nbytes for key in keys)


def _bill(graph, op):
    return element_work(op, tuple(graph.types[k] for k in op.inputs))


def _cost(graph):
    return sum(_bill(graph, op) for op in graph.nodes)


def _inputs(graph):
    return {item.name: item.type for item in graph.inputs}


def _outputs(graph):
    return {key: graph.types[key] for key in graph.outputs}


class _Cut:
    """A legal split never duplicates an input, constant or already-retained output."""

    def __init__(self, program):
        if type(program) is not Pullback or not program.request.retain:
            raise InvalidIR("activation checkpointing requires a pullback with retained outputs")
        self.program = program
        self.graph = program.graph
        self.results = tuple(program.gradients.values())
        self.public = {k for k in program.retained if isinstance(program.source.values[k], Node)}
        self.required = _live(self.graph, self.results, self.public)
        # Only values genuinely shared by the two phases can save
        # recomputation. In particular, a hidden differentiation root
        # may be reachable only from the gradient pass.
        available = program.source.reachable() & self.required - self.public
        self.work = {op.name: _bill(self.graph, op) for op in program.source.nodes
                     if op.name in available}
        self.candidates = tuple(self.work)

    def evaluate(self, saved):
        used = _live(self.graph, self.results, self.public | saved)
        stored = used & saved
        bill = sum(self.work.get(k, 0) for k in used-stored)
        return stored, _bytes(self.graph, stored), bill

    def search(self, capacity, max_trials):
        """Greedy saved-work-per-byte with exact dependency, storage and replay costs.

        Evaluate a bounded number of cuts. Larger activations are not
        charged pro rata. An additional checkpoint may make a previous
        one unnecessary, in which case both its bytes and port disappear.
        """
        current = set()
        previous = 0
        bill = sum(self.work.values())
        trials = 0
        candidates = sorted(self.candidates,
                            key=lambda k: (-Fraction(self.work[k], self.graph.types[k].nbytes), k))
        while bill and trials < max_trials:
            best = None
            winner = None
            for name in candidates:
                if trials == max_trials:
                    break
                if name in current or self.graph.types[name].nbytes > capacity:
                    continue
                trial, size, cost = self.evaluate(current | {name})
                trials += 1
                if size > capacity or cost >= bill:
                    continue
                # A smaller or equal-cost storage replacement that
                # reduces work always wins over a size increase.
                rank = (size <= previous, Fraction(bill-cost, max(size-previous, 1)),
                        bill-cost, -size)
                if best is None or rank > best:
                    best = rank
                    winner = trial, size, cost
            if winner is None:
                break
            current, previous, bill = winner
        return tuple(k for k in self.candidates if k in current), trials

    def split(self, saved):
        chosen = set(saved)
        if not chosen.issubset(self.work):
            raise InvalidIR("activation checkpoint is not shared by the forward and backward passes")
        live = _live(self.graph, self.results, self.public | chosen)
        if not chosen.issubset(live):
            raise InvalidIR("redundant checkpoint hidden behind another saved activation")
        boundary = live & (self.public | chosen)
        captures = tuple(k for k in (*self.program.retained, *saved) if k in boundary)
        captured = set(captures)
        forward = self.program.source.slice((*self.program.retained, *saved), keep_inputs=True)
        ports = tuple(i for i in self.graph.inputs if i.name in live)
        extra = tuple(Input(k, self.graph.types[k]) for k in captures)
        constants = tuple(c for c in self.graph.constants if c.name in live)
        recompute = live-captured
        nodes = tuple(op for op in self.graph.nodes if op.name in recompute)
        backward = Graph(self.graph.name, ports+extra, constants, nodes, self.results)
        return forward, backward, captures


@dataclass(frozen=True, slots=True)
class Cost:
    """Storage here counts typed logical payloads between phases, excluding arenas."""

    saved_bytes: int
    retained_output_bytes: int
    retained_input_bytes: int
    capture_bytes: int
    forward_work: int
    backward_work: int
    joint_work: int
    recomputed_work: int
    search_trials: int

    @property
    def total_work(self):
        return self.forward_work+self.backward_work


@dataclass(frozen=True, slots=True, init=False)
class Checkpoint:
    """Split a differentiated graph for separate forward and reverse calls.

    Supply saved to choose exact checkpoints, or max_saved_bytes for
    bounded automatic planning. Already public outputs count separately
    from additional saved activations. Inputs are retained by reference
    only when required by the second graph.
    """

    program: Pullback
    forward: Graph
    backward: Graph
    candidates: tuple[str, ...]
    saved: tuple[str, ...]
    captures: tuple[str, ...]
    required_inputs: tuple[str, ...]
    cost: Cost

    def __init__(self, program: Pullback, *, saved=None, max_saved_bytes=0, max_trials=256):
        integer(max_saved_bytes, "saved activation budget", 0, MAX_ADDRESS)
        integer(max_trials, "checkpoint trial limit", 1, 65536)
        planner = _Cut(program)
        if saved is not None:
            if max_saved_bytes or max_trials != 256:
                raise InvalidIR("choose explicit checkpoints or automatic search parameters")
            selected = names(saved, "activation checkpoint", empty=True)
            trials = 0
        else:
            selected, trials = planner.search(max_saved_bytes, max_trials)
        forward, backward, captures = planner.split(selected)
        keep = tuple(i.name for i in program.source.inputs if i.name in backward.values)
        fwd, bwd, joint = _cost(forward), _cost(backward), _cost(program.graph)
        saved_set, _, extra = planner.evaluate(set(selected))
        if saved_set != set(selected) or fwd+bwd != joint+extra:
            raise InvalidIR("inconsistent checkpoint work calculation")
        cost = Cost(_bytes(forward, selected), _bytes(forward, program.retained),
                    _bytes(program.source, keep), _bytes(forward, captures),
                    fwd, bwd, joint, extra, trials)
        object.__setattr__(self, "program", program)
        object.__setattr__(self, "forward", forward)
        object.__setattr__(self, "backward", backward)
        object.__setattr__(self, "candidates", planner.candidates)
        object.__setattr__(self, "saved", selected)
        object.__setattr__(self, "captures", captures)
        object.__setattr__(self, "required_inputs", keep)
        object.__setattr__(self, "cost", cost)

    def prepare(self, inputs, outputs):
        """Attach checked typed outputs from a reference or device execution."""
        return Tape(self, inputs, outputs)

    def run(self, inputs, *, limits: Limits = Limits()):
        return self.prepare(inputs, evaluate(self.forward, inputs, limits=limits))

    def describe(self):
        return {
            "schema": "aigpu.autodiff.checkpoint.v1", "gradient_manifest_sha256": self.program.digest,
            "forward_sha256": fingerprint(self.forward), "backward_sha256": fingerprint(self.backward),
            "candidates": self.candidates, "saved": self.saved, "captures": self.captures,
            "required_inputs": self.required_inputs,
            "cost": {**asdict(self.cost), "total_work": self.cost.total_work},
        }


@dataclass(frozen=True, slots=True, init=False)
class Tape:
    """Only immutable Tensor objects cross the boundary. Multiple backward seeds are allowed."""

    checkpoint: Checkpoint
    outputs: Mapping[str, Tensor]
    _stored: Mapping[str, Tensor]

    def __init__(self, checkpoint: Checkpoint, inputs, outputs):
        if type(checkpoint) is not Checkpoint:
            raise InvalidIR("expected an activation checkpoint program")
        data = _checked(inputs, _inputs(checkpoint.forward), "forward input")
        values = _checked(outputs, _outputs(checkpoint.forward), "forward output")
        stored = {k: data[k] for k in checkpoint.required_inputs}
        stored.update({k: values[k] for k in checkpoint.captures})
        retained = {k: values[k] for k in checkpoint.program.retained}
        object.__setattr__(self, "checkpoint", checkpoint)
        object.__setattr__(self, "outputs", MappingProxyType(retained))
        object.__setattr__(self, "_stored", MappingProxyType(stored))

    def feed(self, cotangents=None):
        """Prepare the second phase in its own input order, excluding unused cotangents."""
        program = self.checkpoint.program
        supplied = {} if cotangents is None else cotangents
        checked = _checked(supplied, program.seed_types, "cotangent")
        values = dict(self._stored)
        values.update({program.seeds[key]: v for key, v in checked.items()})
        return {k.name: values[k.name] for k in self.checkpoint.backward.inputs}

    def split(self, outputs):
        values = _checked(outputs, _outputs(self.checkpoint.backward), "backward output")
        grads = {k: values[v] for k, v in self.checkpoint.program.gradients.items()}
        return Result(self.outputs, MappingProxyType(grads))

    def run(self, cotangents=None, *, limits: Limits = Limits()):
        result = evaluate(self.checkpoint.backward, self.feed(cotangents), limits=limits)
        return self.split(result)
