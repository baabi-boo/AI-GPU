# SPDX-License-Identifier: Apache-2.0
"""Portable declarations and resource ceilings for low-rank projection adaptation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import math

from ..ir import InvalidIR
from ..ir.codec import decode_json, encode_json
from ..ir.types import MAX_ADDRESS, check_name, integer
from ..reference import Limits
from ..training.config import fp32


FORMAT = "aigpu.adapters.v1"
MAX_TARGETS = 1024
MAX_RANK = 4096
MAX_POLICY = 1 << 20
MODES = ("parallel", "materialized", "dora")


def _fields(kind, data):
    if type(data) is not dict or set(data) != {f.name for f in fields(kind)}:
        raise InvalidIR(f"malformed {kind.__name__} record")
    return data


@dataclass(frozen=True, slots=True)
class Target:
    """Transform every use of one matrix or convolution filter.

    With output-major W, input factor A and output factor B, the
    additive perturbation is scale * B @ A. Rank-stabilized mode
    divides alpha by sqrt(rank). Dropout belongs to a parallel branch.
    """

    weight: str
    rank: int
    alpha: float | None = None
    mode: str = "parallel"
    precision: str = "fp32"
    rank_stabilized: bool = False
    dropout: float = 0.
    floor: float | None = None

    def __post_init__(self):
        check_name(self.weight, "target weight")
        integer(self.rank, "adapter rank", 1, MAX_RANK)
        if type(self.rank_stabilized) is not bool:
            raise InvalidIR("rank stabilization must be boolean")
        if type(self.mode) is not str or self.mode not in MODES:
            raise InvalidIR("choose parallel, materialized or dora adaptation")
        if type(self.precision) is not str or self.precision not in ("fp32", "base"):
            raise InvalidIR("factor precision must be fp32 or base")
        if self.alpha is not None:
            alpha = fp32(self.alpha, "adapter alpha", low=0.)
            if not alpha:
                raise InvalidIR("adapter alpha must be positive")
            object.__setattr__(self, "alpha", alpha)
        dropout = fp32(self.dropout, "adapter dropout", low=0., high=1.)
        if dropout >= 1. or (self.mode != "parallel" and dropout):
            raise InvalidIR("dropout requires parallel adaptation and a probability below one")
        object.__setattr__(self, "dropout", dropout)
        if self.mode == "dora":
            floor = fp32(1.e-8 if self.floor is None else self.floor, "direction norm floor", low=0.)
            if not floor:
                raise InvalidIR("direction norm floor must be positive")
            object.__setattr__(self, "floor", floor)
        elif self.floor is not None:
            raise InvalidIR("the norm floor applies only to dora")
        if not self.scale:
            raise InvalidIR("adapter scale cannot vanish")

    @property
    def scale(self):
        if self.alpha is None:
            return 1.
        divisor = math.sqrt(self.rank) if self.rank_stabilized else self.rank
        return fp32(self.alpha/divisor, "adapter scale", low=0.)

    @property
    def multiplier(self):
        return fp32(1./(1.-self.dropout), "inverted dropout multiplier")


@dataclass(frozen=True, slots=True)
class Policy:
    """Limit every generated graph before parameter buffers or dropout masks are materialized."""

    max_parameter_bytes: int = 128 << 20
    max_mask_bytes: int = 64 << 20
    max_nodes: int = 32768
    limits: Limits = Limits()

    def __post_init__(self):
        integer(self.max_parameter_bytes, "adapter bytes", 1, MAX_ADDRESS)
        integer(self.max_mask_bytes, "mask bytes", 0, MAX_ADDRESS)
        integer(self.max_nodes, "adapter nodes", 1, 65536)
        if type(self.limits) is not Limits:
            raise InvalidIR("expected graph execution limits")

    @classmethod
    def parse(cls, data):
        options = dict(_fields(cls, data))
        options["limits"] = Limits(**_fields(Limits, options["limits"]))
        return cls(**options)


@dataclass(frozen=True, slots=True)
class Recipe:
    """A canonical weight order keeps adapter argument names independent of caller order."""

    targets: tuple[Target, ...]
    policy: Policy = Policy()

    def __post_init__(self):
        if (type(self.targets) not in (list, tuple) or not 1 <= len(self.targets) <= MAX_TARGETS
                or not all(type(target) is Target for target in self.targets)):
            raise InvalidIR("expected a bounded nonempty sequence of adapter targets")
        if len(set(t.weight for t in self.targets)) != len(self.targets):
            raise InvalidIR("adapter targets must be distinct")
        if type(self.policy) is not Policy:
            raise InvalidIR("expected a checked adapter policy")
        object.__setattr__(self, "targets", tuple(sorted(self.targets, key=lambda t: t.weight)))

    def describe(self):
        return {
            "format": FORMAT, "targets": [asdict(t) for t in self.targets],
            "policy": asdict(self.policy),
        }

    def dumps(self, *, pretty=False):
        return encode_json(self.describe(), pretty=pretty)

    @classmethod
    def loads(cls, raw):
        data = decode_json(raw, limit=MAX_POLICY)
        if type(data) is not dict or set(data) != {"format", "targets", "policy"} or data["format"] != FORMAT:
            raise InvalidIR("invalid adapter recipe")
        targets = data["targets"]
        if type(targets) is not list or len(targets) > MAX_TARGETS:
            raise InvalidIR("invalid target list")
        specs = tuple(Target(**_fields(Target, t)) for t in targets)
        return cls(specs, Policy.parse(data["policy"]))
