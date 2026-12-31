# SPDX-License-Identifier: Apache-2.0
"""Validated, serializable data-parallel update rules."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import math
from numbers import Real
from types import MappingProxyType

import numpy as np

from .._util import instance, integer


def real(value, name, maximum=1e12, *, positive=False):
    if not isinstance(value, Real) or isinstance(value, (bool, np.bool_)):
        raise TypeError(f"{name} must be a real scalar")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"{name} exceeds the supported range") from error
    if not math.isfinite(number) or number < 0 or number > maximum:
        raise ValueError(f"{name} must be in [0, {maximum}]")
    if positive and number < 1e-30:
        raise ValueError(f"{name} must be at least 1e-30")
    return number


def _fractions(data, *names):
    for name in names:
        value = real(getattr(data, name), name, 1)
        if value >= 1:
            raise ValueError(f"{name} must be less than one")
        object.__setattr__(data, name, value)


@dataclass(frozen=True, slots=True)
class Scale:
    """Power-of-two loss scale and recovery policy. Set all factors to one for a fixed scale."""

    initial: int = 1
    minimum: int = 1
    maximum: int = 1
    interval: int = 2000

    def __post_init__(self):
        for name in ("initial", "minimum", "maximum"):
            value = integer(getattr(self, name), name, 1 << 30, 1)
            if value & (value - 1):
                raise ValueError(f"{name} must be a power of two")
            object.__setattr__(self, name, value)
        if not self.minimum <= self.initial <= self.maximum:
            raise ValueError("initial scale must be within the allowed interval")
        object.__setattr__(self, "interval", integer(self.interval, "growth interval", 1 << 30, 1))


@dataclass(frozen=True, slots=True)
class Schedule:
    """Linear warmup and optional cosine decay indexed by successful updates.

    The first update uses 1 / warmup if warmup is enabled. With decay,
    the first full-rate update starts the cosine and update 'end' has
    the terminal multiplier. The multiplier then stays constant.
    """

    warmup: int = 0
    end: int = 0
    floor: float = 0.0

    def __post_init__(self):
        object.__setattr__(self, "warmup", integer(self.warmup, "warmup", (1 << 53) - 1))
        object.__setattr__(self, "end", integer(self.end, "end", (1 << 53) - 1))
        object.__setattr__(self, "floor", real(self.floor, "floor", 1))
        if self.end and self.end <= max(1, self.warmup):
            raise ValueError("cosine decay must end after the first full-rate update")
        if self.floor and not self.end:
            raise ValueError("floor requires a decay phase")

    def multiplier(self, update):
        number = integer(update, "update", (1 << 64) - 1, 1)
        if number < self.warmup:
            return number / self.warmup
        if not self.end:
            return 1.0
        if number >= self.end:
            return self.floor
        start = max(self.warmup, 1)
        width = self.end - start
        if 2 * (number - start) <= width:
            phase = (number - start) / width
            cosine = 0.5 + 0.5 * math.cos(math.pi * phase)
        else:
            # 1 + cos(x) loses all significance near pi. Evaluate
            # from the exact integer distance to the terminal update.
            remaining = (self.end - number) / width
            cosine = math.sin(0.5 * math.pi * remaining) ** 2
        return self.floor + (1 - self.floor) * cosine


@dataclass(frozen=True, slots=True)
class SGD:
    """Velocity SGD. The first velocity skips dampening, including after earlier failed attempts."""

    momentum: float = 0.0
    dampening: float = 0.0
    nesterov: bool = False
    decoupled: bool = False

    def __post_init__(self):
        _fractions(self, "momentum")
        object.__setattr__(self, "dampening", real(self.dampening, "dampening", 1))
        if type(self.nesterov) is not bool or type(self.decoupled) is not bool:
            raise TypeError("nesterov and decoupled must be bool")
        if self.nesterov and (not self.momentum or self.dampening):
            raise ValueError("Nesterov requires momentum and zero dampening")
        if self.dampening and not self.momentum:
            raise ValueError("dampening requires momentum")

    @property
    def slots(self):
        return ("velocity",) if self.momentum else ()


@dataclass(frozen=True, slots=True)
class AdamW:
    """Bias-corrected first and second moments with decoupled weight decay."""

    beta1: float = 0.9
    beta2: float = 0.999
    epsilon: float = 1e-8
    amsgrad: bool = False

    def __post_init__(self):
        _fractions(self, "beta1", "beta2")
        object.__setattr__(self, "epsilon", real(self.epsilon, "epsilon", positive=True))
        if type(self.amsgrad) is not bool:
            raise TypeError("amsgrad must be bool")

    @property
    def slots(self):
        return ("first", "second", "maximum") if self.amsgrad else ("first", "second")


@dataclass(frozen=True, slots=True)
class LAMB:
    """Bias-corrected Adam direction plus weight decay, normalized per global tensor.

    The trust ratio is one if the direction or weight has zero norm.
    An optional positive cap limits the ratio for nonzero norms.
    """

    beta1: float = 0.9
    beta2: float = 0.999
    epsilon: float = 1e-6
    cap: float | None = None

    def __post_init__(self):
        _fractions(self, "beta1", "beta2")
        object.__setattr__(self, "epsilon", real(self.epsilon, "epsilon", positive=True))
        if self.cap is not None:
            object.__setattr__(self, "cap", real(self.cap, "cap", positive=True))

    @property
    def slots(self):
        return ("first", "second")


@dataclass(frozen=True, slots=True)
class Lion:
    """Sign update using the first interpolation and a separate stored momentum."""

    beta1: float = 0.9
    beta2: float = 0.99

    def __post_init__(self):
        _fractions(self, "beta1", "beta2")

    @property
    def slots(self):
        return ("velocity",)


@dataclass(frozen=True, slots=True)
class Parameters:
    """One parameter group's method, base learning rate, decay and learning-rate schedule."""

    method: SGD | AdamW | LAMB | Lion = AdamW()
    rate: float = 0.001
    decay: float = 0.0
    schedule: Schedule = Schedule()

    def __post_init__(self):
        if type(self.method) not in (SGD, AdamW, LAMB, Lion):
            raise TypeError("unknown optimizer method")
        if type(self.schedule) is not Schedule:
            raise TypeError("expected a Schedule")
        object.__setattr__(self, "rate", real(self.rate, "rate", positive=True))
        object.__setattr__(self, "decay", real(self.decay, "decay"))

    def learning_rate(self, update):
        return self.rate * self.schedule.multiplier(update)

    def _record(self):
        return {"type": type(self.method).__name__, **asdict(self)}


def resolve(placement, parameters):
    if type(parameters) is Parameters:
        return MappingProxyType({name: parameters for name in placement})
    instance(parameters, Mapping, "optimizer parameters")
    if len(parameters) != len(placement) or set(parameters) != set(placement):
        raise ValueError("one parameter group is required for every model field")
    result = {}
    for name in placement:
        item = parameters[name]
        if type(item) is not Parameters:
            raise TypeError(f"expected Parameters for {name}")
        result[name] = item
    return MappingProxyType(result)
