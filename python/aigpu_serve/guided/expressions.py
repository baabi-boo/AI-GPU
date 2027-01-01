# SPDX-License-Identifier: Apache-2.0
"""Regular string languages over Unicode scalar values."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import InvalidRequest, ResourceLimit, check, integer
from ..tokenizer import text


@dataclass(frozen=True, slots=True)
class Literal:
    data: bytes


@dataclass(frozen=True, slots=True)
class Scalar:
    ranges: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class Sequence:
    parts: tuple[Expression, ...]


@dataclass(frozen=True, slots=True)
class Alternative:
    parts: tuple[Expression, ...]


@dataclass(frozen=True, slots=True)
class Repeat:
    part: Expression
    minimum: int
    maximum: int | None


Expression = Literal | Scalar | Sequence | Alternative | Repeat
EMPTY = Literal(b"")
SCALARS = ((0, 0xd7ff), (0xe000, 0x10ffff))


def literal(value):
    """Match exactly this text, including any embedded control characters."""
    return Literal(text(value, "literal", empty=True).encode("utf-8"))


def _point(value):
    if isinstance(value, str):
        check(len(value) == 1, "expected one Unicode character")
        value = ord(value)
    return integer(value, "code point", 0, 0x10ffff)


def _intervals(items):
    result = []
    for item in items:
        check(len(result) < 8192, "character class too large", ResourceLimit)
        if isinstance(item, tuple):
            check(len(item) == 2, "expected an inclusive character range")
            first, last = map(_point, item)
        else:
            first = last = _point(item)
        check(first <= last, "backwards character range")
        result.append((first, last))
    result.sort()
    return result


def _clip(intervals, first, last, exclude):
    """Yield disjoint runs inside one continuous region of scalar values."""
    cursor = first
    for low, high in intervals:
        if high < cursor:
            continue
        if low > last:
            break
        low = max(low, cursor)
        high = min(high, last)
        if exclude:
            if cursor < low:
                yield cursor, low - 1
        else:
            yield low, high
        cursor = high + 1
    if exclude and cursor <= last:
        yield cursor, last


def characters(*items, exclude=False):
    """Union or complement of individual characters and inclusive ranges."""
    check(type(exclude) is bool, "exclude must be boolean")
    intervals = _intervals(items)
    result = []
    for first, last in SCALARS:
        for low, high in _clip(intervals, first, last, exclude):
            if result and result[-1][1] + 1 == low:
                result[-1] = result[-1][0], high
            else:
                result.append((low, high))
    check(result, "empty character class")
    return Scalar(tuple(result))


def _expression(part):
    if isinstance(part, str):
        return literal(part)
    if isinstance(part, Expression):
        return part
    raise InvalidRequest("expected a string or a regular language expression")


def sequence(*parts):
    """Concatenate in order. An empty sequence denotes the empty string."""
    values = tuple(_expression(part) for part in parts)
    if not values:
        return EMPTY
    return values[0] if len(values) == 1 else Sequence(values)


def either(*parts):
    """Match any one of the alternatives."""
    values = tuple(_expression(part) for part in parts)
    check(values, "no alternatives")
    return values[0] if len(values) == 1 else Alternative(values)


def repeat(part, minimum=0, maximum=None):
    low = integer(minimum, "minimum repetitions", 0, 65536)
    high = None if maximum is None else integer(maximum, "maximum repetitions", low, 65536)
    return Repeat(_expression(part), low, high)


def optional(part):
    return repeat(part, 0, 1)


def separated(part, separator, minimum, maximum):
    """A bounded list, with separators only between successive items."""
    low = integer(minimum, "minimum items", 0, 65536)
    high = None if maximum is None else integer(maximum, "maximum items", low, 65536)
    if high == 0:
        return EMPTY
    tail = repeat(sequence(separator, part), max(0, low - 1), None if high is None else high - 1)
    group = sequence(part, tail)
    return group if low else optional(group)


def _byte_ranges(lo, hi):
    """Partition an equal-width, contiguous interval into UTF-8 byte rectangles.

    Continuation bytes are radix-64 digits. Only the first and last
    group can be partial. The scalar intervals supplied by utf8_paths
    split at surrogates and encoding-size boundaries.
    """
    if len(lo) == 1:
        yield ((lo[0], hi[0]),)
        return
    width = len(lo) - 1
    full = ((0x80, 0xbf),) * width
    if lo[0] == hi[0]:
        for suffix in _byte_ranges(lo[1:], hi[1:]):
            yield ((lo[0], lo[0]), *suffix)
        return
    first, last = lo[0], hi[0]
    if lo[1:] != b"\x80" * width:
        for suffix in _byte_ranges(lo[1:], b"\xbf" * width):
            yield ((first, first), *suffix)
        first += 1
    if hi[1:] != b"\xbf" * width:
        for suffix in _byte_ranges(b"\x80" * width, hi[1:]):
            yield ((last, last), *suffix)
        last -= 1
    if first <= last:
        yield ((first, last), *full)


def utf8_paths(scalar):
    for low, high in scalar.ranges:
        for boundary in (0x7f, 0x7ff, 0xffff, 0x10ffff):
            if low > boundary:
                continue
            end = min(high, boundary)
            yield from _byte_ranges(chr(low).encode(), chr(end).encode())
            if end == high:
                break
            low = end + 1
