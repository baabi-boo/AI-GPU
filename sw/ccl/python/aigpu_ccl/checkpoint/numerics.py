# SPDX-License-Identifier: Apache-2.0
"""Exact component arithmetic for comparing raw checkpoint values without dtype casts."""

from __future__ import annotations

from dataclasses import dataclass
import math
from numbers import Real

import numpy as np

from aigpu_drm.tensor import Scalar
from aigpu_drm.tensor.schema import sorted_items

from .._util import instance, integer
from .catalog import MAX_U64


def _magnitude(value, name):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise TypeError(f"{name} must be a real number")
    if value < 0:
        raise ValueError(f"{name} must be nonnegative")
    result = float(value)
    if not math.isfinite(result) or (result == 0 and value != 0):
        raise ValueError(f"{name} is outside the binary64 range")
    return result


@dataclass(frozen=True, slots=True)
class Tolerance:
    """Pass a finite pair by absolute plus relative allowance or a ULP cap.

    The reference is the left snapshot. Complex numbers are checked
    component by component. With a numerical rule NaNs fail by default,
    including two NaNs with identical storage.
    """

    absolute: float = 0.0
    relative: float = 0.0
    ulps: int = 0
    equal_nan: bool = False
    signed_zero: bool = False

    def __post_init__(self):
        for name in ("absolute", "relative"):
            object.__setattr__(self, name, _magnitude(getattr(self, name), name))
        object.__setattr__(self, "ulps", integer(self.ulps, "ULP allowance", MAX_U64))
        for name in ("equal_nan", "signed_zero"):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")


def _rule(value):
    return None if value is None else instance(value, Tolerance, "field tolerance")


@dataclass(frozen=True, slots=True, init=False)
class Rules:
    """Default and field-specific floating point checks. None selects exact storage bits."""

    default: Tolerance | None
    fields: tuple[tuple[str, Tolerance | None], ...]
    samples: int

    def __init__(self, default=None, *, fields=None, samples=4):
        entries = () if fields is None else sorted_items(fields)
        choices = tuple((name, _rule(value)) for name, value in entries)
        object.__setattr__(self, "default", _rule(default))
        object.__setattr__(self, "fields", choices)
        object.__setattr__(self, "samples", integer(samples, "samples per field", 64))

    def resolve(self, placement):
        result = {name: self.default if field.scalar in _FORMATS else None
                  for name, field in placement.items()}
        for name, value in self.fields:
            if name not in placement:
                raise ValueError(f"no checkpoint field named {name!r}")
            if value is not None and placement[name].scalar not in _FORMATS:
                raise ValueError(f"field {name!r} requires exact bits")
            result[name] = value
        return result


@dataclass(frozen=True, slots=True)
class _Format:
    exponent: int
    fraction: int
    components: int = 1
    finite_only: bool = False

    @property
    def sign(self):
        return 1 << (self.exponent + self.fraction)

    @property
    def special(self):
        # E4M3FN has one NaN code per sign and no infinities.
        if self.finite_only:
            return self.sign - 1
        return self.sign - (1 << self.fraction)

    @property
    def unit(self):
        # An integer count of the least positive subnormal represents
        # every finite component exactly, including binary64 extremes.
        bias = (1 << (self.exponent - 1)) - 1
        return 1 << (self.fraction + bias - 1)

    def decode(self, key):
        """Convert a finite signed ULP index to signed subnormal units."""
        if key < 0:
            return -self.decode(-key)
        power = key >> self.fraction
        if not power:
            return key
        one = 1 << self.fraction
        return (one | (key & (one - 1))) << (power - 1)


_FORMATS = {
    Scalar.E4M3FN: _Format(4, 3, finite_only=True),
    Scalar.E5M2: _Format(5, 2),
    Scalar.BF16: _Format(8, 7),
    Scalar.F16: _Format(5, 10),
    Scalar.F32: _Format(8, 23),
    Scalar.F64: _Format(11, 52),
    Scalar.C64: _Format(8, 23, 2),
    Scalar.C128: _Format(11, 52, 2),
}

_SIGNED = (Scalar.I8, Scalar.I16, Scalar.I32, Scalar.I64)


@dataclass(frozen=True, slots=True)
class Decision:
    reason: str | None
    absolute: int | None = None
    reference: int | None = None
    ulps: int | None = None
    zero_sign: bool = False
    special: bool = False


class Arithmetic:
    """Resolve a policy once for a field. Arithmetic after setup uses only integers."""

    def __init__(self, scalar, rule):
        self.scalar = scalar
        self.spec = _FORMATS.get(scalar)
        self.rule = rule
        self.components = self.spec.components if self.spec else 1
        self.unit = self.spec.unit if self.spec else 1
        self.width = scalar.width // self.components
        self.dtype = np.dtype(f"<u{self.width}")
        self.sign = 1 << (8 * self.width - 1)
        if rule is not None:
            if self.spec is None:
                raise ValueError("numerical comparisons require a floating-point field")
            whole, scale = rule.absolute.as_integer_ratio()
            coefficient, relative_scale = rule.relative.as_integer_ratio()
            # Binary64 denominators are powers of two. Cross-multiply
            # once so neither rounding nor overflow can change a tie.
            self.scale = max(scale, relative_scale)
            self.allowance = whole * (self.scale // scale) * self.unit
            self.proportion = coefficient * (self.scale // relative_scale)

    def candidates(self, left, right):
        """Equal finite bit patterns need no scalar work. Preserve all special values."""
        selected = left != right
        if self.spec is not None:
            for side in (left, right):
                selected |= (side & (self.sign - 1)) >= self.spec.special
        return np.flatnonzero(selected)

    def _index(self, value):
        if self.spec is None:
            if self.scalar in _SIGNED and value >= self.sign:
                return value - (self.sign << 1)
            return value
        return self.sign - value if value >= self.sign else value

    def _special(self, a, b):
        if self.rule is None:
            return None if a == b else "bits"
        first = self.spec.special + int(not self.spec.finite_only)
        if abs(a) >= first or abs(b) >= first:
            if self.rule.equal_nan and abs(a) >= first and abs(b) >= first:
                return None
            return "nan"
        return None if a == b else "infinity"

    def _finite(self, left, right, delta, reference, ulps, opposite):
        if self.rule is None:
            return None if left == right else "bits"
        if opposite and self.rule.signed_zero:
            return "zero-sign"
        if (ulps <= self.rule.ulps
                or delta * self.scale <= self.allowance + self.proportion * reference):
            return None
        return "tolerance"

    def check(self, left, right):
        """Compare two unsigned component encodings, recording even tolerated changes."""
        a, b = self._index(left), self._index(right)
        if self.spec is None:
            reason = None if left == right else "bits"
            if self.scalar is Scalar.BOOL:
                # The storage API admits arbitrary raw boolean bytes.
                return Decision(reason)
            return Decision(reason, abs(a - b), abs(a))
        if abs(a) >= self.spec.special or abs(b) >= self.spec.special:
            return Decision(self._special(a, b), special=True)
        first = self.spec.decode(a)
        delta = abs(first - self.spec.decode(b))
        reference = abs(first)
        ulps = abs(a - b)
        opposite = a == b == 0 and left != right
        reason = self._finite(left, right, delta, reference, ulps, opposite)
        return Decision(reason, delta, reference, ulps, opposite)
