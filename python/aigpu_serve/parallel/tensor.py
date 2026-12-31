# SPDX-License-Identifier: Apache-2.0
"""Model-parallel affine transforms and vocabulary lookup over host collectives."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np

from ..errors import (InvalidModel, ResourceLimit, array, check, integer, readonly, state)
from ..inventory import EMBEDDINGS, HEAD
from ..layers import activation, finite
from ..parameters import ParameterSource
from .links import Fabric
from .mesh import Interval, partition
from .placement import Layout


@dataclass(frozen=True, slots=True)
class LogitShard:
    rank: int
    columns: Interval
    values: np.ndarray

    @property
    def rows(self):
        return self.values.shape[0]


@dataclass(frozen=True, slots=True)
class VocabularyTop:
    ids: np.ndarray
    logits: np.ndarray


def distributed_topk(shards, k):
    """Exact merge of local top-k candidates, with smaller global IDs first."""
    check(isinstance(shards, (list, tuple)) and 0 < len(shards) <= 128,
          "expected vocabulary shards")
    count = integer(k, "top-k", 1)
    candidates, scores = [], []
    start = rows = None
    for shard in shards:
        check(isinstance(shard, LogitShard), "expected a vocabulary shard")
        if start is None:
            start = shard.columns.start
            rows = shard.rows
        check(shard.columns.start == start, "vocabulary shards have gaps or overlaps")
        values = array(shard.values, (rows, len(shard.columns)), "shard logits", exact_dtype=np.float32)
        order = np.argsort(-values, axis=1, kind="stable")[:, :count]
        scores.append(np.take_along_axis(values, order, axis=1))
        candidates.append(order + start)
        start = shard.columns.stop
    check(count <= start - shards[0].columns.start, "top-k exceeds vocabulary range")
    kept = np.concatenate(scores, axis=1)
    ids = np.concatenate(candidates, axis=1)
    order = np.argsort(-kept, axis=1, kind="stable")[:, :count]
    return VocabularyTop(readonly(np.take_along_axis(ids, order, axis=1)),
                         readonly(np.take_along_axis(kept, order, axis=1)))


class TensorOps:
    """Read checkpoint rows on demand and execute the exact rank-local GEMMs.

    Linear weights are [output, input]. A row slice therefore partitions
    outputs. An input slice produces partial sums and adds a single bias
    after reduction. Feed-forward shards never gather the intermediate.
    """

    def __init__(self, weights, layout, fabric):
        check(isinstance(weights, ParameterSource), "expected decoder weights")
        check(isinstance(layout, Layout) and layout.config == weights.config,
              "wrong weight layout for decoder")
        check(isinstance(fabric, Fabric) and fabric.mesh == layout.mesh, "wrong CCL mesh")
        self.weights = weights
        self.layout = layout
        self.fabric = fabric
        self.inventory = weights.inventory
        self.config = weights.config
        self.storage = weights.storage
        self.multiplies = Counter()
        self.lookups = Counter()
        self.fragments = Counter()

    def _budget(self, rows, width, label):
        check(rows * width * 4 <= self.storage.output_bytes, f"{label} exceeds decoder output limit",
              ResourceLimit)

    def _replicated_budget(self, group, rows, width):
        nbytes = rows * width * 4
        limits = self.fabric.transport
        check(nbytes <= limits.rank_bytes and len(group) * nbytes <= limits.total_bytes,
              "replicated projection exceeds collective budget", ResourceLimit)

    def _matrix(self, prefix):
        spec = self.inventory[prefix + ".weight"]
        check(len(spec.shape) == 2, "expected a projection", InvalidModel)
        return spec

    def _inputs(self, hidden, width):
        check(isinstance(hidden, np.ndarray) and hidden.ndim == 2, "expected a token matrix")
        return array(hidden, (len(hidden), width), "activations", exact_dtype=np.float32)

    def _record(self, rank, tokens, inputs, outputs):
        if tokens * inputs * outputs:
            self.multiplies[rank] += tokens * inputs * outputs
            self.fragments[rank] += 1

    def snapshot(self):
        return [{"rank": rank, "macs": self.multiplies[rank], "projections": self.fragments[rank],
                 "embedding_rows": self.lookups[rank]} for rank in range(self.layout.mesh.size)]

    def embedding(self, ids):
        keys = np.asarray(ids)
        check(keys.ndim == 1 and keys.dtype.kind in "iu" and
              np.all(keys >= 0) and np.all(keys < self.config.vocab), "invalid token IDs")
        count = len(keys)
        self._budget(count, self.config.hidden, "embedding result")
        world = self.layout.group(self.inventory[EMBEDDINGS])
        self._replicated_budget(world, count, self.config.hidden)
        parts = []
        for rank, span in zip(world.ranks, partition(self.config.vocab, len(world))):
            mask = (keys >= span.start) & (keys < span.stop)
            found = keys[mask]
            local = np.zeros((count, self.config.hidden), np.float32)
            if found.size:
                local[mask] = self.weights.gather(EMBEDDINGS, found)
                self.lookups[rank] += len(found)
            parts.append(local)
        return self.fabric.sum(world, parts, "token_embeddings")

    def _output_parts(self, prefix, spec, hidden, region):
        group = self.layout.group(spec)
        self._inputs(hidden, spec.shape[1])
        for rank, block in zip(group.ranks, partition(spec.shape[0], len(group))):
            lo = min(region.stop, max(region.start, block.start))
            hi = max(lo, min(region.stop, block.stop))
            part = self.weights.linear(prefix, hidden, start=lo, stop=hi)
            self._record(rank, len(hidden), spec.shape[1], hi - lo)
            yield rank, Interval(lo, hi), part

    def output_parallel(self, prefix, hidden):
        spec = self._matrix(prefix)
        self._budget(len(hidden), spec.shape[0], "gathered projection")
        world = self.layout.group(spec)
        self._replicated_budget(world, len(hidden), spec.shape[0])
        span = Interval(0, spec.shape[0])
        pieces = [out for _, _, out in self._output_parts(prefix, spec, hidden, span)]
        return self.fabric.concat(world, pieces, prefix)

    def _input_parallel(self, prefix, spec, shards, group):
        rows, width = spec.shape
        parts = partition(width, len(group))
        state(len(shards) == len(group), "incomplete reduction operands")
        n = len(shards[0])
        self._budget(n, rows, "reduced projection")
        for part, data in zip(parts, shards):
            array(data, (n, len(part)), "input fragment", exact_dtype=np.float32)
        # Traverse output tiles once. Capping the collective width here
        # bounds temporary partials independently of the weight row cache.
        output = np.empty((n, rows), dtype=np.float32)
        if n == 0:
            return output
        settings = self.fabric.transport
        per_lane = min(settings.rank_bytes, settings.total_bytes // len(group))
        max_rows = per_lane // (n * 4)
        check(max_rows > 0, "one projection column exceeds transport budget", ResourceLimit)
        bias_name = prefix + ".bias"
        bias = self.weights.get(bias_name) if bias_name in self.weights else None
        with np.errstate(over="ignore", invalid="ignore"):
            for offset, matrix in self.weights.tiles(spec.name):
                for start in range(0, len(matrix), max_rows):
                    block = matrix[start:start + max_rows]
                    tile = slice(offset + start, offset + start + len(block))
                    fragments = []
                    for rank, part, data in zip(group.ranks, parts, shards):
                        partial = data @ block[:, part.slice].T
                        finite(partial, "rank projection")
                        self._record(rank, n, len(part), len(block))
                        fragments.append(partial)
                    combined = self.fabric.sum(group, fragments, prefix)
                    if bias is not None:
                        combined += bias[tile]
                    output[:, tile] = finite(combined, "reduced projection")
        return output

    def input_parallel(self, prefix, hidden):
        spec = self._matrix(prefix)
        group = self.layout.group(spec)
        self._inputs(hidden, spec.shape[1])
        regions = partition(spec.shape[1], len(group))
        return self._input_parallel(prefix, spec, [hidden[:, span.slice] for span in regions], group)

    def gated(self, prefix, hidden):
        gate_name = prefix + ".gate_proj"
        up_name = prefix + ".up_proj"
        down_name = prefix + ".down_proj"
        gate = self._matrix(gate_name)
        up = self._matrix(up_name)
        down = self._matrix(down_name)
        group = self.layout.group(down)
        state(self.layout.group(gate) == group == self.layout.group(up), "gated weights on different ranks")
        state(gate.shape == up.shape == down.shape[::-1], "gated MLP width mismatch")
        self._inputs(hidden, gate.shape[1])
        activations = []
        for rank, span in zip(group.ranks, partition(gate.shape[0], len(group))):
            g = self.weights.linear(gate_name, hidden, start=span.start, stop=span.stop)
            u = self.weights.linear(up_name, hidden, start=span.start, stop=span.stop)
            self._record(rank, len(hidden), gate.shape[1], len(span))
            self._record(rank, len(hidden), gate.shape[1], len(span))
            with np.errstate(over="ignore", invalid="ignore"):
                values = activation(g, self.config.activation) * u
            activations.append(finite(values, "rank activation"))
        return self._input_parallel(down_name, down, activations, group)

    def local(self, prefix, hidden):
        spec = self._matrix(prefix)
        value = self.weights.linear(prefix, hidden)
        self._record(self.layout.group(spec).world(0), len(hidden), spec.shape[1], spec.shape[0])
        return value

    def logits(self, normalized, *, start=0, stop=None):
        spec = self.inventory[HEAD]
        first = integer(start, "vocabulary start", 0, self.config.vocab)
        last = self.config.vocab if stop is None else integer(stop, "vocabulary end", first, self.config.vocab)
        output = []
        region = Interval(first, last)
        for rank, span, values in self._output_parts("lm_head", spec, normalized, region):
            if self.config.logit_cap is not None:
                cap = self.config.logit_cap
                with np.errstate(over="ignore"):
                    values /= cap
                np.tanh(values, out=values)
                values *= cap
            output.append(LogitShard(rank, span, readonly(finite(values, "vocabulary scores"))))
        return tuple(output)

    def assemble(self, fragments):
        group = self.layout.group(self.inventory[HEAD])
        state(tuple(item.rank for item in fragments) == group.ranks, "wrong vocabulary rank order")
        self._budget(fragments[0].rows, sum(len(item.columns) for item in fragments), "logits")
        self._replicated_budget(group, fragments[0].rows, sum(len(item.columns) for item in fragments))
        return self.fabric.concat(group, [item.values for item in fragments], "lm_head")
