# SPDX-License-Identifier: Apache-2.0
"""Re-execute individual requests without any other clients' KV payloads or proposed tokens."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace

import numpy as np

from .. import routing, rv64
from ..ir import InvalidIR, Tensor, TensorType
from ..ir.tensor import storage_dtype
from ..ir.types import check_name
from ..kv.state import identity
from .projection import ROLES
from .prompt import Completion
from .request import Turn, place
from .schedule import Limits, Results
from .step import Step, _project
from .verify import Checked, check, validate


@dataclass(frozen=True, slots=True)
class Witness:
    """A singleton replay has its own exact owner, projected features and scored contexts."""

    turn: int
    lane: int
    key: str
    action: str
    adapter: str
    bank_sha256: str
    position: int
    scored: int
    accepted: int
    predecessor: str | None
    isolated_step_sha256: str
    isolated_state_sha256: str
    projection_sha256: tuple[str, str, str]
    context_sha256: str


@dataclass(frozen=True, slots=True)
class Audit:
    """Behavioral evidence for explicitly selected requests in a specific verified run."""

    result_sha256: str
    module_sha256: str | None
    graph_work: int
    selection_work: int
    visible_scores: int
    witnesses: tuple[Witness, ...] = field(repr=False)

    @property
    def digest(self):
        return identity(self.describe())

    def for_key(self, key):
        check_name(key, "audited sequence")
        selected = tuple(w for w in self.witnesses if w.key == key)
        if not selected:
            raise InvalidIR(f"no isolation witness for {key!r}")
        return selected

    def describe(self):
        return {
            "reference": "scheduled-replay" if self.module_sha256 else "host",
            "result_sha256": self.result_sha256, "module_sha256": self.module_sha256,
            "isolated_invocations": len(self.witnesses), "graph_work": self.graph_work,
            "selection_work": self.selection_work, "visible_scores": self.visible_scores,
            "queries": sum(w.scored for w in self.witnesses),
            "accepted": sum(w.accepted for w in self.witnesses),
            "forks": sum(w.action == "fork" for w in self.witnesses),
            "resets": sum(w.action == "reset" for w in self.witnesses),
            "witnesses": [asdict(w) for w in self.witnesses],
        }


def _select(steps, keys, limits):
    chosen = None
    if keys is not None:
        if type(keys) not in (list, tuple) or not 0 < len(keys) <= limits.max_turns:
            raise InvalidIR("provide a bounded list of audited sequence names")
        chosen = {check_name(k, "audited sequence") for k in keys}
        if len(chosen) != len(keys):
            raise InvalidIR("repeated sequence in audit selection")
    plan = steps[0].step.plan
    names = set()
    selected = []
    for i, response in enumerate(steps):
        for lane, req in enumerate(response.step.turn.requests):
            if chosen is None or req.key in chosen:
                limits.admit(plan, len(selected)+1)
                selected.append((i, lane))
                names.add(req.key)
    if chosen is not None and names != chosen:
        raise InvalidIR(f"missing sequence(s) in audited run: {sorted(chosen-names)}")
    return selected


def _singleton(response, lane):
    step = response.step
    request = step.turn.requests[lane]
    parent = request.key
    retire = ()
    if request.action in ("start", "reset"):
        # A reset must also agree with a fresh sequence that never held
        # any token from its old adapter, even when the slot name is reused.
        parent = None
        request = replace(request, action="start")
    elif request.action == "fork":
        parent = request.parent
        retire = (parent,)
    return parent, Turn(step.turn.model, (request,), retire)


def _preflight(steps, selected, limits):
    work = scores = 0
    for i, lane in selected:
        response = steps[i]
        step = response.step
        plan = step.plan
        parent, turn = _singleton(response, lane)
        old = () if parent is None else (step.before.lane(parent),)
        placement = place(plan, old, turn)
        response.policy.admit(plan, placement)
        scores += placement.visible
        if scores > limits.max_visible_scores:
            raise InvalidIR("isolation replay exceeds the visible score budget")
        req = _project(plan, turn, placement)
        work += routing.estimate(req, budget=response.policy.selection).work
        if work > limits.max_selection_work:
            raise InvalidIR("isolation replay exceeds the independent projection budget")
    return work, scores


def _row(tensor, lane):
    """Byte-preserving conversion to a single logical head matrix, including padded queries."""
    t = tensor.type
    source = np.frombuffer(tensor.data, dtype=storage_dtype(t.dtype))
    data = source.reshape(t.physical_shape).transpose(t.storage_order)
    return Tensor(TensorType(t.shape[1:], t.dtype), data[lane].tobytes())


def _require_equal(name, packed, lane, single):
    expected = _row(single, 0)
    observed = _row(packed, lane)
    if expected != observed:
        raise rv64.Mismatch((rv64.compare_tensor(name, expected, observed),))
    return expected.digest()


def _witness(response, module, i, lane):
    step = response.step
    req = step.turn.requests[lane]
    parent, turn = _singleton(response, lane)
    start = step.plan.empty() if parent is None else step.before.retain((parent,))
    single = Step(start, turn)
    if module is None:
        result = check(single, policy=response.policy)
    else:
        replay = rv64.replay_flash(module.plan, single.inputs, limits=step.plan.limits)
        result = validate(single, replay.outputs, policy=response.policy)
    # Checked responses already established byte equality of all three
    # unrotated planes against their respective independent projections.
    actual = response.attention.step.chunk.features
    isolated = result.attention.step.chunk.features
    hashes = tuple(_require_equal(k, actual[k], lane, isolated[k]) for k in ROLES)
    context = _require_equal("context", response.attention.context, lane, result.attention.context)
    if response.after.retain((req.key,)).digest != result.after.digest:
        raise InvalidIR(f"turn {i}: isolated KV history differs for {req.key!r}")
    return Witness(
        i, lane, req.key, req.action, req.adapter, result.after.lane(req.key).bank_sha256,
        single.placement.starts[0], req.active, req.accept, parent, single.digest, result.after.digest,
        hashes, context,
    )


def audit(result, *, module=None, keys=None, limits=Limits()):
    """Check for dependence on unrelated lanes. No native execution is claimed by this test.

    Repeat every selected turn from the recorded predecessor restricted to the
    sole allowed parent. A native run requires the same module for schedule
    replay. Unscheduled host results are compared with the host graph.
    The test is byte-exact, including context despite the numerical reference
    tolerance, because the operation order within each selected row is fixed.
    """
    if type(limits) is not Limits:
        raise InvalidIR("supply decoder replay limits")
    if type(result) is Checked:
        steps = (result,)
    elif type(result) is Results:
        steps = result.steps
    elif type(result) is Completion:
        steps = result.results.steps
    else:
        raise InvalidIR("expected a checked decoder step, chain or prompt")
    native = steps[0].device
    if native is None:
        if module is not None:
            raise InvalidIR("host isolation does not use a module")
    elif type(module) is not rv64.Module or module.digest() != native.module_sha256:
        raise InvalidIR("isolation requires the original scheduled module")
    selected = _select(steps, keys, limits)
    work, scores = _preflight(steps, selected, limits)
    witnesses = tuple(_witness(steps[i], module, i, lane) for i, lane in selected)
    return Audit(result.digest, None if native is None else native.module_sha256,
                 steps[0].step.plan.work*len(selected), work, scores, witnesses)
