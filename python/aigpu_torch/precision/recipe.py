# SPDX-License-Identifier: Apache-2.0
"""Immutable low-precision formats and delayed scale policies."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace
import math

import torch

from ..kernels.execution import check, integer, scalar, select
from ..nn.base import boolean


@dataclass(frozen=True, slots=True)
class Encoding:
    bits: int
    block: int
    torch_type: torch.dtype | None
    fraction: int = 0
    bias: int = 0

    @property
    def integer(self):
        return self.torch_type is None and self.fraction == 0

    def pitch(self, width):
        groups = (width + self.block - 1) // self.block
        return (groups * self.block * self.bits + 7) // 8, groups if self.block > 1 else 0


# Declaration order is the C17 ABI order in aigpu_quant/delayed/native.h.
_LAYOUTS = {
    "e4m3fn": Encoding(8, 1, torch.float8_e4m3fn),
    "e5m2": Encoding(8, 1, torch.float8_e5m2),
    "mxe4m3fn": Encoding(8, 32, torch.float8_e4m3fn),
    "mxe5m2": Encoding(8, 32, torch.float8_e5m2),
    "mxe3m2": Encoding(6, 32, None, 2, 3),
    "mxe2m3": Encoding(6, 32, None, 3, 1),
    "mxfp4": Encoding(4, 32, None, 1, 1),
    "nvfp4": Encoding(4, 16, None, 1, 1),
    "int8": Encoding(8, 1, None),
    "int4": Encoding(4, 1, None),
    "fp16": Encoding(16, 1, torch.float16),
    "bf16": Encoding(16, 1, torch.bfloat16),
}
FORMATS = tuple(_LAYOUTS)
MODES = ("current", "delayed_max", "delayed_last", "delayed_rms", "fixed")
LIMIT = 4096
MAX_STEPS = (1 << 64) - 1


def encoding(name):
    select(name, FORMATS, "format")
    return _LAYOUTS[name]


def exact(record, keys, label):
    check(type(record) is dict and set(record) == set(keys), f"incomplete or invalid {label}")


def power(value):
    return math.frexp(value)[0] == .5


def peaks(values):
    check(type(values) in (list, tuple) and len(values) <= LIMIT, "invalid peer observations")
    return tuple(scalar(p, "absolute peak", low=0.) for p in values)


@dataclass(frozen=True, slots=True)
class Recipe:
    """The scale multiplies decoded lanes. It is the inverse of a prescale.

    A cold start uses the first input for calibration unless `initial`
    is nonzero. A nonzero margin reserves that many binary exponents.
    The library intersects the requested bounds with its format limits.
    """

    format: str = "e4m3fn"
    mode: str = "delayed_max"
    history: int = 16
    interval: int = 1
    margin: int = 0
    power_of_two: bool = False
    minimum: float = 0.
    maximum: float = 0.
    initial: float = 0.

    def __post_init__(self):
        encoding(self.format)
        select(self.mode, MODES, "mode")
        integer(self.history, "history", 1, LIMIT)
        integer(self.interval, "interval")
        integer(self.margin, "margin", 0, 31)
        boolean(self.power_of_two, "power_of_two")
        for key in ("minimum", "maximum", "initial"):
            object.__setattr__(self, key, scalar(getattr(self, key), key, low=0.))
        check(not self.maximum or self.minimum <= self.maximum, "empty scale range")
        check(self.interval == 1 or self.mode.startswith("delayed"), "interval requires delayed mode")
        if self.mode == "fixed":
            check(self.initial and not self.margin, "fixed mode needs a scale and zero margin")
        if self.initial:
            self.check_scale(self.initial)

    @property
    def layout(self):
        return encoding(self.format)

    def check_scale(self, value):
        check(value > 0 and self.minimum <= value and (not self.maximum or value <= self.maximum),
              "scale outside recipe bounds")
        check(not self.power_of_two or power(value), "expected a power-of-two scale")
        check(self.mode != "fixed" or self.initial == value, "fixed scale changed")

    def start(self):
        return History(self, self.initial, 0, (0.,) * self.history)

    def fixed(self, scale):
        return replace(self, mode="fixed", initial=scale, interval=1, margin=0)

    @classmethod
    def from_record(cls, record):
        exact(record, (f.name for f in fields(cls)), "precision recipe")
        return cls(**record)


@dataclass(frozen=True, slots=True)
class History:
    """Scale for the next observation and its physical ring slots."""

    recipe: Recipe
    scale: float
    steps: int
    ring: tuple[float, ...]

    def __post_init__(self):
        check(isinstance(self.recipe, Recipe), "expected a Recipe")
        integer(self.steps, "history steps", 0, MAX_STEPS)
        value = scalar(self.scale, "history scale", low=0.)
        check(type(self.ring) in (list, tuple) and len(self.ring) == self.recipe.history,
              "history length differs from recipe")
        observed = peaks(self.ring)
        check(not any(observed[self.steps:]), "nonzero unused history slots")
        if self.steps == 0:
            check(value == self.recipe.initial, "inconsistent cold scale")
        if value or self.steps:
            self.recipe.check_scale(value)
        object.__setattr__(self, "ring", observed)
        object.__setattr__(self, "scale", value)

    @property
    def recent(self):
        """Valid observations, oldest first, regardless of ring position."""
        if self.steps < len(self.ring):
            return self.ring[:self.steps]
        i = self.steps % len(self.ring)
        return self.ring[i:] + self.ring[:i]

    def advance(self, observed, scale):
        check(self.steps < MAX_STEPS, "precision history step overflow")
        slot = self.steps % len(self.ring)
        new = self.ring[:slot] + (observed,) + self.ring[slot + 1:]
        return History(self.recipe, scale, self.steps + 1, new)

    def frozen(self):
        check(self.scale > 0., "a cold quantizer needs calibration before freezing")
        return self.recipe.fixed(self.scale).start()

    def as_record(self):
        return asdict(self)

    @classmethod
    def from_record(cls, record):
        exact(record, ("recipe", "scale", "steps", "ring"), "precision history")
        return cls(Recipe.from_record(record["recipe"]), record["scale"], record["steps"], record["ring"])
