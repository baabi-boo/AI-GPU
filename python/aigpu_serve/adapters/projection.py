# SPDX-License-Identifier: Apache-2.0
"""Low-rank projection routing for ragged prefill, decode and MoE dispatch."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..errors import NumericalError, ResourceLimit, check, state
from ..inventory import EMBEDDINGS
from .factors import Blend


@dataclass(frozen=True, slots=True)
class Segment:
    first: int
    stop: int
    blend: Blend | None

    @property
    def rows(self):
        return slice(self.first, self.stop)


class RowPlan:
    """Run-length encoded adapter ownership in current activation row order."""

    def __init__(self, groups):
        runs = []
        self.size = 0
        for count, blend in groups:
            state(count > 0, "empty adapter segment")
            begin = self.size
            self.size += count
            if runs and runs[-1].blend is blend:
                begin = runs.pop().first
            runs.append(Segment(begin, self.size, blend))
        self.segments = tuple(runs)
        self._ends = np.array([part.stop for part in runs], dtype=np.int64)
        self.active = tuple(run for run in runs if run.blend is not None)
        self.adapted = sum(run.stop - run.first for run in self.active)

    def select(self, indices):
        """Follow exact row indices, including repeated and nonmonotone entries."""
        state(isinstance(indices, np.ndarray) and indices.ndim == 1 and indices.dtype.kind in "iu",
              "expected row indices")
        if not len(indices):
            return RowPlan(())
        state(int(indices.min()) >= 0 and int(indices.max()) < self.size, "row out of range")
        if len(self.segments) == 1:
            return RowPlan(((len(indices), self.segments[0].blend),))
        owners = np.searchsorted(self._ends, indices, side="right")
        changes = np.flatnonzero(owners[1:] != owners[:-1]) + 1

        def intervals():
            start = 0
            for stop in changes:
                yield int(stop) - start, self.segments[owners[start]].blend
                start = int(stop)
            yield len(indices) - start, self.segments[owners[start]].blend

        return RowPlan(intervals())


@dataclass(slots=True)
class WorkStats:
    forwards: int = 0
    rows: int = 0
    projections: int = 0
    embedding_rows: int = 0
    expert_rows: int = 0
    logit_rows: int = 0
    products: int = 0
    multiply_adds: int = 0
    workspace_peak: int = 0
    latent_slices: int = 0


def _widths(count, rank, width, budget):
    # At most one rank panel and one corresponding output tile are live.
    available = budget // 4
    check(available > rank, "adapter workspace cannot hold one rank row and output", ResourceLimit)
    height = min(count, max(1, available // (rank + width)))
    return height, min(width, available // height - rank)


def _product(panel, factor, dest, scale, columns, stats):
    for start in range(0, dest.shape[1], columns):
        weight = factor[start:start + columns]
        delta = panel @ weight.T
        delta *= scale
        dest[:, start:start + len(weight)] += delta
        stats.workspace_peak = max(stats.workspace_peak, delta.nbytes + panel.nbytes)
        stats.multiply_adds += delta.size * panel.shape[1]
        stats.products += 1
        del delta


def _linear(inputs, output, update, start, budget, stats):
    pair = update.factors
    a = pair.a
    b = pair.b[start:start + output.shape[1]]
    rows, columns = _widths(len(inputs), pair.rank, len(b), budget)
    for first in range(0, len(inputs), rows):
        block = inputs[first:first + rows]
        panel = block @ a.T
        stats.multiply_adds += panel.size * block.shape[1]
        stats.products += 1
        _product(panel, b, output[first:first + rows], update.scale, columns, stats)
        del panel


def _gather(ids, output, update, budget, stats):
    pair = update.factors
    rows, columns = _widths(len(ids), pair.rank, output.shape[1], budget)
    a, b = pair.a, pair.b
    for first in range(0, len(ids), rows):
        panel = b[ids[first:first + rows]]
        _product(panel, a.T, output[first:first + rows], update.scale, columns, stats)
        stats.embedding_rows += len(panel)
        del panel


class RoutedWeights:
    """Project all rows through the base once, then add just their residuals."""

    def __init__(self, source, plan, workspace, stats):
        self.source = source
        self.config = source.config
        self.inventory = source.inventory
        self.storage = source.storage
        self.plan = plan
        self.workspace = workspace
        self.stats = stats

    def get(self, name):
        # Only layer norms, biases and routing corrections are fetched
        # directly. All adaptable projections must go through a row map.
        state(len(self.inventory[name].shape) == 1, "matrix access needs a row plan")
        return self.source.get(name)

    def for_rows(self, rows):
        plan = self.plan.select(rows)
        if not plan.active:
            return self.source
        return RoutedWeights(self.source, plan, self.workspace, self.stats)

    def gather(self, name, ids):
        state(name == EMBEDDINGS, "only token embeddings can be gathered")
        result = self.source.gather(name, ids)
        state(len(result) == self.plan.size, "embedding row map mismatch")
        ids = np.asarray(ids)
        with np.errstate(over="ignore", invalid="ignore"):
            for run in self.plan.active:
                for update in run.blend.updates(name.removesuffix(".weight")):
                    if update.scale != 0:
                        _gather(ids[run.rows], result[run.rows], update, self.workspace, self.stats)
        check(np.isfinite(result).all(), "nonfinite adapter embeddings", NumericalError)
        return result

    def linear(self, prefix, x, *, start=0, stop=None):
        state(len(x) == self.plan.size, "projection row map mismatch")
        result = self.source.linear(prefix, x, start=start, stop=stop)
        if not result.size:
            return result
        changed = False
        with np.errstate(over="ignore", invalid="ignore"):
            for run in self.plan.active:
                for update in run.blend.updates(prefix):
                    if update.scale == 0:
                        continue
                    _linear(x[run.rows], result[run.rows], update, start, self.workspace, self.stats)
                    self.stats.projections += 1
                    changed = True
                    if ".experts." in prefix:
                        self.stats.expert_rows += run.stop - run.first
                    if prefix == "lm_head":
                        self.stats.logit_rows += run.stop - run.first
        if changed:
            check(np.isfinite(result).all(), f"nonfinite adapted projection {prefix}", NumericalError)
        return result
