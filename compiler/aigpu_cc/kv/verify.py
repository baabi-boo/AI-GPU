# SPDX-License-Identifier: Apache-2.0
"""Validate returned state transitions, scheduled precision and independent stream semantics."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from .. import rv64
from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..training.state import bind
from .oracle import Budget, Expected, oracle
from .plan import Step
from .state import State, _finite


DEFAULT_TOLERANCE = rv64.Tolerance(rtol=1.e-5, atol=1.e-6)


def _validate(step, tolerance, budget):
    if type(tolerance) is not rv64.Tolerance or tolerance.equal_nan:
        raise InvalidIR("a finite context tolerance is required")
    if type(budget) is not Budget:
        raise InvalidIR("expected a stream oracle budget")
    budget.check(step)


def _module(step, module):
    if type(module) is not rv64.Module or module.plan.source != step.plan.graph:
        raise InvalidIR("native module does not implement this stream layout")
    if sum(stage.flash is not None for stage in module.plan.stages) != 1:
        raise InvalidIR("stream execution needs one online attention stage")


def _require(checks):
    if not all(item.passed for item in checks):
        raise rv64.Mismatch(checks)


@dataclass(frozen=True, slots=True)
class Device:
    module_sha256: str
    run_sha256: str
    tiles: int
    scores: int
    masked: int
    empty_rows: int
    instructions: int
    cycles: int
    schedule: tuple[rv64.Comparison, ...]

    def describe(self):
        return {**asdict(self), "schedule": [c.describe() for c in self.schedule]}


@dataclass(frozen=True, slots=True, init=False)
class Checked:
    """A successor is available only after cache bytes and both numerical contracts pass."""

    step: Step = field(repr=False)
    state: State = field(repr=False)
    context: Tensor = field(repr=False)
    tolerance: rv64.Tolerance
    comparisons: tuple[rv64.Comparison, ...]
    device: Device | None

    def __init__(self, step, outputs, reference, tolerance, device=None):
        if (type(step) is not Step or type(reference) is not Expected or type(tolerance) is not rv64.Tolerance
                or tolerance.equal_nan or device is not None and type(device) is not Device):
            raise InvalidIR("expected invocation, oracle results and comparison settings")
        data = bind(outputs, step.spec.outputs, "stream result")
        expected = reference.outputs
        _finite("expected context", reference.context)
        _finite("returned context", data["context"])
        # Context tolerances never relax the exact cache contract, nor
        # permit inactive rows to contain leaked values from another lane.
        context = data["context"].array()
        for i, count in enumerate(step.chunk.active):
            if np.any(context[i, :, count:] != 0):
                raise InvalidIR("inactive queries must have zero context")
        checks = tuple(rv64.compare_tensor(k, expected[k], v,
                                           tolerance if k == "context" else rv64.Tolerance())
                       for k, v in data.items())
        _require(checks)
        if device is not None:
            _require(device.schedule)
        cache = step.transition(data)
        if cache.digest != reference.state.digest:
            raise InvalidIR("cache identity differs from the independent chronological reference")
        object.__setattr__(self, "step", step)
        object.__setattr__(self, "state", cache)
        object.__setattr__(self, "context", data["context"])
        object.__setattr__(self, "tolerance", tolerance)
        object.__setattr__(self, "comparisons", checks)
        object.__setattr__(self, "device", device)

    def lane(self, index, *, accepted_only=False):
        i = integer(index, "result lane", 0, self.step.spec.batch-1)
        if type(accepted_only) is not bool:
            raise InvalidIR("accepted_only must be boolean")
        count = self.step.chunk.accept[i] if accepted_only else self.step.chunk.active[i]
        return self.context.array()[i, :, :count]

    @property
    def exact(self):
        return all(item.exact for item in self.comparisons)

    def describe(self):
        return {
            "target": "simx-rv64" if self.device else "reference",
            "step": self.step.describe(), "state": self.state.describe(),
            "successor_sha256": self.state.digest, "context_sha256": self.context.digest(),
            "tolerance": asdict(self.tolerance), "oracle_exact": self.exact,
            "comparisons": [c.describe() for c in self.comparisons],
            "native": self.device.describe() if self.device else None,
        }


def validate(step, outputs, *, tolerance=DEFAULT_TOLERANCE, budget=Budget()):
    """Validate a supplied response using the unpadded interpreter."""
    _validate(step, tolerance, budget)
    return Checked(step, outputs, oracle(step, budget=budget), tolerance)


def check(step, *, tolerance=DEFAULT_TOLERANCE, budget=Budget()):
    """Evaluate the packed TensorIR graph and compare with the independent traversal."""
    _validate(step, tolerance, budget)
    expected = oracle(step, budget=budget)
    return Checked(step, step.reference(), expected, tolerance)


def _finish(step, module, result, schedule, expected, tolerance):
    checks = rv64.compare_flash(module.plan, schedule, result.outputs, tolerance=rv64.Tolerance())
    attention, = schedule.attention
    receipt = attention.receipt
    record = rv64.Profile(module, result).describe()
    device = Device(
        module.digest(), result.digest(), receipt.tiles, receipt.scores, receipt.masked,
        receipt.empties, record["simx_total_instructions"], record["simx_max_final_cycles"], checks,
    )
    return Checked(step, result.outputs, expected, tolerance, device)


def execute(step, module, session, directory, *, tolerance=DEFAULT_TOLERANCE, budget=Budget(),
            timeout_s=300):
    """Run one append and prefix commit on SimX, requiring exact online arithmetic replay."""
    _validate(step, tolerance, budget)
    _module(step, module)
    if type(session) is not rv64.Session:
        raise InvalidIR("expected an open RV64 session")
    inputs = step.inputs
    expected = oracle(step, budget=budget)
    schedule = rv64.replay_flash(module.plan, inputs, limits=step.plan.limits)
    result = session.run(module, inputs, directory, timeout_s=timeout_s)
    return _finish(step, module, result, schedule, expected, tolerance)


def replay(step, module, directory, *, expected_sha256, tolerance=DEFAULT_TOLERANCE, budget=Budget()):
    """Check an existing device archive without issuing new launches."""
    _validate(step, tolerance, budget)
    _module(step, module)
    if type(expected_sha256) is not str:
        raise InvalidIR("a native archive digest is required")
    inputs = step.inputs
    result = rv64.read_run(module, inputs, directory, expected_sha256=expected_sha256)
    expected = oracle(step, budget=budget)
    schedule = rv64.replay_flash(module.plan, inputs, limits=step.plan.limits)
    return _finish(step, module, result, schedule, expected, tolerance)
