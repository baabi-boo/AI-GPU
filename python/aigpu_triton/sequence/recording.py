# SPDX-License-Identifier: Apache-2.0
"""Persistent chunk histories for segmented recurrences with explicit boundary derivatives."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from aigpu_cc import DType, Tensor, TensorType
from aigpu_cc.ir.types import integer

from ..contracts import ResourceError, require
from ..runtime import Native, Reference, Report
from ..signature import host_type
from .filter import Plan, Tape, _finite


@dataclass(frozen=True, slots=True)
class Retention:
    """Bound the logical bytes and chain length reachable from each live history."""

    max_bytes: int = 128 << 20
    max_chunks: int = 4096

    def __post_init__(self):
        integer(self.max_bytes, "retained tape byte budget", 1, 1 << 40)
        integer(self.max_chunks, "retained chunk budget", 1, 1 << 20)

    def check(self, size, chunks):
        if size > self.max_bytes:
            raise ResourceError(f"history needs {size} bytes, limit is {self.max_bytes}")
        if chunks > self.max_chunks:
            raise ResourceError(f"history needs {chunks} chunks, limit is {self.max_chunks}")


def _spec(value):
    return value.type if type(value) is Tensor else host_type(value)


def _require_series(values, tapes, role):
    require(type(values) in (tuple, list) and len(values) == len(tapes),
            f"{role} needs one array per chunk")
    for index, (value, tape) in enumerate(zip(values, tapes, strict=True)):
        require(_spec(value) == tape.plan.series, f"invalid {role} at chunk {index}")
    return tuple(values)


def _launches(launch, count):
    require(count > 0, "cannot differentiate an empty recording")
    if type(launch) in (tuple, list):
        require(len(launch) == count, "expected one launch per chunk")
        targets = tuple(launch)
    else:
        targets = (launch,)*count
    destinations = set()
    for target in targets:
        require(type(target) in (Reference, Native) and not target.writeback,
                "select Reference or SimX without in-place writeback")
        require(type(target) is type(targets[0]), "choose a single target backend for all chunks")
        if type(target) is Native and target.destination is not None:
            destination = Path(target.destination).resolve()
            require(destination not in destinations, "chunk launches need distinct capture destinations")
            destinations.add(destination)
    return targets


@dataclass(frozen=True, slots=True, eq=False)
class _Entry:
    start: int
    tape: Tape
    previous: _Entry | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class Update:
    """One launch report and the extended immutable history.

    Dropping the update and retaining only the recording releases the
    launch report, profile and any compiled module retained by the report.
    """

    report: Report
    recording: Recording

    @property
    def start(self):
        return self.recording._tail.start

    @property
    def tape(self):
        return self.recording._tail.tape

    @property
    def states(self):
        return self.tape.states

    @property
    def final(self):
        return self.recording.final


@dataclass(frozen=True, slots=True, init=False, eq=False)
class Recording:
    """Streamed execution with a separate state per batch and channel.

    The initial state fixes both dimensions. Every append consumes
    one positive-length chunk. Successful updates share their prefix
    by reference. Appending another chunk to the old version creates
    an independent branch from that exact state.
    """

    initial: Tensor
    final: Tensor
    steps: int
    chunks: int
    nbytes: int
    tile: int
    strategy: str
    retention: Retention
    _tail: _Entry | None = field(repr=False)

    def __init__(self, initial, *, tile: int, strategy="tree", retention=Retention()):
        spec = _spec(initial)
        require(type(retention) is Retention, "expected recurrence retention limits")
        require(len(spec.shape) == 2 and spec.dtype is DType.FP32, "initial state must be a FP32 matrix")
        batch, channels = spec.shape
        plan = Plan(batch, 1, channels, tile, strategy)
        require(spec == plan.edge, "initial state must have row-major layout")
        retention.check(spec.nbytes, 0)
        value = initial if type(initial) is Tensor else Tensor.from_array(initial, spec)
        _finite("initial", value)
        self._set(value, value, 0, 0, spec.nbytes, tile, strategy, retention, None)

    def _set(self, initial, final, steps, chunks, size, tile, strategy, retention, tail):
        require(not hasattr(self, "initial"), "history has already been initialized")
        object.__setattr__(self, "initial", initial)
        object.__setattr__(self, "final", final)
        object.__setattr__(self, "steps", steps)
        object.__setattr__(self, "chunks", chunks)
        object.__setattr__(self, "nbytes", size)
        object.__setattr__(self, "tile", tile)
        object.__setattr__(self, "strategy", strategy)
        object.__setattr__(self, "retention", retention)
        object.__setattr__(self, "_tail", tail)

    @property
    def edge(self) -> TensorType:
        return self.initial.type

    def plan(self, steps: int) -> Plan:
        """Check the next shape and total retention before taking any payload snapshot."""
        batch, channels = self.edge.shape
        candidate = Plan(batch, steps, channels, self.tile, self.strategy)
        self.retention.check(self.nbytes+candidate.tape_bytes, self.chunks+1)
        return candidate

    def append(self, scale, shift, resets, *, launch) -> Update:
        spec = _spec(scale)
        require(len(spec.shape) == 3, "scale needs batch, time and channel dimensions")
        plan = self.plan(spec.shape[1])
        require(spec == plan.series and _spec(shift) == plan.series and _spec(resets) == plan.resets,
                "chunk shape or dtype does not match the recurrence")
        result = plan.forward(scale, shift, self.final, resets, launch=launch)
        # The compiled kernel returns both the full stream and the
        # terminal. Check bitwise before reusing the latter as a carry.
        last = Tensor.from_array(result.states.array()[:, -1], self.edge)
        require(last == result.final, "terminal state differs from the last recorded step")
        tail = _Entry(self.steps, result.tape, self._tail)
        updated = object.__new__(Recording)
        updated._set(self.initial, result.final, self.steps+plan.steps, self.chunks+1,
                     self.nbytes+plan.tape_bytes, self.tile, self.strategy, self.retention, tail)
        return Update(result.report, updated)

    def detach(self):
        """Start a new recording at the terminal state, cutting derivative history."""
        return Recording(self.final, tile=self.tile, strategy=self.strategy, retention=self.retention)

    def after(self, steps: int) -> Tensor:
        """State after a global number of steps, including zero for the initial state."""
        count = integer(steps, "completed step count", 0, self.steps)
        if count == self.steps:
            return self.final
        if count == 0:
            return self.initial
        entry = self._tail
        while count < entry.start:
            entry = entry.previous
        if count == entry.start:
            return entry.tape.initial
        return Tensor.from_array(entry.tape.states.array()[:, count-entry.start-1], self.edge)

    @property
    def tapes(self) -> tuple[Tape, ...]:
        entry = self._tail
        parts = []
        while entry:
            parts.append(entry.tape)
            entry = entry.previous
        return tuple(reversed(parts))

    @property
    def boundaries(self) -> tuple[int, ...]:
        """Global half-open step offsets for all chunks."""
        offsets = [self.steps]
        entry = self._tail
        while entry:
            offsets.append(entry.start)
            entry = entry.previous
        return tuple(reversed(offsets))

    def jvp(self, delta_scale, delta_shift, delta_initial, *, launch):
        """Forward derivative sweep with a tangent state crossing every boundary."""
        targets = _launches(launch, self.chunks)
        tapes = self.tapes
        left = _require_series(delta_scale, tapes, "scale perturbations")
        right = _require_series(delta_shift, tapes, "shift perturbations")
        require(_spec(delta_initial) == self.edge, "invalid initial perturbation")
        carry = delta_initial
        result = []
        for tape, ds, db, target in zip(tapes, left, right, targets, strict=True):
            product = tape.jvp(ds, db, carry, launch=target)
            carry = product.final
            result.append(product)
        return tuple(result)

    def vjp(self, grad_states, grad_final=None, *, launch):
        """Reverse sweep, returning derivative products in original chunk order."""
        targets = _launches(launch, self.chunks)
        tapes = self.tapes
        adjoints = _require_series(grad_states, tapes, "state derivatives")
        require(grad_final is None or _spec(grad_final) == self.edge, "invalid terminal derivative")
        carry = grad_final
        result = []
        for i in range(self.chunks-1, -1, -1):
            product = tapes[i].vjp(adjoints[i], carry, launch=targets[i])
            carry = product.initial
            result.append(product)
        return tuple(reversed(result))

    def describe(self):
        return {
            "batch": self.edge.shape[0], "channels": self.edge.shape[1], "steps": self.steps,
            "chunks": self.chunks, "boundaries": self.boundaries,
            "tile": self.tile, "strategy": self.strategy, "retained_bytes": self.nbytes,
            "initial_sha256": self.initial.digest(), "terminal_sha256": self.final.digest(),
        }
