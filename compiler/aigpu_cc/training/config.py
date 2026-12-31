# SPDX-License-Identifier: Apache-2.0
"""Validated, reproducible update recipes for functional training programs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import math
import struct

from ..autodiff import Policy
from ..autodiff.request import names
from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..ir.types import check_name, integer


MAX_STEPS = (1 << 63)-1
MAX_PARAMETERS = 4096
MAX_GROUPS = 256
MAX_RECIPE = 1 << 20
FLOAT_MAX = 3.4028234663852886e38


def _bool(value, name):
    if type(value) is not bool:
        raise InvalidIR(f"{name} must be boolean")


def _record(cls, value):
    if type(value) is not dict or set(value) != {f.name for f in fields(cls)}:
        raise InvalidIR(f"expected the complete {cls.__name__} record")
    return value


def fp32(value, label, *, low=-FLOAT_MAX, high=FLOAT_MAX):
    if type(value) not in (int, float) or not low <= value <= high:
        raise InvalidIR(f"{label} must be a finite number in [{low}, {high}]")
    result, = struct.unpack("<f", struct.pack("<f", value))
    if not low <= result <= high or (result == 0. and value != 0.):
        raise InvalidIR(f"{label} rounds outside its FP32 domain")
    return result


def _probability(value, label):
    result = fp32(value, label, low=0., high=1.)
    if result >= 1.:
        raise InvalidIR(f"{label} must be less than one in FP32")
    return result


def _positive(value, label):
    result = fp32(value, label, low=0.)
    if not result:
        raise InvalidIR(f"{label} must be positive")
    return result


def _power(value, role):
    result = fp32(value, role, low=2.**-32, high=2.**32)
    if math.frexp(result)[0] != .5 or result != value:
        raise InvalidIR(f"{role} must be an exact power of two")
    return result


@dataclass(frozen=True, slots=True)
class Scaling:
    """Loss scale changes only at a gradient window boundary or a failed microstep."""

    initial: float = 1.
    minimum: float = 1.
    maximum: float = 1.
    interval: int = 2000

    def __post_init__(self):
        for name in ("initial", "minimum", "maximum"):
            object.__setattr__(self, name, _power(getattr(self, name), f"{name} loss scale"))
        if not self.minimum <= self.initial <= self.maximum:
            raise InvalidIR("loss scale must lie in its permitted range")
        integer(self.interval, "scale growth interval", 1, (1 << 31)-1)

    @classmethod
    def fixed(cls, value):
        return cls(value, value, value)

    @property
    def dynamic(self):
        return self.minimum < self.maximum


@dataclass(frozen=True, slots=True)
class Schedule:
    """An update-indexed learning rate with optional warmup and a finite decay phase.

    A warmup of N starts at rate/N on the first accepted update.
    The last warmup update uses the peak. With no warmup, update
    zero uses the peak. The decay phase starts at that peak index.
    """

    rate: float
    warmup: int = 0
    decay: int = 0
    final: float = 0.
    shape: str = "linear"

    def __post_init__(self):
        rate = _positive(self.rate, "peak rate")
        final = fp32(self.final, "final rate", low=0.)
        if final > rate:
            raise InvalidIR("final rate must not exceed the peak rate")
        object.__setattr__(self, "rate", rate)
        object.__setattr__(self, "final", final)
        integer(self.warmup, "warmup steps", 0, (1 << 31)-1)
        integer(self.decay, "decay steps", 0, (1 << 31)-1)
        if type(self.shape) is not str or self.shape not in ("linear", "cosine", "quadratic"):
            raise InvalidIR("expected a linear, cosine or quadratic schedule")
        if not self.decay and (self.final or self.shape != "linear"):
            raise InvalidIR("a terminal rate and decay curve require a decay duration")
        self.at(0)
        if self.decay:
            self.at(self.peak_step+self.decay-1)

    @property
    def peak_step(self):
        return max(0, self.warmup-1)

    def at(self, step):
        integer(step, "learning-rate index", 0, MAX_STEPS)
        if step < self.peak_step:
            return fp32(self.rate*(step+1)/self.warmup, "warmup rate", low=0.)
        if not self.decay or step == self.peak_step:
            return self.rate
        offset = step-self.peak_step
        if offset >= self.decay:
            return self.final
        left = (self.decay-offset)/self.decay
        if self.shape == "cosine":
            # Evaluate near the tail without cancellation in 1 + cos(theta).
            left = math.sin(.5*math.pi*left)**2
        elif self.shape == "quadratic":
            left *= left
        return fp32(self.final+(self.rate-self.final)*left, "scheduled rate", low=0.)


@dataclass(frozen=True, slots=True)
class SGD:
    momentum: float = 0.
    dampening: float = 0.
    nesterov: bool = False
    decoupled: bool = False

    def __post_init__(self):
        object.__setattr__(self, "momentum", _probability(self.momentum, "momentum"))
        object.__setattr__(self, "dampening", fp32(self.dampening, "dampening", low=0., high=1.))
        _bool(self.nesterov, "Nesterov")
        _bool(self.decoupled, "decoupled weight decay")
        if not self.momentum and (self.nesterov or self.dampening):
            raise InvalidIR("Nesterov and dampening require momentum")
        if self.nesterov and self.dampening:
            raise InvalidIR("Nesterov SGD requires zero dampening")

    @property
    def slots(self):
        return ("velocity",) if self.momentum else ()


@dataclass(frozen=True, slots=True)
class AdamW:
    beta1: float = .9
    beta2: float = .999
    epsilon: float = 1.e-8
    amsgrad: bool = False

    def __post_init__(self):
        object.__setattr__(self, "beta1", _probability(self.beta1, "first moment decay"))
        object.__setattr__(self, "beta2", _probability(self.beta2, "second moment decay"))
        object.__setattr__(self, "epsilon", _positive(self.epsilon, "AdamW epsilon"))
        _bool(self.amsgrad, "AMSGrad")

    @property
    def slots(self):
        return ("mean", "square", "maximum") if self.amsgrad else ("mean", "square")

    def corrections(self, update):
        integer(update, "AdamW update", 1, MAX_STEPS)

        def bias(beta):
            return -math.expm1(update*math.log(beta)) if beta else 1.

        return (fp32(bias(self.beta1), "first bias correction"),
                fp32(math.sqrt(bias(self.beta2)), "second bias root"))


@dataclass(frozen=True, slots=True)
class Lion:
    beta1: float = .9
    beta2: float = .99

    def __post_init__(self):
        object.__setattr__(self, "beta1", _probability(self.beta1, "sign momentum"))
        object.__setattr__(self, "beta2", _probability(self.beta2, "running momentum"))

    @property
    def slots(self):
        return ("mean",)


@dataclass(frozen=True, slots=True)
class Adafactor:
    """Shape-dependent second moments and optional parameter-relative steps.

    An accepted update t contributes t**(-power) to the second
    moment. With relative_step the explicit schedule is an upper
    bound on t**(-1/2). Scaling by parameter RMS is independent.
    """

    power: float = .8
    epsilon: float = 1.e-30
    scale_floor: float = 1.e-3
    clip_threshold: float = 1.
    scale_parameter: bool = True
    relative_step: bool = True
    momentum: float = 0.
    min_dimension: int = 2

    def __post_init__(self):
        object.__setattr__(self, "power", fp32(self.power, "moment power", low=0., high=1.))
        if not self.power:
            raise InvalidIR("moment power must be positive")
        object.__setattr__(self, "momentum", _probability(self.momentum, "first moment decay"))
        object.__setattr__(self, "epsilon", _positive(self.epsilon, "second moment floor"))
        object.__setattr__(self, "scale_floor", _positive(self.scale_floor, "relative step floor"))
        object.__setattr__(self, "clip_threshold", fp32(self.clip_threshold, "update RMS limit", low=1.))
        _bool(self.scale_parameter, "parameter scaling")
        _bool(self.relative_step, "relative learning rate")
        integer(self.min_dimension, "minimum factor dimension", 1, (1 << 31)-1)

    def contribution(self, update):
        integer(update, "Adafactor update", 1, MAX_STEPS)
        return _positive(update**(-self.power), "moment contribution")

    def rate(self, scheduled, update):
        integer(update, "Adafactor update", 1, MAX_STEPS)
        scheduled = fp32(scheduled, "scheduled step", low=0.)
        if self.relative_step:
            return min(scheduled, fp32(1./math.sqrt(update), "relative learning rate"))
        return scheduled

    def factored(self, spec):
        if spec.rank < 2:
            return False
        m, n = spec.shape[-2:]
        return min(m, n) >= self.min_dimension and m+n < m*n


_METHODS = {"sgd": SGD, "adamw": AdamW, "lion": Lion, "adafactor": Adafactor}


@dataclass(frozen=True, slots=True)
class Group:
    """Disjoint trainable inputs sharing one update method and schedule."""

    parameters: tuple[str, ...]
    schedule: Schedule
    method: SGD | AdamW | Lion | Adafactor = SGD()
    weight_decay: float = 0.
    maximize: bool = False

    def __post_init__(self):
        keys = names(self.parameters, "trainable parameter")
        if len(keys) > MAX_PARAMETERS:
            raise InvalidIR("too many parameters in group")
        object.__setattr__(self, "parameters", keys)
        if type(self.schedule) is not Schedule or type(self.method) not in _METHODS.values():
            raise InvalidIR("group requires a learning rate schedule and a supported optimizer")
        decay = fp32(self.weight_decay, "weight decay", low=0.)
        object.__setattr__(self, "weight_decay", decay)
        _bool(self.maximize, "maximize")
        if self.decoupled and self.schedule.rate*decay > FLOAT_MAX:
            raise InvalidIR("decoupled decay at peak learning rate exceeds FP32 range")

    @property
    def decoupled(self):
        return not isinstance(self.method, SGD) or self.method.decoupled

    @property
    def algorithm(self):
        return type(self.method).__name__.lower()

    def describe(self):
        record = asdict(self)
        record["method"] = {"algorithm": self.algorithm, "options": record["method"]}
        return record

    @classmethod
    def parse(cls, record):
        raw = dict(_record(cls, record))
        method = raw["method"]
        if (type(method) is not dict or set(method) != {"algorithm", "options"}
                or type(method["algorithm"]) is not str or method["algorithm"] not in _METHODS):
            raise InvalidIR("invalid optimizer method")
        kind = _METHODS[method["algorithm"]]
        raw["method"] = kind(**_record(kind, method["options"]))
        raw["schedule"] = Schedule(**_record(Schedule, raw["schedule"]))
        return cls(**raw)


@dataclass(frozen=True, slots=True)
class Recipe:
    loss: str
    groups: tuple[Group, ...]
    accumulation: int = 1
    scaling: Scaling = Scaling()
    clip_norm: float | None = None
    policy: Policy = Policy()

    def __post_init__(self):
        check_name(self.loss, "scalar loss")
        if (type(self.groups) not in (tuple, list) or not 1 <= len(self.groups) <= MAX_GROUPS
                or not all(type(group) is Group for group in self.groups)):
            raise InvalidIR("expected one or more checked parameter groups")
        object.__setattr__(self, "groups", tuple(self.groups))
        integer(self.accumulation, "accumulation steps", 1, 65536)
        if type(self.scaling) is not Scaling or type(self.policy) is not Policy:
            raise InvalidIR("expected checked scaling and differentiation policies")
        if self.clip_norm is not None:
            object.__setattr__(self, "clip_norm", _positive(self.clip_norm, "global gradient clip norm"))
        if sum(len(g.parameters) for g in self.groups) > MAX_PARAMETERS:
            raise InvalidIR("too many trainable parameters")
        if len(set(self.parameters)) != len(self.parameters):
            raise InvalidIR("optimizer groups must have disjoint trainable inputs")

    @property
    def parameters(self):
        return tuple(name for group in self.groups for name in group.parameters)

    def describe(self):
        return {
            "loss": self.loss, "groups": [g.describe() for g in self.groups],
            "accumulation": self.accumulation, "scaling": asdict(self.scaling),
            "clip_norm": self.clip_norm, "policy": asdict(self.policy),
        }

    def dumps(self, *, pretty=False):
        return encode_json({"format": "aigpu.training.v1", "recipe": self.describe()}, pretty=pretty)

    @classmethod
    def loads(cls, record):
        data = decode_json(record, limit=MAX_RECIPE)
        if (type(data) is not dict or set(data) != {"format", "recipe"}
                or data["format"] != "aigpu.training.v1"):
            raise InvalidIR("invalid training recipe envelope")
        raw = dict(_record(cls, data["recipe"]))
        if type(raw["groups"]) is not list or len(raw["groups"]) > MAX_GROUPS:
            raise InvalidIR("invalid optimizer group sequence")
        raw["groups"] = tuple(Group.parse(g) for g in raw["groups"])
        raw["scaling"] = Scaling(**_record(Scaling, raw["scaling"]))
        raw["policy"] = Policy.parse(raw["policy"])
        return cls(**raw)
