# SPDX-License-Identifier: Apache-2.0
"""Parse a bounded full-match regex subset without a backtracking matcher."""

from __future__ import annotations

import string

from ..errors import InvalidRequest, ResourceLimit, check, integer
from ..tokenizer import text
from .expressions import Scalar, characters, either, literal, repeat, sequence


_DIGITS = ("0", "9")
_SETS = {
    "d": (_DIGITS,),
    "w": (_DIGITS, ("a", "z"), ("A", "Z"), "_"),
    "s": tuple(" \t\n\r\v\f"),
}
_CONTROLS = {"n": "\n", "t": "\t", "r": "\r", "f": "\f", "v": "\v", "a": "\a"}
_RADIX = {"x": 2, "u": 4, "U": 8}
_HEX = frozenset("0123456789abcdefABCDEF")
_ESCAPABLE = frozenset(string.punctuation + " ")


class _Reader:
    def __init__(self, source, max_depth):
        self.source = source
        self.cursor = 0
        self.max_depth = max_depth

    def _error(self, message):
        raise InvalidRequest(f"invalid guided pattern at character {self.cursor}: {message}")

    def _peek(self):
        return self.source[self.cursor] if self.cursor < len(self.source) else None

    def _pop(self):
        value = self._peek()
        if value is None:
            self._error("unexpected end")
        self.cursor += 1
        return value

    def _eat(self, value):
        if self.source.startswith(value, self.cursor):
            self.cursor += len(value)
            return True
        return False

    def _expect(self, value):
        if not self._eat(value):
            self._error(f"expected {value!r}")

    def parse(self):
        self._eat("^")
        result = self._choice(0)
        self._eat("$")
        if self._peek() is not None:
            self._error("unexpected closing group or internal anchor")
        return result

    def _choice(self, depth):
        check(depth <= self.max_depth, "guided pattern group depth limit", ResourceLimit)
        branches = [self._parts(depth)]
        while self._eat("|"):
            branches.append(self._parts(depth))
        return either(*branches)

    def _parts(self, depth):
        parts = []
        run = []

        def flush():
            if run:
                parts.append(literal("".join(run)))
                run.clear()

        while self._peek() not in (None, "|", ")", "$"):
            item = self._atom(depth)
            if self._peek() in ("?", "*", "+", "{"):
                flush()
                parts.append(self._quantify(item))
            elif isinstance(item, str):
                run.append(item)
            else:
                flush()
                parts.append(item)
        flush()
        return sequence(*parts)

    def _atom(self, depth):
        value = self._pop()
        if value == "(":
            if self._eat("?") and not self._eat(":"):
                self._error("only ordinary and non-capturing groups are supported")
            node = self._choice(depth + 1)
            self._expect(")")
            return node
        if value == "[":
            return self._class()
        if value == ".":
            return characters("\n", exclude=True)
        if value == "\\":
            return self._escape(False)
        if value in "^?*+{}]":
            self._error("escape literal metacharacters or give a single quantifier")
        return value

    def _integer(self):
        start = self.cursor
        while self._peek() is not None and self._peek() in "0123456789":
            self.cursor += 1
        if self.cursor == start or self.cursor - start > 5:
            self._error("expected a bounded decimal repetition count")
        return int(self.source[start:self.cursor])

    def _quantify(self, item):
        marker = self._pop()
        if marker == "?":
            return repeat(item, 0, 1)
        if marker in ("*", "+"):
            return repeat(item, int(marker == "+"))
        minimum = self._integer()
        maximum = minimum
        if self._eat(","):
            maximum = None if self._peek() == "}" else self._integer()
        self._expect("}")
        if maximum is not None and minimum > maximum:
            self._error("descending repetition limits")
        return repeat(item, minimum, maximum)

    def _escape(self, in_class):
        value = self._pop()
        if value in _ESCAPABLE:
            return value
        if value in _CONTROLS:
            return _CONTROLS[value]
        if value == "b" and in_class:
            return "\b"
        if value.isascii() and value.lower() in _SETS:
            return characters(*_SETS[value.lower()], exclude=value.isupper())
        if value in _RADIX:
            width = _RADIX[value]
            encoded = self.source[self.cursor:self.cursor + width]
            if len(encoded) != width or not set(encoded) <= _HEX:
                self._error("invalid hexadecimal escape")
            point = int(encoded, 16)
            if 0xd800 <= point <= 0xdfff or point > 0x10ffff:
                self._error("not a Unicode scalar")
            self.cursor += width
            return chr(point)
        self._error("unsupported escape")

    def _element(self):
        if self._eat("\\"):
            return self._escape(True)
        if self._peek() == "[":
            self._error("nested character classes are unsupported")
        return self._pop()

    def _class(self):
        inverted = self._eat("^")
        items = []
        while not items or self._peek() != "]":
            if self._peek() is None:
                self._error("unterminated character class")
            if any(self.source.startswith(pair, self.cursor) for pair in ("&&", "--", "~~", "||")):
                self._error("set operations are unsupported")
            left = self._element()
            if self._peek() == "-" and not self.source.startswith("-]", self.cursor):
                self.cursor += 1
                right = self._element()
                if not isinstance(left, str) or not isinstance(right, str):
                    self._error("range endpoints must be individual characters")
                if ord(left) > ord(right):
                    self._error("reversed character range")
                items.append((left, right))
            elif isinstance(left, Scalar):
                items.extend(left.ranges)
            else:
                items.append(left)
        self._expect("]")
        return characters(*items, exclude=inverted)


def pattern(source, *, max_bytes=8192, max_depth=32):
    """Return an expression for a full match, with ASCII shorthand classes."""
    max_bytes = integer(max_bytes, "pattern byte limit", 1, 1 << 20)
    max_depth = integer(max_depth, "pattern nesting limit", 1, 64)
    source = text(source, "guided pattern", maximum=max_bytes, empty=True)
    return _Reader(source, max_depth).parse()
