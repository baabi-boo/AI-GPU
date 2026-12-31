# SPDX-License-Identifier: Apache-2.0
"""Validated parameter schedules, clipping limits and dynamic loss-scale policy."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import math
from numbers import Real

from ..kernels.execution import check, integer, scalar, select


ALGORITHMS = ("hold", "sgd", "adam", "adamw", "lion", "adagrad", "rmsprop")
NORMS = ("l2", "l1", "inf")
SLOTS = ("first", "second", "third")
_MIN_POSITIVE = 2. ** -149
_MAX_FINITE = float.fromhex("0x1.fffffep127")
_FLAGS = ("maximize", "nesterov", "amsgrad", "centered")
_OPTIONS = {
    "hold": (),
    "sgd": ("momentum", "dampening", "nesterov"),
    "adam": ("betas", "eps", "amsgrad"),
    "adamw": ("betas", "eps", "amsgrad"),
    "lion": ("betas",),
    "adagrad": ("eps", "lr_decay"),
    "rmsprop": ("eps", "momentum", "alpha", "centered"),
}
_DEFAULTS = {
    "momentum": 0., "dampening": 0., "nesterov": False, "alpha": .99,
    "betas": (.9, .999), "eps": 1e-8, "amsgrad": False, "lr_decay": 0., "centered": False,
}


def _boolean(value, key):
    check(type(value) is bool, f"{key} must be boolean")
    return value


def _rate(value, name, *, positive=False, less_than_one=False):
    """Retain binary64 hyperparameters, including betas just below one."""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number")
    lower = _MIN_POSITIVE if positive else 0.
    check(lower <= value <= _MAX_FINITE, f"{name} outside optimizer bounds")
    result = float(value)
    check(math.isfinite(result) and (not less_than_one or result < 1.), f"invalid {name}")
    return result


@dataclass(frozen=True, slots=True)
class Clipping:
    """Apply absolute value clipping first, then a single norm limit over all active groups."""

    max_norm: float = 0.
    norm: str = "l2"
    epsilon: float = 1e-6
    max_value: float = 0.

    def __post_init__(self):
        select(self.norm, NORMS, "norm")
        for key in ("epsilon", "max_norm", "max_value"):
            object.__setattr__(self, key, scalar(getattr(self, key), key, low=0.))

    @property
    def kind(self):
        return NORMS.index(self.norm)


@dataclass(frozen=True, slots=True)
class DynamicScale:
    """Saturating scale limits. The kernel advances the counter after each attempted update."""

    initial: float = 65536.
    minimum: float = 1.
    maximum: float = 2. ** 24
    growth: float = 2.
    backoff: float = .5
    interval: int = 2000

    def __post_init__(self):
        for key in ("initial", "minimum", "maximum", "growth", "backoff"):
            object.__setattr__(self, key, scalar(getattr(self, key), key, low=_MIN_POSITIVE))
        check(self.minimum <= self.initial <= self.maximum, "initial scale outside configured limits")
        check(self.growth > 1. and self.backoff < 1., "invalid growth or backoff factor")
        integer(self.interval, "growth interval")

    def start(self):
        return Scale(self, self.initial, 0)


@dataclass(frozen=True, slots=True)
class Scale:
    policy: DynamicScale
    value: float
    tracker: int

    def __post_init__(self):
        check(isinstance(self.policy, DynamicScale), "expected a DynamicScale")
        value = scalar(self.value, "scale", low=self.policy.minimum, high=self.policy.maximum)
        object.__setattr__(self, "value", value)
        integer(self.tracker, "scale tracker", 0, self.policy.interval - 1)

    def as_record(self):
        return asdict(self)

    @classmethod
    def from_record(cls, record):
        check(type(record) is dict and record.keys() == {"policy", "value", "tracker"},
              "invalid loss scale record")
        check(type(record["policy"]) is dict
              and record["policy"].keys() == {field.name for field in fields(DynamicScale)},
              "invalid dynamic scale policy")
        return cls(DynamicScale(**record["policy"]), record["value"], record["tracker"])


def group_defaults(algorithm, lr, weight_decay, maximize, options):
    """Keep optional algorithm switches unset until the individual groups are known."""
    select(algorithm, ALGORITHMS, "algorithm")
    unknown = options.keys() - _DEFAULTS.keys()
    check(not unknown, f"unrecognized optimizer options {unknown}")
    return {"algorithm": algorithm, "lr": lr, "weight_decay": weight_decay, "maximize": maximize,
            "differentiable": False,
            **{key: options.get(key) for key in _DEFAULTS}}


@dataclass(frozen=True, slots=True)
class Rule:
    algorithm: str
    flags: int
    lr: float
    first: float
    second: float
    epsilon: float
    decay: float
    dampening: float
    lr_decay: float

    @property
    def kind(self):
        return ALGORITHMS.index(self.algorithm)

    @property
    def held(self):
        return self.algorithm == "hold"

    @property
    def slots(self):
        if self.algorithm in ("adam", "adamw"):
            return 7 if self.flags & 4 else 3
        if self.algorithm == "sgd":
            return int(bool(self.first))
        if self.algorithm == "lion":
            return 1
        if self.algorithm == "adagrad":
            return 2
        if self.algorithm == "rmsprop":
            return 2 | int(bool(self.first)) | (4 if self.flags & 8 else 0)
        return 0

    @property
    def channels(self):
        return tuple(key for i, key in enumerate(SLOTS) if self.slots & (1 << i))

    @classmethod
    def parse(cls, group):
        check(group.get("differentiable") is False, "optimizer updates are not differentiable")
        name = group["algorithm"]
        select(name, ALGORITHMS, "algorithm")
        if name == "hold":
            return cls(name, 0, 0., 0., 0., 0., 0., 0., 0.)
        allowed = _OPTIONS[name]
        for key in _DEFAULTS:
            check(key in allowed or group.get(key) is None, f"{name} does not use {key}")

        def get(key):
            if key not in allowed:
                return None
            value = group.get(key)
            if value is not None:
                return value
            if key == "betas" and name == "lion":
                return .9, .99
            if key == "eps" and name == "adagrad":
                return 1.e-10
            return _DEFAULTS[key]

        flags = int(_boolean(group["maximize"], "maximize"))
        for bit, key in enumerate(_FLAGS[1:], start=1):
            if key in allowed and _boolean(get(key), key):
                flags |= 1 << bit
        lr = _rate(group["lr"], "learning rate")
        decay = _rate(group["weight_decay"], "weight decay")
        first = second = dampening = lr_decay = epsilon = 0.
        if "betas" in allowed:
            values = get("betas")
            check(type(values) in (list, tuple) and len(values) == 2, "expected a beta pair")
            first, second = (_rate(b, "beta", less_than_one=True) for b in values)
        if "momentum" in allowed:
            first = _rate(get("momentum"), "momentum", less_than_one=True)
        if "alpha" in allowed:
            second = _rate(get("alpha"), "alpha", less_than_one=True)
        if "eps" in allowed:
            epsilon = _rate(get("eps"), "epsilon", positive=True)
        if "lr_decay" in allowed:
            lr_decay = _rate(get("lr_decay"), "lr decay")
        if name == "sgd":
            dampening = _rate(get("dampening"), "dampening")
            check(dampening <= 1 and (first or not dampening), "invalid dampening for SGD")
            check(not flags & 2 or (first and not dampening),
                  "Nesterov SGD needs positive momentum and zero dampening")
        return cls(name, flags, lr, first, second, epsilon, decay, dampening, lr_decay)
