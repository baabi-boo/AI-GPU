# SPDX-License-Identifier: Apache-2.0
"""A single microbatch, including the global skip decision for each numerical phase."""

from __future__ import annotations

from dataclasses import dataclass

from ..replicated import buffers
from . import arithmetic
from .consensus import attempt, gradient_norm, layer_ratios
from .progress import Observation


@dataclass(frozen=True, slots=True)
class Proposal:
    slots: dict
    weights: dict
    observation: Observation


class Update:
    """Private host arrays for one in-flight attempt at one rank."""

    def __init__(self, optimizer, tx, state):
        self.layout = optimizer.layout
        self.reduce = optimizer.reduce
        self.tx = tx
        self.library = tx.group.session._api.path
        self.before = state.clock
        self.success = state.clock._next(self.layout.scale, self.layout.accumulation, False)
        self.prior = state._read(tx.budget)
        self.norm = None
        self.factor = 1.0
        self.rates = {}
        self.trust = {}

    def _result(self, status, values, weights=None, failures=()):
        if failures:
            after = self.before._next(self.layout.scale, self.layout.accumulation, True)
        else:
            after = self.success
        if weights is None:
            weights = arithmetic.weights(self.layout, values, self.library)
        info = Observation(status, self.before, after, self.norm, self.factor,
                           tuple(self.rates.items()), tuple(self.trust.items()), failures)
        return Proposal(values, weights, info)

    def _skip(self, failures):
        values = arithmetic.pending(self.layout, self.prior)
        return self._result("skipped", values, failures=failures)

    def _input(self, source, versions):
        local = self.reduce.input(self.tx.rank)
        raw = buffers.capture(source, local, versions, self.tx.budget)
        return arithmetic.unscale(raw, self.before.scale)

    def _directions(self, gradients):
        return arithmetic.propose(self.layout, self.prior, gradients,
                                  self.success.updates, self.factor)

    def _proposal(self, values, directions):
        arithmetic.apply(self.layout, values, directions, self.rates, self.trust)
        return arithmetic.weights(self.layout, values, self.library)

    def _apply(self, gradients):
        self.norm = gradient_norm(self.tx, gradients)
        if self.layout.clip is not None and self.norm > self.layout.clip:
            self.factor = self.layout.clip / self.norm
        self.rates = {name: rule.learning_rate(self.success.updates)
                      for name, rule in self.layout.parameters.items()}
        result, failures = attempt(self.tx, self.layout, "moments", self._directions, gradients)
        if failures:
            return self._skip(failures)
        values, directions = result
        self.trust = layer_ratios(self.tx, self.layout, self.prior, directions)
        weights, failures = attempt(self.tx, self.layout, "projection", self._proposal,
                                    values, directions)
        if failures:
            return self._skip(failures)
        return self._result("updated", values, weights)

    def run(self, gradients, versions):
        source, failures = attempt(self.tx, self.layout, "inputs", self._input, gradients, versions)
        if failures:
            return self._skip(failures)
        reduced = self.reduce._exchange(self.tx, source)
        gradients, failures = attempt(self.tx, self.layout, "accumulation", arithmetic.combine,
                                      self.layout, self.prior, reduced, self.before.pending)
        if failures:
            return self._skip(failures)
        if self.success.pending:
            values = arithmetic.pending(self.layout, self.prior, gradients)
            return self._result("accumulated", values)
        return self._apply(gradients)
