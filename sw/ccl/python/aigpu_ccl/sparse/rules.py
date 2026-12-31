# SPDX-License-Identifier: Apache-2.0
"""Sparse update policy independent of rank count, ownership and table precision."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from ..training.rules import AdamW, Lion, SGD, Schedule, real


@dataclass(frozen=True, slots=True)
class AdaGrad:
    """Squared-gradient accumulator with a choice of row or coordinate statistics.

    In row mode the increment is the mean squared gradient over
    coordinates *after* reducing repetitions and clipping globally.
    """

    rowwise: bool = True
    initial: float = 0.0
    epsilon: float = 1e-10

    def __post_init__(self):
        if type(self.rowwise) is not bool:
            raise TypeError("rowwise must be bool")
        initial = real(self.initial, "initial accumulator", maximum=1e38)
        with np.errstate(under="ignore"):
            rounded = float(np.float32(initial))
        if initial and not rounded:
            raise ValueError("initial accumulator underflows FP32")
        object.__setattr__(self, "initial", rounded)
        object.__setattr__(self, "epsilon", real(self.epsilon, "epsilon", positive=True))

    @property
    def slots(self):
        return ("accumulator",)


@dataclass(frozen=True, slots=True)
class FTRL:
    """Follow-the-regularized-leader proximal update with square-root adaptation.

    This rule starts with zero weights. Its linear and squared-gradient
    histories use the full coordinate shape. Use a fixed positive rate
    as alpha and specify regularization here.
    """

    beta: float = 1.0
    l1: float = 0.0
    l2: float = 0.0
    initial: float = 0.0

    def __post_init__(self):
        object.__setattr__(self, "beta", real(self.beta, "beta", positive=True))
        object.__setattr__(self, "l1", real(self.l1, "l1"))
        object.__setattr__(self, "l2", real(self.l2, "l2"))
        # The same FP32 starting value must be decoded at restore.
        object.__setattr__(self, "initial", AdaGrad(initial=self.initial).initial)

    @property
    def slots(self):
        return ("accumulator", "linear")


@dataclass(frozen=True, slots=True)
class Policy:
    """One optimizer policy for all rows. Only accessed rows receive updates."""

    method: AdaGrad | AdamW | FTRL | Lion | SGD = AdaGrad()
    rate: float = 0.01
    decay: float = 0.0
    schedule: Schedule = Schedule()
    clip: float | None = None
    max_norm: float | None = None

    def __post_init__(self):
        if type(self.method) not in (AdaGrad, AdamW, FTRL, Lion, SGD):
            raise TypeError("unsupported sparse optimizer")
        if type(self.schedule) is not Schedule:
            raise TypeError("expected a Schedule")
        object.__setattr__(self, "rate", real(self.rate, "rate", positive=True))
        object.__setattr__(self, "decay", real(self.decay, "decay"))
        for name in ("clip", "max_norm"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, real(value, name, maximum=1e45, positive=True))
        if type(self.method) is FTRL:
            if self.schedule != Schedule() or self.decay or self.max_norm is not None:
                raise ValueError("FTRL requires a constant rate and only its own regularizers")

    @property
    def rowwise(self):
        return type(self.method) is AdaGrad and self.method.rowwise

    def learning_rate(self, update):
        return self.rate * self.schedule.multiplier(update)

    def initial(self, key):
        if key == "accumulator":
            return self.method.initial
        return 0.0

    def _record(self):
        return {"type": type(self.method).__name__, **asdict(self)}
