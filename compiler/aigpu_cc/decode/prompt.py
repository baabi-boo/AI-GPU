# SPDX-License-Identifier: Apache-2.0
"""Chunk variable-length proposals while keeping speculative history out of the committed cache."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Mapping

import numpy as np

from .. import kv, routing
from ..bundle import publish_new
from ..ir import InvalidIR, Tensor, TensorType
from ..ir.codec import encode_json
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..kv.state import identity
from ..rv64 import repository
from .archive import collect, members
from .request import Request, Turn, place
from .schedule import Limits, Results, Schedule
from .state import Snapshot
from .verify import Policy


MANIFEST = "prompt.json"
FORMAT = "aigpu.decode.prompt.v1"


def _ceil(n, chunk):
    return (n+chunk-1)//chunk


def _durable(active, accept, chunk):
    """Use a normal partial commit if the last physical call can score the entire rejected tail."""
    before_last = max(0, _ceil(active, chunk)-1)*chunk
    return active if accept >= before_last else accept


def _counts(plan, lengths, limits):
    """Check the padded call budget without reading a single hidden state."""
    width = plan.spec.chunk
    rows = tuple(_durable(n, accepted, width) for n, accepted in lengths)
    suffix = tuple(n-stop for (n, _), stop in zip(lengths, rows, strict=True))
    committed = max(1, _ceil(max(rows), width))
    temporary = _ceil(max(suffix), width)
    limits.admit(plan, committed+temporary)
    return rows, committed, temporary


def _bounds(initial, model, requests, retire, limits):
    plan = initial.plan
    if type(requests) not in (tuple, list) or not 1 <= len(requests) <= plan.spec.batch:
        raise InvalidIR("prompt needs between one and batch named sequences")
    if not all(type(r) is Request for r in requests):
        raise InvalidIR("expected named decoder requests")
    placeholder = tuple(replace(r, tokens=None, accept=0) for r in requests)
    layout = place(plan, initial.lanes, Turn(model, placeholder, retire))
    for i, req in enumerate(requests):
        if req.active+layout.starts[i] > kv.MAX_POSITION:
            raise InvalidIR(f"{req.key}: prompt crosses the position limit")
        if req.tokens is not None and req.tokens.type != plan.token_type(req.active):
            raise InvalidIR(f"{req.key}: incompatible hidden state type")
    return _counts(plan, tuple((r.active, r.accept) for r in requests), limits)


def _fragment(plan, request, axis, stop, *, first, scoring):
    n = max(0, min(stop-axis, plan.spec.chunk))
    tensor = None
    if n:
        stride = plan.hidden_width*plan.source.type.dtype.bytes
        raw = request.tokens.data[axis*stride:(axis+n)*stride]
        tensor = Tensor(plan.token_type(n), raw)
    # After the durable checkpoint, commit within the temporary
    # branch so later rejected queries still see their causal history.
    count = n if scoring else min(n, max(0, request.accept-axis))
    if first:
        return replace(request, tokens=tensor, accept=count)
    return Request(request.key, request.adapter, tensor, accept=count)


def _turns(plan, model, requests, retire, rows, committed, temporary):
    calls = []
    for i in range(committed):
        group = tuple(
            _fragment(plan, req, i*plan.spec.chunk, stop, first=i == 0, scoring=False)
            for req, stop in zip(requests, rows, strict=True)
        )
        calls.append(Turn(model, group, retire if i == 0 else ()))
    for i in range(temporary):
        group = tuple(
            _fragment(plan, req, start+i*plan.spec.chunk, req.active, first=False, scoring=True)
            for req, start in zip(requests, rows, strict=True)
        )
        calls.append(Turn(model, group))
    return tuple(calls)


@dataclass(frozen=True, slots=True)
class Prompt:
    """Score arbitrary lengths with one fixed-width graph and one durable prefix decision.

    A rejected tail that crosses a tile boundary requires a temporary
    continuation. The published state always precedes those calls.
    """

    before: Snapshot = field(repr=False)
    model: routing.Model = field(repr=False)
    requests: tuple[Request, ...] = field(repr=False)
    retire: tuple[str, ...] = ()
    policy: Policy = Policy()
    limits: Limits = Limits()
    schedule: Schedule = field(init=False, repr=False)
    durable_calls: int = field(init=False)
    digest: str = field(init=False)

    def __post_init__(self):
        if type(self.before) is not Snapshot or type(self.limits) is not Limits or type(self.policy) is not Policy:
            raise InvalidIR("expected decoder snapshot, policy and prompt limits")
        plan = self.before.plan
        plan.check_model(self.model)
        rows, committed, temporary = _bounds(self.before, self.model, self.requests, self.retire, self.limits)
        turns = _turns(plan, self.model, self.requests, self.retire, rows, committed, temporary)
        schedule = Schedule(self.before, turns, self.policy, self.limits)
        object.__setattr__(self, "requests", tuple(self.requests))
        object.__setattr__(self, "retire", turns[0].retire)
        object.__setattr__(self, "schedule", schedule)
        object.__setattr__(self, "durable_calls", committed)
        object.__setattr__(self, "digest", identity(self.describe()))

    @property
    def temporary_calls(self):
        return len(self.schedule.turns)-self.durable_calls

    def describe(self):
        return {
            "schedule_sha256": self.schedule.digest, "durable_calls": self.durable_calls,
            "temporary_calls": self.temporary_calls, "requests": [r.describe() for r in self.requests],
            "scored_tokens": sum(r.active for r in self.requests),
            "committed_tokens": sum(r.accept for r in self.requests),
            "physical": self.schedule.cost.describe(),
        }

    def verify(self):
        return Completion(self, self.schedule.verify())

    def run(self, module, session, directory, *, timeout_s=300):
        root = repository.create(directory)
        results = self.schedule.run(module, session, root/"turns", timeout_s=timeout_s)
        response = Completion(self, results)
        publish_new(root/MANIFEST, encode_json(response.manifest()))
        return response

    def replay(self, module, directory, *, expected_sha256):
        root, meta = collect(directory, MANIFEST, expected_sha256)
        members(root, (MANIFEST, "turns"))
        if meta.get("format") != FORMAT or meta.get("prompt_sha256") != self.digest:
            raise InvalidIR("record belongs to a different prompt or prefix decision")
        results = self.schedule.replay(module, root/"turns", expected_sha256=meta.get("results_sha256"))
        response = Completion(self, results)
        if response.digest != expected_sha256:
            raise InvalidIR("prompt replay differs from canonical output assembly")
        return response


def _assemble(requests, results):
    spec = results.schedule.plan.spec
    parts = {}
    for lane, request in enumerate(requests):
        if not request.active:
            continue
        t = TensorType((spec.heads, request.active, spec.values), spec.dtype)
        parts[lane] = np.empty(t.shape, dtype=storage_dtype(t.dtype))
    cursors = [0]*len(requests)
    for response in results.steps:
        source = response.attention.context
        rows = np.frombuffer(source.data, dtype=storage_dtype(source.type.dtype)).reshape(source.type.shape)
        for lane, target in parts.items():
            n = response.step.placement.loads[lane]
            offset = cursors[lane]
            target[:, offset:offset+n] = rows[lane, :, :n]
            cursors[lane] += n
    if any(r.active != cursors[i] for i, r in enumerate(requests)):
        raise InvalidIR("physical query lengths do not cover the full prompt")
    return {requests[i].key: Tensor(TensorType(piece.shape, spec.dtype), piece.tobytes())
            for i, piece in parts.items()}


@dataclass(frozen=True, slots=True)
class Completion:
    """Named contexts for every scored token, with exactly one durable cache successor."""

    prompt: Prompt = field(repr=False)
    results: Results = field(repr=False)
    after: Snapshot = field(init=False, repr=False)
    contexts: Mapping[str, Tensor] = field(init=False, repr=False)
    digest: str = field(init=False)

    def __post_init__(self):
        if (type(self.prompt) is not Prompt or type(self.results) is not Results
                or self.results.schedule.digest != self.prompt.schedule.digest):
            raise InvalidIR("response does not implement this prompt")
        boundary = self.results.steps[self.prompt.durable_calls-1].after
        starts = self.prompt.schedule.layouts[0].starts
        for i, req in enumerate(self.prompt.requests):
            owner = boundary.lanes[i]
            if owner.key != req.key or owner.position != starts[i]+req.accept:
                raise InvalidIR("durable history does not match the accepted proposal prefix")
        data = _assemble(self.prompt.requests, self.results)
        object.__setattr__(self, "after", boundary)
        object.__setattr__(self, "contexts", MappingProxyType(data))
        object.__setattr__(self, "digest", identity(self.manifest()))

    def accepted(self):
        selected = {}
        for item in self.prompt.requests:
            if item.accept:
                data = self.contexts[item.key]
                spec = self.prompt.before.plan.spec
                t = TensorType((spec.heads, item.accept, spec.values), spec.dtype)
                raw = np.frombuffer(data.data, dtype=storage_dtype(spec.dtype)).reshape(data.type.shape)
                selected[item.key] = Tensor(t, raw[:, :item.accept].tobytes())
        return selected

    def trace(self, key, head, index):
        lane = self.after.index(key)
        n = self.prompt.requests[lane].active
        integer(index, "prompt row", 0, n-1)
        for step in self.results.steps:
            count = step.step.placement.loads[lane]
            if index < count:
                return step.trace(key, head, index)
            index -= count
        raise InvalidIR("missing prompt row")

    def manifest(self):
        return {
            "format": FORMAT, "prompt_sha256": self.prompt.digest, "results_sha256": self.results.digest,
            "after_sha256": self.after.digest, "contexts": {k: v.digest() for k, v in self.contexts.items()},
        }

    def describe(self):
        details = self.results.describe()
        return {
            **self.manifest(), "target": details["target"], "response_sha256": self.digest,
            "prompt": self.prompt.describe(), "after": self.after.describe(),
            "max_context_error": details["max_context_error"], "exact_steps": details["exact_steps"],
            "instructions": details.get("instructions"), "replayed_tiles": details.get("replayed_tiles"),
            "total_simx_max_cycles": details.get("total_simx_max_cycles"),
        }
