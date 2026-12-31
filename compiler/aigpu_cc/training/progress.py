# SPDX-License-Identifier: Apache-2.0
"""Scalar diagnostics on completed accumulation windows."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import sys

from ..ir import InvalidIR
from ..ir.types import integer
from .clock import Action
from .config import MAX_STEPS


def _mean(xs):
    return math.fsum(xs)/len(xs) if xs else None


@dataclass(frozen=True, slots=True)
class Window:
    """One accepted optimizer update. A prefix outside this run has unknown losses."""

    step: int
    end_attempt: int
    loss: float | None
    norm: float
    clipped: bool
    scale: float

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Progress:
    """Updates and non-overlapping window means for one uninterrupted training segment."""

    attempts: int
    skipped: int
    discarded: int
    pending: int
    windows: tuple[Window, ...]
    launches: int
    instructions: int
    peak_final_cycles: int
    maximum_absolute_error: float | None

    @property
    def updates(self):
        return len(self.windows)

    @property
    def losses(self):
        return tuple(w.loss for w in self.windows if w.loss is not None)

    @property
    def norms(self):
        return tuple(w.norm for w in self.windows)

    @property
    def best(self):
        return min((w for w in self.windows if w.loss is not None), key=lambda w: w.loss, default=None)

    @property
    def loss_drop(self):
        losses = self.losses
        return losses[0]-losses[-1] if len(losses) >= 2 else None

    def describe(self):
        losses = self.losses
        best = self.best
        return {
            "attempts": self.attempts, "updates": self.updates, "skipped": self.skipped,
            "discarded_microbatches": self.discarded, "pending": self.pending,
            "complete_windows": len(losses),
            "first_mean_loss": losses[0] if losses else None,
            "last_mean_loss": losses[-1] if losses else None,
            "best_mean_loss": best.loss if best else None, "best_step": best.step if best else None,
            "mean_loss_drop": self.loss_drop, "mean_gradient_norm": _mean(self.norms),
            "peak_gradient_norm": max(self.norms, default=None),
            "clipped_updates": sum(w.clipped for w in self.windows),
            "launches": self.launches, "sum_instructions": self.instructions,
            "peak_final_cycles": self.peak_final_cycles,
            "maximum_absolute_finite_error": self.maximum_absolute_error,
        }


class Collector:
    """Keep counters and scalar summaries without retaining activations or optimizer states."""

    def __init__(self, clock):
        self.initial = self.clock = clock
        self.losses = []
        self.complete = not bool(clock.pending)
        self.windows = []
        self.discarded = 0
        self.launches = self.instructions = self.cycles = 0
        self.maximum = None

    def add(self, observation):
        step = observation.step
        before, self.clock = self.clock, step.state.clock
        self.launches += observation.launches
        self.instructions += observation.instructions
        self.cycles = max(self.cycles, observation.final_cycles)
        if observation.max_error is not None:
            self.maximum = max(self.maximum or 0., observation.max_error)
        if step.action is Action.SKIPPED:
            # This count includes the discarded prefix from a checkpoint,
            # just as the pending count includes any still-live prefix.
            self.discarded += 1+before.pending
        else:
            self.losses.append(step.loss)
            if step.action is Action.ACCUMULATED:
                return
            self.windows.append(Window(
                self.clock.steps, self.clock.attempts, _mean(self.losses) if self.complete else None,
                step.norm, step.clipped, step.scale,
            ))
        self.losses.clear()
        self.complete = True

    def finish(self):
        return Progress(self.clock.attempts-self.initial.attempts, self.clock.skipped-self.initial.skipped,
                        self.discarded, self.clock.pending, tuple(self.windows), self.launches,
                        self.instructions, self.cycles, self.maximum)


def _threshold(x, label, minimum=-sys.float_info.max):
    if x is not None and (type(x) not in (int, float) or not minimum <= x <= sys.float_info.max):
        raise InvalidIR(f"invalid threshold for {label}")


@dataclass(frozen=True, slots=True)
class Verdict:
    violations: tuple[str, ...]

    @property
    def passed(self):
        return not self.violations

    def require(self):
        if self.violations:
            raise ArithmeticError(", ".join(self.violations))
        return self

    def describe(self):
        return {"passed": self.passed, "violations": list(self.violations)}


@dataclass(frozen=True, slots=True)
class Criteria:
    """Optional evidence gates. An unavailable measurement cannot satisfy a bound."""

    min_updates: int = 1
    max_skips: int | None = None
    max_gradient_norm: float | None = None
    min_loss_drop: float | None = None
    max_last_loss: float | None = None
    max_absolute_error: float | None = None
    require_boundary: bool = False

    def __post_init__(self):
        integer(self.min_updates, "minimum updates", 0, MAX_STEPS)
        if self.max_skips is not None:
            integer(self.max_skips, "maximum skipped windows", 0, MAX_STEPS)
        _threshold(self.max_gradient_norm, "gradient norm", 0.)
        _threshold(self.min_loss_drop, "mean loss decrease")
        _threshold(self.max_last_loss, "final mean loss")
        _threshold(self.max_absolute_error, "absolute error", 0.)
        if type(self.require_boundary) is not bool:
            raise InvalidIR("boundary requirement must be boolean")

    def check(self, progress: Progress):
        if type(progress) is not Progress:
            raise InvalidIR("expected a training progress summary")
        report = progress.describe()
        failures = []

        def limit(field, value, *, lower=False):
            if value is None:
                return
            actual = report[field]
            if actual is None:
                failures.append(f"{field} unavailable")
            elif lower and actual < value:
                failures.append(f"{field}={actual} below {value}")
            elif not lower and actual > value:
                failures.append(f"{field}={actual} above {value}")

        limit("updates", self.min_updates, lower=True)
        limit("skipped", self.max_skips)
        limit("peak_gradient_norm", self.max_gradient_norm)
        limit("mean_loss_drop", self.min_loss_drop, lower=True)
        limit("last_mean_loss", self.max_last_loss)
        limit("maximum_absolute_finite_error", self.max_absolute_error)
        if self.require_boundary and progress.pending:
            failures.append("unfinished gradient window")
        return Verdict(tuple(failures))
