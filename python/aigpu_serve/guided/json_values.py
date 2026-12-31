# SPDX-License-Identifier: Apache-2.0
"""Regular languages for complete, finite JSON scalar values."""

from __future__ import annotations

import json
import math

from ..errors import InvalidRequest, check, integer
from .expressions import characters, either, optional, repeat, sequence


LOW = -(1 << 63)
HIGH = (1 << 63) - 1
DIGIT = characters(("0", "9"))
POSITIVE = characters(("1", "9"))
HEX = characters(("0", "9"), ("a", "f"))
BOOLEAN = either("false", "true")


def quote(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _range(low, high):
    if low == high:
        return low
    return characters((low, high))


def _digits(low, high):
    """Partition a fixed-width decimal interval by its first digit."""
    if low == high:
        return low
    if len(low) == 1:
        return _range(low, high)
    if low[0] == high[0]:
        return sequence(low[0], _digits(low[1:], high[1:]))
    width = len(low) - 1
    start, end = int(low[0]), int(high[0])
    branches = []
    if low[1:] != "0" * width:
        branches.append(sequence(low[0], _digits(low[1:], "9" * width)))
        start += 1
    if high[1:] != "9" * width:
        branches.append(sequence(high[0], _digits("0" * width, high[1:])))
        end -= 1
    if start <= end:
        branches.append(sequence(_range(str(start), str(end)), repeat(DIGIT, width, width)))
    return either(*branches)


def _positive(low, high):
    """Unsigned nonzero interval with no leading zeros."""
    first, last = len(str(low)), len(str(high))
    if first == last:
        return _digits(str(low), str(high))
    branches = []
    if low != 10 ** (first - 1):
        branches.append(_digits(str(low), "9" * first))
        first += 1
    if high != 10 ** last - 1:
        branches.append(_digits("1" + "0" * (last - 1), str(high)))
        last -= 1
    if first <= last:
        branches.append(sequence(POSITIVE, repeat(DIGIT, first - 1, last - 1)))
    return either(*branches)


def integers(schema):
    """Signed 64-bit JSON integers satisfying every declared bound."""
    low = integer(schema.get("minimum", LOW), "minimum", LOW, HIGH)
    high = integer(schema.get("maximum", HIGH), "maximum", LOW, HIGH)
    if "exclusiveMinimum" in schema:
        low = max(low, integer(schema["exclusiveMinimum"], "exclusiveMinimum", LOW, HIGH) + 1)
    if "exclusiveMaximum" in schema:
        high = min(high, integer(schema["exclusiveMaximum"], "exclusiveMaximum", LOW, HIGH) - 1)
    check(low <= high, "integer schema has no allowed value")
    choices = []
    if low < 0:
        choices.append(sequence("-", _positive(max(1, -high), -low)))
    if low <= 0 <= high:
        choices.append("0")
    if high > 0:
        choices.append(_positive(max(1, low), high))
    return either(*choices)


def numbers():
    """A finite double-readable subset with optional decimal and exponent."""
    integral = either("0", sequence(POSITIVE, repeat(DIGIT, 0, 15)))
    decimal = sequence(".", repeat(DIGIT, 1, 16))
    exponent = sequence(characters("e", "E"), optional(characters("+", "-")), repeat(DIGIT, 1, 2))
    return sequence(optional("-"), integral, optional(decimal), optional(exponent))


def strings(schema):
    low = integer(schema.get("minLength", 0), "minLength", 0, 65536)
    high = None
    if "maxLength" in schema:
        high = integer(schema["maxLength"], "maxLength", low, 65536)
    # One repetition consumes one *decoded* Unicode scalar. Emit printable
    # scalars as UTF-8. Quotes, backslashes and controls require escapes.
    plain = characters((0, 31), '"', "\\", exclude=True)
    escaped = sequence("\\", characters('"', "\\", "/", "b", "f", "n", "r", "t"))
    control = sequence("\\u00", characters("0", "1"), HEX)
    return sequence('"', repeat(either(plain, escaped, control), low, high), '"')


def _kind(value):
    if value is None:
        return "null"
    if type(value) is bool:
        return "boolean"
    if type(value) is str:
        return "string"
    if type(value) is int:
        integer(value, "integer literal", LOW, HIGH)
        return "integer"
    if type(value) is float:
        check(math.isfinite(value), "nonfinite literal")
        return "number"
    raise InvalidRequest("only scalar JSON literals are supported")


def choices(schema):
    check(("enum" in schema) != ("const" in schema), "specify exactly one of enum and const")
    values = [schema["const"]] if "const" in schema else schema["enum"]
    check(type(values) is list and 1 <= len(values) <= 1024, "expected 1 to 1024 enum members")
    branches = []
    seen = set()
    for value in values:
        kind = _kind(value)
        wanted = schema.get("type", kind)
        check(wanted == kind or wanted == "number" and kind == "integer",
              "literal does not match declared type")
        # JSON Schema equates mathematically identical numeric values but
        # keeps booleans distinct from zero and one.
        key = ("number" if kind == "integer" else kind, value)
        check(key not in seen, "duplicate enum member")
        seen.add(key)
        branches.append(quote(value))
    return either(*branches)
