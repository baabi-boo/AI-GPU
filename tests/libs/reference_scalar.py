# SPDX-License-Identifier: Apache-2.0
"""Small independent scalar reverse-mode oracle for operator checks."""

from __future__ import annotations

import math


class Tape:
    def __init__(self):
        self.entries = []

    def leaf(self, value):
        return Variable(self, float(value), ())

    def pullback(self, values, seeds):
        for variable in self.entries:
            variable.grad = 0.
        for output, seed in zip(values, seeds, strict=True):
            if isinstance(output, Variable):
                output.grad += seed
        for output in reversed(self.entries):
            if output.grad:
                for source, derivative in output.edges:
                    source.grad += derivative*output.grad


class Variable:
    __slots__ = ("tape", "value", "edges", "grad")

    def __init__(self, tape, value, edges):
        self.tape = tape
        self.value = float(value)
        self.edges = edges
        self.grad = 0.
        tape.entries.append(self)

    def __float__(self):
        return self.value

    def unary(self, value, derivative):
        return Variable(self.tape, value, ((self, derivative),))

    def binary(self, other, value, first, second):
        if isinstance(other, Variable):
            if other.tape is not self.tape:
                raise ValueError("mixed derivative tapes")
            return Variable(self.tape, value, ((self, first), (other, second)))
        return self.unary(value, first)

    def __add__(self, other):
        return self.binary(other, self.value + float(other), 1., 1.)

    __radd__ = __add__

    def __neg__(self):
        return self.unary(-self.value, -1.)

    def __sub__(self, other):
        return self.binary(other, self.value - float(other), 1., -1.)

    def __rsub__(self, other):
        return self.unary(float(other) - self.value, -1.)

    def __mul__(self, other):
        return self.binary(other, self.value * float(other), float(other), self.value)

    __rmul__ = __mul__

    def __truediv__(self, other):
        ratio = self.value / float(other)
        return self.binary(other, ratio, 1 / float(other), -ratio / float(other))

    def __rtruediv__(self, other):
        ratio = float(other) / self.value
        return self.unary(ratio, -ratio / self.value)

    def sin(self):
        return self.unary(math.sin(self.value), math.cos(self.value))

    def cos(self):
        return self.unary(math.cos(self.value), -math.sin(self.value))

    def exp(self):
        result = math.exp(self.value)
        return self.unary(result, result)

    def sigmoid(self):
        return 1 / (1 + (-self).exp())
