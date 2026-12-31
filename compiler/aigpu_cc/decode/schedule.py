# SPDX-License-Identifier: Apache-2.0
"""Preflight and reproduce a sequence of dependent native calls across adapter changes."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .. import routing, rv64
from ..bundle import publish_new
from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..ir.types import integer
from ..kv.state import identity
from ..rv64 import repository
from .archive import collect, members
from .request import Placement, Turn, place
from .state import Snapshot
from .step import Step, _project
from .verify import Checked, Policy, check, execute, replay


FORMAT = "aigpu.decode.run.v1"
MANIFEST = "decoder.json"


@dataclass(frozen=True, slots=True)
class Limits:
    """Admission for complete schedules. Transfer volume charges every table on every invocation."""

    max_turns: int = 1024
    max_lanes: int = 262144
    max_transfer_bytes: int = 512 << 20
    max_work: int = 2_000_000_000
    max_selection_work: int = 2_000_000_000
    max_visible_scores: int = 100_000_000

    def __post_init__(self):
        integer(self.max_turns, "turn limit", 1, 65536)
        for name in self.__slots__[1:]:
            integer(getattr(self, name), name, 1, (1 << 63)-1)

    def admit(self, plan, calls):
        integer(calls, "decoder calls", 1, self.max_turns)
        if calls*plan.spec.batch > self.max_lanes:
            raise InvalidIR("schedule exceeds the padded lane budget")
        if calls*plan.io_bytes > self.max_transfer_bytes:
            raise InvalidIR("schedule exceeds the transfer byte budget")
        if calls*plan.work > self.max_work:
            raise InvalidIR("schedule exceeds the graph work budget")


@dataclass(frozen=True, slots=True)
class Cost:
    calls: int
    loads: int
    accepted: int
    padded_tokens: int
    evictions: int
    visible_scores: int
    graph_work: int
    selection_work: int
    selection_evaluations: int
    input_bytes: int
    output_bytes: int

    def describe(self):
        return asdict(self)


def _admit(initial, turns, policy, limits):
    plan = initial.plan
    limits.admit(plan, len(turns))
    layouts = []
    old = initial.lanes
    total = queries = accepted = evictions = 0
    for turn in turns:
        layout = place(plan, old, turn)
        policy.admit(plan, layout)
        layouts.append(layout)
        old = layout.lanes
        queries += sum(layout.loads)
        accepted += sum(layout.accepted)
        evictions += layout.evictions
        total += layout.visible
        if total > limits.max_visible_scores:
            raise InvalidIR("schedule exceeds the visible score budget")
    # Run only after all sequence transitions passed. No cache data is
    # copied and no projection is evaluated during this admission pass.
    evaluations = work = 0
    for layout, turn in zip(layouts, turns, strict=True):
        req = _project(plan, turn, layout)
        cost = routing.estimate(req, budget=policy.selection)
        evaluations += cost.evaluations
        work += cost.work
        if work > limits.max_selection_work:
            raise InvalidIR("schedule exceeds the independent projection work budget")
    n = len(turns)
    cost = Cost(n, queries, accepted, n*plan.spec.batch*plan.spec.chunk-queries,
                evictions, total, plan.work*n, work, evaluations, plan.input_bytes*n, plan.output_bytes*n)
    return tuple(layouts), cost


@dataclass(frozen=True, slots=True)
class Schedule:
    """A fixed graph and validated chain of sequence edits, model selections and proposed tokens."""

    initial: Snapshot = field(repr=False)
    turns: tuple[Turn, ...] = field(repr=False)
    policy: Policy = Policy()
    limits: Limits = Limits()
    layouts: tuple[Placement, ...] = field(init=False, repr=False)
    cost: Cost = field(init=False)
    digest: str = field(init=False)

    def __post_init__(self):
        if (type(self.initial) is not Snapshot or type(self.turns) not in (tuple, list)
                or type(self.policy) is not Policy or type(self.limits) is not Limits):
            raise InvalidIR("expected an initial decoder state, turn sequence, policy and limits")
        self.limits.admit(self.initial.plan, len(self.turns))
        turns = tuple(self.turns)
        layouts, cost = _admit(self.initial, turns, self.policy, self.limits)
        object.__setattr__(self, "turns", turns)
        object.__setattr__(self, "layouts", layouts)
        object.__setattr__(self, "cost", cost)
        object.__setattr__(self, "digest", identity(self.describe()))

    @property
    def plan(self):
        return self.initial.plan

    def describe(self):
        return {
            "plan_sha256": self.plan.digest, "initial_sha256": self.initial.digest,
            "turns": [t.digest for t in self.turns], "cost": self.cost.describe(),
            "policy": asdict(self.policy), "limits": asdict(self.limits),
        }

    def _run(self, invoke):
        state = self.initial
        results = []
        for i, (layout, turn) in enumerate(zip(self.layouts, self.turns, strict=True)):
            step = Step(state, turn)
            if step.placement != layout:
                raise InvalidIR(f"turn {i}: actual history differs from placement")
            response = invoke(i, step)
            results.append(response)
            state = response.after
        return Results(self, tuple(results))

    def verify(self):
        """Evaluate packed TensorIR on the host and check each step against the two oracles."""
        return self._run(lambda i, step: check(step, policy=self.policy))

    def run(self, module, session, directory, *, timeout_s=300):
        if (type(session) is not rv64.Session or type(module) is not rv64.Module
                or module.plan.source != self.plan.graph):
            raise InvalidIR("native decoder execution requires a matching module and session")
        root = repository.create(directory)

        def launch(i, step):
            return execute(step, module, session, root/f"turn-{i}", policy=self.policy, timeout_s=timeout_s)
        results = self._run(launch)
        publish_new(root/MANIFEST, encode_json(results.manifest()))
        return results

    def replay(self, module, directory, *, expected_sha256):
        """Require identical ownership, model revisions, numerical policy and checked responses."""
        root, meta = collect(directory, MANIFEST, expected_sha256)
        if (meta.get("format") != FORMAT or meta.get("schedule_sha256") != self.digest
                or type(module) is not rv64.Module or module.digest() != meta.get("module_sha256")):
            raise InvalidIR("decoder evidence belongs to a different schedule or module")
        pins = meta.get("responses")
        if type(pins) is not list or len(pins) != len(self.turns):
            raise InvalidIR("incomplete decoder replay chain")
        members(root, (MANIFEST, *(f"turn-{i}" for i in range(len(pins)))))

        def verify(i, step):
            return replay(step, module, root/f"turn-{i}", expected_sha256=pins[i], policy=self.policy)
        results = self._run(verify)
        if results.digest != expected_sha256:
            raise InvalidIR("decoder replay differs from the original manifest")
        return results


@dataclass(frozen=True, slots=True)
class Results:
    schedule: Schedule = field(repr=False)
    steps: tuple[Checked, ...] = field(repr=False)
    module_sha256: str | None = field(init=False)
    digest: str = field(init=False)

    def __post_init__(self):
        if (type(self.schedule) is not Schedule or type(self.steps) is not tuple
                or len(self.steps) != len(self.schedule.turns) or any(type(s) is not Checked for s in self.steps)):
            raise InvalidIR("supply a verified decoder response per turn")
        initial = self.steps[0].device
        module = initial.module_sha256 if initial else None
        previous = self.schedule.initial
        for i, (turn, result) in enumerate(zip(self.schedule.turns, self.steps, strict=True)):
            image = result.device.module_sha256 if result.device else None
            if image != module or self.schedule.policy != result.policy:
                raise InvalidIR("inconsistent execution or comparison settings")
            if result.step.before.digest != previous.digest or result.step.turn.digest != turn.digest:
                raise InvalidIR(f"turn {i}: response does not continue this sequence")
            previous = result.after
        object.__setattr__(self, "module_sha256", module)
        object.__setattr__(self, "digest", identity(self.manifest()))

    @property
    def final(self):
        return self.steps[-1].after

    def manifest(self):
        return {
            "format": FORMAT, "schedule_sha256": self.schedule.digest,
            "module_sha256": self.module_sha256, "final_sha256": self.final.digest,
            "responses": [item.digest for item in self.steps],
        }

    def describe(self):
        result = {
            "target": "reference" if self.module_sha256 is None else "simx-rv64",
            "result_sha256": self.digest, "schedule": self.schedule.describe(),
            "final": self.final.describe(), "module_sha256": self.module_sha256,
            "max_context_error": max(c.max_absolute_finite for item in self.steps
                                     for c in item.attention.comparisons if c.name == "context"),
            "exact_steps": sum(item.attention.exact for item in self.steps),
        }
        if self.module_sha256 is not None:
            result.update(
                replayed_tiles=sum(s.device.tiles for s in self.steps),
                replayed_masked=sum(s.device.masked for s in self.steps),
                instructions=sum(s.device.instructions for s in self.steps),
                total_simx_max_cycles=sum(s.device.cycles for s in self.steps),
            )
        return result
