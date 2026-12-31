# SPDX-License-Identifier: Apache-2.0
"""Sharded attention projections and expert feed-forward layers."""

from __future__ import annotations

from collections import Counter

import numpy as np

from ..errors import ResourceLimit, check, integer, state
from ..layers import DecoderLayer, FeedForward, SelfAttention, finite, residual, sigmoid
from ..routing import DispatchStats, route
from .mesh import partition


class ParallelAttention(SelfAttention):
    def __init__(self, tensor, layer, rotary, backend, *, latent_cache):
        super().__init__(tensor.weights, layer, rotary, backend, latent_cache=latent_cache)
        self.tensor = tensor

    def _project(self, name, x):
        prefix = f"{self.root}.{name}"
        if name == "o_proj":
            return self.tensor.input_parallel(prefix, x)
        return self.tensor.output_parallel(prefix, x)


class ExpertCounters:
    """Record observed load independently of the layout chosen for the next job."""

    def __init__(self, experts):
        self.experts = experts
        self.tokens = self.launches = 0
        self.counts = np.zeros(experts, dtype=np.int64)
        self.served = Counter()
        self.weighted_tokens = Counter()

    def add(self, owners, plan, calls):
        self.counts += plan.counts
        self.launches += calls
        self.tokens += len(plan.indices)
        for expert, count in enumerate(plan.counts):
            self.served[owners[expert]] += int(count)
        for index, weight in zip(plan.indices.ravel(), plan.weights.ravel()):
            self.weighted_tokens[owners[int(index)]] += float(weight)

    def snapshot(self, ranks):
        assigned = [self.served[rank] for rank in range(ranks)]
        mass = [self.weighted_tokens[rank] for rank in range(ranks)]
        return {"tokens": self.tokens, "expert_calls": self.launches,
                "expert_counts": self.counts.tolist(), "owner_counts": assigned,
                "owner_mass": mass, "owner_load_ratio": max(assigned) * ranks / max(sum(assigned), 1)}


class ParallelFeedForward(FeedForward):
    def __init__(self, tensor, layer, *, expert_chunk, score_limit):
        super().__init__(tensor.weights, layer, expert_chunk=expert_chunk, score_limit=score_limit)
        self.layer = layer
        self.tensor = tensor
        self.limit = integer(score_limit, "routing score limit", 1)
        self.chunk = integer(expert_chunk, "expert chunk", 1)
        self.stats = ExpertCounters(self.config.mixture.experts) if self.grouped else None

    def _dense(self, name, hidden):
        return self.tensor.gated(name, hidden)

    def _routes(self, hidden):
        check(len(hidden) * self.config.mixture.experts <= self.limit,
              "routing table too large", ResourceLimit)
        scores = self.tensor.local(self.root + ".gate", hidden)
        correction = None
        if self.config.mixture.correction:
            correction = self.weights.get(self.root + ".gate.e_score_correction_bias")
        return route(scores, self.config.mixture, correction=correction, score_limit=self.limit)

    def _shared(self, hidden, result):
        spec = self.config.mixture
        if not spec.shared_width:
            return result
        name = "shared_expert" if spec.shared_gate else "shared_experts"
        contribution = self._dense(f"{self.root}.{name}", hidden)
        if spec.shared_gate:
            logits = self.tensor.local(self.root + ".shared_expert_gate", hidden)
            contribution *= sigmoid(logits)
        return residual(result, contribution)

    def _distributed(self, hidden, plans, owners):
        layout = self.tensor.layout
        group = layout.mesh.experts(layout.stage(self.layer))
        parts = partition(len(hidden), len(group))
        local = self.tensor.fabric.scatter_rows(group, hidden, tuple(map(len, parts)), self.root + "/split")
        indices = [np.ascontiguousarray(plans.indices[interval.slice]) for interval in parts]
        weights = [np.ascontiguousarray(plans.weights[interval.slice]) for interval in parts]
        calls = 0

        def execute(rank, expert, rows):
            nonlocal calls
            state(owners[expert] == rank, "expert delivered to the wrong owner")
            result = np.empty_like(rows)
            for offset in range(0, len(rows), self.chunk):
                section = slice(offset, offset + self.chunk)
                result[section] = self._expert(expert, rows[section])
                calls += 1
            return result

        outputs = self.tensor.fabric.exchange(group, owners, local, indices, weights, execute, self.root)
        return self.tensor.fabric.gather_rows(group, outputs, self.root + "/join"), calls

    def _single(self, hidden, plans):
        output = np.zeros_like(hidden)
        calls = 0
        for part in plans.dispatches(chunk=self.chunk):
            answer = self._expert(part.expert, part.gather(hidden))
            with np.errstate(over="ignore", invalid="ignore"):
                part.combine(output, answer)
            calls += 1
        return finite(output, "mixture result"), calls

    def __call__(self, hidden):
        if self.grouped is None:
            return self._dense(self.root, hidden), None
        plan = self._routes(hidden)
        owners = self.tensor.layout.owners[self.layer]
        if self.tensor.layout.mesh.expert > 1:
            output, calls = self._distributed(hidden, plan, owners)
        else:
            output, calls = self._single(hidden, plan)
        result = self._shared(hidden, output)
        self.stats.add(owners, plan, calls)
        info = DispatchStats(len(hidden), calls, plan.indices.size, plan.active_experts,
                             int(plan.counts.max()), plan.load_ratio, tuple(map(int, plan.counts)))
        return result, info


class ParallelLayer(DecoderLayer):
    def __init__(self, tensor, index, rotary, backend, *, options):
        self.weights = tensor.weights
        self.index = index
        self.root = f"model.layers.{index}"
        self.attention = ParallelAttention(tensor, index, rotary, backend,
                                           latent_cache=options.latent_cache)
        self.ffn = ParallelFeedForward(tensor, index, expert_chunk=options.expert_chunk,
                                       score_limit=options.score_limit)
