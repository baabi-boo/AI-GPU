# SPDX-License-Identifier: Apache-2.0
"""Sparse arithmetic on distinct, sorted rows, independent of transport and publication."""

from __future__ import annotations

import math

import numpy as np

from ..training.arithmetic import NumericalIssue
from ..training.rules import AdamW, Lion, SGD
from .rules import AdaGrad


def _rounded(stage, values):
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        result = np.asarray(values, dtype=np.float32, order="C")
    if not np.all(np.isfinite(result)):
        raise NumericalIssue("rows", stage)
    return result


def _squared(values):
    return np.einsum("ij,ij->i", values, values, optimize=False)


def _bias(beta, visits):
    if not beta:
        return 1.0
    return -np.expm1(visits[:, None].astype(np.float64) * math.log(beta))


def _project(weights, radius):
    if radius is None:
        return weights
    norm = np.sqrt(_squared(weights))
    over = norm > radius
    weights[over] *= (radius / norm[over])[:, None]
    return weights


class _Rows:
    """Operate on a private host capture, never on the previous board allocations."""

    def __init__(self, policy, fields, gradient, rate, factor):
        self.policy = policy
        self.fields = fields
        self.rows = gradient.local
        self.rate = rate
        self.master = self.read("master")
        self.gradient = gradient.values.astype(np.float64) * factor
        self.visits = fields["visits"][self.rows] + np.uint64(1)

    def read(self, slot):
        return self.fields[slot][self.rows].astype(np.float64)

    def store(self, slot, values):
        # Later stages use the next *stored* moments, including
        # underflow, so a restart does not require hidden precision.
        rounded = _rounded(slot, values)
        self.fields[slot][self.rows] = rounded
        return rounded.astype(np.float64)

    def accumulated(self, increment):
        previous = self.read("accumulator")
        current = self.store("accumulator", previous + increment)
        return previous, current

    def adagrad(self, rule):
        if rule.rowwise:
            increment = _squared(self.gradient) / self.gradient.shape[1]
        else:
            increment = np.square(self.gradient)
        _, current = self.accumulated(increment)
        denominator = np.sqrt(current) + rule.epsilon
        if rule.rowwise:
            denominator = denominator[:, None]
        return self.gradient / denominator

    def ftrl(self, rule):
        previous, current = self.accumulated(np.square(self.gradient))
        root = np.sqrt(current)
        # Rationalize the difference of square roots. No contribution
        # from a coordinate whose accumulator did not change.
        total = root + np.sqrt(previous)
        delta = np.zeros_like(root)
        np.divide(current - previous, total, out=delta, where=total > 0)
        z = self.read("linear") + self.gradient - (delta / self.rate) * self.master
        z = self.store("linear", z)
        penalty = (rule.beta + root) / self.rate + rule.l2
        excess = np.maximum(np.abs(z) - rule.l1, 0)
        return -np.sign(z) * excess / penalty

    def sgd(self, rule):
        decay = self.policy.decay * self.master
        gradient = self.gradient if rule.decoupled else self.gradient + decay
        if not rule.momentum:
            return gradient
        current = rule.momentum * self.read("velocity")
        current += (1 - rule.dampening) * gradient
        # First use of each *row* skips dampening even when other
        # rows have been active for many global updates.
        fresh = self.visits == 1
        current[fresh] = gradient[fresh]
        stored = self.store("velocity", current)
        return gradient + rule.momentum * stored if rule.nesterov else stored

    def adam(self, rule):
        first = rule.beta1 * self.read("first")
        second = rule.beta2 * self.read("second")
        first += (1 - rule.beta1) * self.gradient
        second += (1 - rule.beta2) * np.square(self.gradient)
        first = self.store("first", first)
        second = self.store("second", second)
        if rule.amsgrad:
            second = self.store("maximum", np.maximum(second, self.read("maximum")))
        denominator = np.sqrt(second / _bias(rule.beta2, self.visits)) + rule.epsilon
        return (first / _bias(rule.beta1, self.visits)) / denominator

    def lion(self, rule):
        momentum = self.read("velocity")
        sign = np.sign(rule.beta1 * momentum + (1 - rule.beta1) * self.gradient)
        self.store("velocity", rule.beta2 * momentum + (1 - rule.beta2) * self.gradient)
        return sign

    def weights(self):
        method = self.policy.method
        if type(method) is AdaGrad:
            direction = self.adagrad(method)
        elif type(method) is SGD:
            direction = self.sgd(method)
            if not method.decoupled:
                return self.master - self.rate * direction
        elif type(method) is AdamW:
            direction = self.adam(method)
        elif type(method) is Lion:
            direction = self.lion(method)
        else:
            return self.ftrl(method)
        # Apply decoupled decay before subtracting the update. If
        # decay eliminates the old master, a much smaller direction
        # must still survive rounding.
        retained = self.master * (1 - self.rate * self.policy.decay)
        return retained - self.rate * direction

    def write(self, step):
        result = _project(self.weights(), self.policy.max_norm)
        self.store("master", result)
        self.fields["visits"][self.rows] = self.visits
        self.fields["last"][self.rows] = step


def propose(policy, fields, gradient, step, rate, factor):
    """Modify one candidate capture in place. Discard the entire candidate after any failure."""
    if gradient.size:
        with np.errstate(under="ignore"):
            _Rows(policy, fields, gradient, rate, factor).write(step)
