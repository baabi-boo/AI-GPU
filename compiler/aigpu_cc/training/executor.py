# SPDX-License-Identifier: Apache-2.0
"""Explicit training executors and optimistic publication of complete state transitions."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from threading import Lock

from ..ir import InvalidIR
from ..ir.codec import encode_json
from ..ir.types import integer
from ..reference import Limits
from .program import Attempt, Program, Step
from .state import State


def _identity(attempt):
    ports = {name: value.digest() for name, value in attempt.feed.items()}
    return hashlib.sha256(encode_json(ports)).hexdigest()


@dataclass(frozen=True, slots=True)
class Observation:
    step: Step
    inputs_sha256: str
    target: str
    module_sha256: str | None = None
    result_sha256: str | None = None
    launches: int = 0
    instructions: int = 0
    final_cycles: int = 0
    checked: bool = False
    max_error: float | None = None

    def describe(self):
        return {
            "transition": self.step.describe(), "inputs_sha256": self.inputs_sha256,
            "target": self.target, "module_sha256": self.module_sha256,
            "result_sha256": self.result_sha256, "launches": self.launches,
            "instructions": self.instructions, "final_cycles": self.final_cycles,
            "reference_compared": self.checked, "max_absolute_finite": self.max_error,
        }


@dataclass(frozen=True, slots=True)
class Reference:
    """Run the generated program in the TensorIR reference interpreter."""

    limits: Limits = Limits()

    def __post_init__(self):
        if type(self.limits) is not Limits:
            raise InvalidIR("expected reference execution limits")

    def execute(self, attempt: Attempt, directory=None):
        if type(attempt) is not Attempt:
            raise InvalidIR("expected a prepared training attempt")
        if directory is not None:
            raise InvalidIR("a device run directory requires the native executor")
        return Observation(attempt.run(limits=self.limits), _identity(attempt), "reference")


def _match(attempt, module):
    from ..rv64 import Module
    if type(attempt) is not Attempt or type(module) is not Module:
        raise InvalidIR("expected an attempt and an RV64 module")
    if module.plan.source != attempt.program.graph:
        raise InvalidIR("RV64 module differs from generated training graph")


def _result(attempt, module, result, tolerance, limits):
    from ..rv64 import Profile, compare_graph
    error = None
    if tolerance is not None:
        verdicts = compare_graph(attempt.program.graph, attempt.feed, result.outputs,
                                 tolerance=tolerance, limits=limits)
        error = max(c.max_absolute_finite for c in verdicts)
    step = attempt.complete(result.outputs)
    metrics = Profile(module, result).describe()
    return Observation(step, _identity(attempt), "simx-rv64", module.digest(), result.digest(),
                       len(module.plan.stages), metrics["simx_total_instructions"],
                       metrics["simx_max_final_cycles"], tolerance is not None, error)


class Native:
    """Use an existing live SimX session. Device errors are always propagated."""

    def __init__(self, module, session, *, timeout_s=300, compare=None, limits=Limits()):
        from ..rv64 import Module, Session, Tolerance
        if type(module) is not Module or not isinstance(session, Session):
            raise InvalidIR("expected a compiled RV64 module and session")
        if compare is not None and type(compare) is not Tolerance or type(limits) is not Limits:
            raise InvalidIR("expected comparison tolerances and reference limits")
        self.module = module
        self.session = session
        self.timeout_s = integer(timeout_s, "training launch timeout", 1, 86400)
        self.tolerance = compare
        self.limits = limits

    def execute(self, attempt: Attempt, directory=None):
        _match(attempt, self.module)
        output = self.session.run(self.module, attempt.feed, directory, timeout_s=self.timeout_s)
        return _result(attempt, self.module, output, self.tolerance, self.limits)

    @staticmethod
    def inspect(attempt, module, directory, *, expected_sha256, compare=None, limits=Limits()):
        """Load the recorded readback and reconstruct a checked step without opening a device."""
        from ..rv64.result import read_run
        _match(attempt, module)
        if type(expected_sha256) is not str or len(expected_sha256) != 64:
            raise InvalidIR("offline replay requires the recorded launch digest")
        output = read_run(module, attempt.feed, directory, expected_sha256=expected_sha256)
        return _result(attempt, module, output, compare, limits)


class StaleState(RuntimeError):
    """Another training call published a successor to this snapshot."""


class Trainer:
    """Serialize publication while keeping compilation and compute outside the lock."""

    def __init__(self, program: Program, state: State):
        if type(program) is not Program or type(state) is not State or program.digest != state.program_sha256:
            raise InvalidIR("expected a training program and matching state")
        self._program = program
        self._state = state
        self._lock = Lock()

    @property
    def state(self):
        with self._lock:
            return self._state

    @property
    def program(self):
        return self._program

    def begin(self, batch):
        return self.program.prepare(self.state, batch)

    def _publish(self, attempt, step):
        with self._lock:
            if self._state is not attempt.before:
                raise StaleState("training state advanced before publication")
            self._state = step.state
        return step

    def commit(self, attempt, outputs):
        """Complete a launch driven externally, including all state invariants."""
        if type(attempt) is not Attempt or attempt.program is not self.program:
            raise InvalidIR("training attempt belongs to another program")
        return self._publish(attempt, attempt.complete(outputs))

    def train(self, batch, executor, *, directory=None):
        if type(executor) not in (Native, Reference):
            raise InvalidIR("select the native or reference executor")
        attempt = self.begin(batch)
        observed = executor.execute(attempt, directory)
        self._publish(attempt, observed.step)
        return observed

    def __copy__(self):
        raise TypeError("create a separate trainer from an explicit immutable state")

    def __deepcopy__(self, memo):
        raise TypeError("create a separate trainer from an explicit immutable state")
