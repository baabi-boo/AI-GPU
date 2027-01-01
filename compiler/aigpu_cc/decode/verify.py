# SPDX-License-Identifier: Apache-2.0
"""Verify the slot lookup, unpadded attention and exact scheduled native outputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .. import kv, routing, rv64
from ..bundle import publish_new
from ..ir import InvalidIR, Tensor, TensorType
from ..ir.codec import encode_json
from ..kv.state import identity
from ..rv64 import repository
from ..training.state import bind
from .archive import collect, members, pin
from .projection import ROLES, unpack
from .state import Snapshot, _restore
from .step import Step


@dataclass(frozen=True, slots=True)
class Policy:
    """Bound the two independent oracles. Only context comparisons permit a numerical tolerance."""

    context: rv64.Tolerance = kv.DEFAULT_TOLERANCE
    selection: routing.Budget = routing.Budget()
    attention: kv.Budget = kv.Budget()

    def __post_init__(self):
        if type(self.context) is not rv64.Tolerance or self.context.equal_nan:
            raise InvalidIR("expected a finite-output comparison tolerance")
        if type(self.selection) is not routing.Budget or type(self.attention) is not kv.Budget:
            raise InvalidIR("expected explicit projection and attention budgets")

    def admit(self, plan, placement):
        budget = self.attention
        if (sum(placement.loads)*plan.spec.heads > budget.max_rows
                or placement.visible > budget.max_pairs
                or placement.visible*(plan.spec.width+plan.spec.values) > budget.max_products):
            raise InvalidIR("chronological validation exceeds the attention budget")


@dataclass(frozen=True, slots=True, init=False)
class Checked:
    """Only verified responses can advance an adapter-bound session."""

    step: Step = field(repr=False)
    policy: Policy
    selection_cost: routing.Cost
    projections: tuple[rv64.Comparison, ...]
    attention: kv.Checked = field(repr=False)
    after: Snapshot = field(repr=False)
    digest: str

    def __init__(self):
        raise InvalidIR("obtain a checked decoder result by validation, execution or replay")

    def lane(self, key, *, accepted_only=False):
        return self.attention.lane(self.after.index(key), accepted_only=accepted_only)

    def contexts(self, *, accepted_only=False):
        """Return named, unpadded tensors. Zero-length responses have no TensorIR representation."""
        layout = self.step.placement
        if type(accepted_only) is not bool:
            raise InvalidIR("expected boolean prefix selection")
        counts = layout.accepted if accepted_only else layout.loads
        spec = self.step.plan.spec
        values = self.attention.context.array()
        result = {}
        for i, lane in enumerate(self.after.lanes):
            n = counts[i]
            if n:
                t = TensorType((spec.heads, n, spec.values), spec.dtype)
                result[lane.key] = Tensor.from_array(values[i, :, :n], t)
        return result

    @property
    def device(self):
        return self.attention.device

    def trace(self, key, head, row):
        """Inspect one visible query from the original, independently selected projections."""
        return kv.trace(self.attention.step, self.after.index(key), head, row, budget=self.policy.attention)

    def describe(self):
        return {
            "target": "simx-rv64" if self.device else "reference", "step_sha256": self.step.digest,
            "turn": self.step.turn.describe(), "placement": self.step.placement.describe(),
            "predecessor_sha256": self.step.before.digest, "successor_sha256": self.after.digest,
            "policy": asdict(self.policy), "selection_cost": self.selection_cost.describe(),
            "projections": [c.describe() for c in self.projections],
            "attention": self.attention.describe(),
        }


@dataclass(frozen=True, slots=True)
class _Oracle:
    policy: Policy
    cost: routing.Cost
    attention: kv.Step
    expected: kv.Expected


def _reference(step, policy):
    if type(step) is not Step or type(policy) is not Policy:
        raise InvalidIR("expected a decoder step and numerical policy")
    plan = step.plan
    policy.admit(plan, step.placement)
    cost = routing.estimate(step.projection, budget=policy.selection)
    values = routing.oracle(step.projection, budget=policy.selection)
    features = unpack(plan.spec, plan.packing, plan.router.original, values)
    cmd = step.attention(features)
    return _Oracle(policy, cost, cmd, kv.oracle(cmd, budget=policy.attention))


def _complete(step, reference, outputs, device=None):
    graph = step.plan.graph
    data = bind(outputs, {k: graph.types[k] for k in graph.outputs}, "decoder response")
    selected = reference.attention.chunk.features
    projections = tuple(rv64.compare_tensor(k, selected[k], data[k]) for k in ROLES)
    if any(not c.passed for c in projections):
        raise rv64.Mismatch(projections)
    history = {k: data[k] for k in step.plan.spec.outputs}
    checked = kv.Checked(reference.attention, history, reference.expected, reference.policy.context, device)
    after = _restore(step.plan, checked.state, step.placement.lanes)
    result = object.__new__(Checked)
    object.__setattr__(result, "step", step)
    object.__setattr__(result, "policy", reference.policy)
    object.__setattr__(result, "selection_cost", reference.cost)
    object.__setattr__(result, "projections", projections)
    object.__setattr__(result, "attention", checked)
    object.__setattr__(result, "after", after)
    object.__setattr__(result, "digest", identity(result.describe()))
    return result


def validate(step, outputs, *, policy=Policy()):
    """Check externally supplied outputs without claiming native execution."""
    return _complete(step, _reference(step, policy), outputs)


def check(step, *, policy=Policy()):
    """Run the packed host graph against the independent per-slot and per-row traversals."""
    return _complete(step, _reference(step, policy), step.reference())


def _native(step, module, policy):
    if type(step) is not Step or type(module) is not rv64.Module or module.plan.source != step.plan.graph:
        raise InvalidIR("module does not implement this routed attention step")
    if sum(stage.flash is not None for stage in module.plan.stages) != 1:
        raise InvalidIR("decoder execution requires one online attention stage")
    reference = _reference(step, policy)
    inputs = step.inputs
    schedule = rv64.replay_flash(module.plan, inputs, limits=step.plan.limits)
    return reference, inputs, schedule


def _record(step, module, result, reference, schedule):
    comparisons = rv64.compare_flash(module.plan, schedule, result.outputs)
    online, = schedule.attention
    summary = rv64.Profile(module, result).describe()
    receipt = online.receipt
    device = kv.Device(
        module.digest(), result.digest(), receipt.tiles, receipt.scores, receipt.masked,
        receipt.empties, summary["simx_total_instructions"], summary["simx_max_final_cycles"],
        comparisons,
    )
    return _complete(step, reference, result.outputs, device)


def execute(step, module, session, directory, *, policy=Policy(), timeout_s=300):
    """Issue a real RV64 program and require the exact projected vectors and online schedule."""
    if type(session) is not rv64.Session:
        raise InvalidIR("use a native RV64 session")
    reference, inputs, schedule = _native(step, module, policy)
    root = repository.create(directory)
    result = session.run(module, inputs, root/"rv64", timeout_s=timeout_s)
    checked = _record(step, module, result, reference, schedule)
    publish_new(root/"turn.json", encode_json(checked.describe()))
    return checked


def replay(step, module, directory, *, expected_sha256, policy=Policy()):
    """Rebuild the routed launch inputs from the caller's specific cache predecessor."""
    root, meta = collect(directory, "turn.json", expected_sha256)
    members(root, ("turn.json", "rv64"))
    if type(step) is not Step or step.digest != meta.get("step_sha256"):
        raise InvalidIR("run belongs to another request or cache predecessor")
    online = meta.get("attention")
    if type(online) is not dict or type(online.get("native")) is not dict:
        raise InvalidIR("missing native attention record")
    digest = pin(online["native"].get("run_sha256"), "underlying RV64 run")
    reference, inputs, schedule = _native(step, module, policy)
    result = rv64.read_run(module, inputs, root/"rv64", expected_sha256=digest)
    checked = _record(step, module, result, reference, schedule)
    if checked.digest != expected_sha256:
        raise InvalidIR("decoder replay differs from recorded comparisons")
    return checked
