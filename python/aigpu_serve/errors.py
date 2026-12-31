# SPDX-License-Identifier: Apache-2.0
"""Typed errors for admission, execution and resource handling."""

from __future__ import annotations

import math
from numbers import Integral, Real

import numpy as np


class ServingError(Exception):
    """A request or model error with a stable machine-readable category."""

    code = "execution_error"
    status = 500

    def as_record(self):
        return {"message": str(self), "type": self.code, "code": self.code}


class InvalidRequest(ServingError, ValueError):
    code = "invalid_request"
    status = 400


class InvalidModel(ServingError, ValueError):
    code = "invalid_model"
    status = 422


class ResourceLimit(ServingError):
    code = "capacity_exceeded"
    status = 429


class Conflict(ServingError):
    code = "conflict"
    status = 409


class NotFound(ServingError):
    code = "not_found"
    status = 404


class Closed(ServingError):
    code = "closed"
    status = 503


class StateError(ServingError, RuntimeError):
    code = "invalid_state"


class NumericalError(ServingError, ArithmeticError):
    code = "nonfinite"


def check(condition, message, error=InvalidRequest):
    if not condition:
        raise error(message)


def state(condition, message):
    if not condition:
        raise StateError(message)


def integer(value, name, minimum=0, maximum=(1 << 63) - 1):
    check(isinstance(value, Integral) and not isinstance(value, (bool, np.bool_)),
          f"{name} must be an integer")
    value = int(value)
    check(minimum <= value <= maximum, f"{name} must be between {minimum} and {maximum}")
    return value


def number(value, name, minimum=-math.inf, maximum=math.inf):
    check(isinstance(value, Real) and not isinstance(value, (bool, np.bool_)),
          f"{name} must be a real number")
    try:
        value = float(value)
    except OverflowError as exc:
        raise InvalidRequest(f"{name} out of range") from exc
    check(math.isfinite(value) and minimum <= value <= maximum, f"invalid {name}")
    return value


def boolean(value, name):
    check(type(value) is bool, f"{name} must be boolean")
    return value


def identifier(value, name="identifier", limit=256):
    check(isinstance(value, str) and 0 < len(value) <= limit and value.isprintable(),
          f"{name} must be printable text up to {limit} characters")
    return value


def tokens(values, vocab, *, limit, empty=False, name="tokens"):
    check(not isinstance(values, (str, bytes, dict)), f"{name} must be an integer sequence")
    try:
        iterator = iter(values)
    except TypeError as exc:
        raise InvalidRequest(f"{name} must be iterable") from exc
    result = []
    for v in iterator:
        check(len(result) < limit, f"{name} exceeds {limit} entries")
        result.append(integer(v, name, 0, vocab - 1))
    check(result or empty, f"empty {name}")
    return tuple(result)


def array(value, shape, name, *, exact_dtype=None, finite=True):
    check(isinstance(value, np.ndarray), f"{name} must be a NumPy array")
    check(value.shape == tuple(shape), f"{name}: expected shape {tuple(shape)}, got {value.shape}")
    if exact_dtype is not None:
        check(value.dtype == np.dtype(exact_dtype), f"{name} must be {np.dtype(exact_dtype)}")
    else:
        check(value.dtype.kind == "f" and value.dtype.itemsize in (2, 4, 8), f"{name} must be floating point")
    if finite:
        check(np.isfinite(value).all(), f"{name} contains NaN or infinity", NumericalError)
    return value


def readonly(value):
    result = value.view()
    result.flags.writeable = False
    return result
