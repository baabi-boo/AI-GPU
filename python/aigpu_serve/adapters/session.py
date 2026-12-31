# SPDX-License-Identifier: Apache-2.0
"""Engine ownership, packed LoRA execution and compressed attention dispatch."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import numpy as np

from ..batch import Span
from ..errors import InvalidModel, ResourceLimit, array, check, readonly, state
from ..inventory import EMBEDDINGS
from ..latent import Projection
from ..model import Decoder
from .catalog import AdapterBank, base_namespace
from .composition import _tile_delta
from .projection import RoutedWeights, RowPlan, WorkStats


class _LatentRows:
    """Only the requested head blocks of a sequence's absorbed KV projection."""

    def __init__(self, base, updates, workspace):
        self._base = base
        self._updates = updates
        self._workspace = workspace
        self.config = base.config
        self.inventory = base.inventory
        self.storage = base.storage

    def tile_rows(self, name):
        return self._base.tile_rows(name)

    def tiles(self, name, start, stop):
        for first, value in self._base.tiles(name, start, stop):
            result = value.copy()
            _tile_delta(result, first, self._updates, self._workspace)
            yield first, readonly(result)


@dataclass(frozen=True, slots=True)
class _SpanBatch:
    """Reindex packed rows for an already written single-sequence K/V view."""

    spans: tuple[Span, ...]
    positions: np.ndarray
    kv: object

    @property
    def geometry(self):
        return self.kv.geometry

    @property
    def count(self):
        return len(self.positions)


class _LatentBackend:
    def __init__(self, backend, source, bindings, workspace, stats):
        self.backend = backend
        self.source = source
        self.bindings = bindings
        self.workspace = workspace
        self.stats = stats

    def _updates(self, span, module):
        lease = self.bindings.get(span.work.name)
        return () if lease is None else lease.blend.updates(module)

    def apply_latent(self, query, batch, projection, policy):
        """Adapt absorption at read time without altering the cached latent vector."""
        layer = projection.layer
        module = projection.name.removesuffix(".weight")
        updates = [self._updates(span, module) for span in batch.spans]
        if not any(updates):
            return self.backend.apply_latent(query, batch, Projection(self.source, layer), policy)
        shape = batch.count, projection.heads, projection.spec.value_width
        nbytes = 4 * shape[0] * shape[1] * shape[2]
        check(nbytes <= self.source.storage.output_bytes, "latent output budget exceeded", ResourceLimit)
        backend_limit = getattr(self.backend, "output_bytes", self.source.storage.output_bytes)
        check(nbytes <= backend_limit, "latent backend output budget exceeded", ResourceLimit)
        output = np.empty(shape, np.float32)
        costs = {}
        for span, deltas in zip(batch.spans, updates, strict=True):
            rows = span.token_slice
            members = (replace(span, offset=0, logits=0),)
            subset = _SpanBatch(members, batch.positions[rows], batch.kv)
            weights = _LatentRows(self.source, deltas, self.workspace) if deltas else self.source
            values, notes = self.backend.apply_latent(
                query[rows], subset, Projection(weights, layer), policy)
            array(values, output[rows].shape, "adapted latent attention", exact_dtype=np.float32)
            output[rows] = values
            costs[span.work.name] = notes[span.work.name]
            self.stats.latent_slices += 1
        return output, costs


class Session:
    """The engine owns bindings. The serving application owns the catalog."""

    def __init__(self, model, bank):
        check(type(model) is Decoder, "live adapters require the local decoder", InvalidModel)
        model._ensure()
        check(isinstance(bank, AdapterBank), "expected an adapter bank")
        check(model.config == bank.config, "adapter bank configuration mismatch", InvalidModel)
        self.model = model
        self.bank = bank
        self._bindings = {}
        self._scopes = {}
        self._stats = WorkStats()

    def acquire(self, requests):
        selected = [r for r in requests if r.adapter is not None]
        # Resolve the whole group in one locked catalog operation. No model
        # call runs under the lock, including admission of a cached prompt.
        bindings = self.bank.acquire(r.adapter for r in selected) if selected else ()
        try:
            leased = {r.name: lease for r, lease in zip(selected, bindings, strict=True)}
            scopes = {}
            for request in requests:
                state(request.name not in self._scopes, "request already holds a binding")
                lease = leased.get(request.name)
                if lease is None:
                    namespace = base_namespace(request.namespace)
                else:
                    namespace = lease.namespace(request.namespace)
                scopes[request.name] = namespace
        except BaseException:
            for lease in bindings:
                self.bank.release(lease)
            raise
        self._bindings.update(leased)
        self._scopes.update(scopes)

    def release(self, name):
        del self._scopes[name]
        binding = self._bindings.pop(name, None)
        if binding is not None:
            self.bank.release(binding)

    def namespace(self, name):
        return self._scopes[name]

    def revisions(self, name):
        binding = self._bindings.get(name)
        return () if binding is None else binding.revisions

    @staticmethod
    def _groups(batch, bindings):
        for span in batch.spans:
            binding = bindings.get(span.work.name)
            yield len(span.work.ids), binding.blend if binding is not None else None

    def forward(self, batch, *, shared=None):
        model = self.model
        bindings = self._bindings
        if shared is not None:
            # A single request can have several independently named
            # search branches, all retaining its original version.
            state(shared in self._scopes, "missing shared adapter scope")
            binding = bindings.get(shared)
            bindings = {span.work.name: binding for span in batch.spans} if binding else {}
        plan = RowPlan(self._groups(batch, bindings))
        if not plan.active:
            return model.forward(batch)
        model.last_stats = ()
        model._validate(batch)
        state(plan.size == batch.count, "packed adapter ownership mismatch")
        limit = self.bank.limits.workspace
        weights = RoutedWeights(model.weights, plan, limit, self._stats)
        backend = model.attention
        if model.options.latent_cache:
            backend = _LatentBackend(backend, model.weights, bindings, limit, self._stats)
        hidden = weights.gather(EMBEDDINGS, batch.token_ids)
        results = []
        for layer in model._layers_for(weights, backend):
            hidden, info = layer(hidden, batch)
            results.append(info)
        normalized = model.normalize(batch.select(hidden))
        head = weights.for_rows(batch.logit_ids)
        scores = model._finish_logits(head.linear("lm_head", normalized))
        model._record_forward(batch, tuple(results), batch.rows)
        self._stats.forwards += 1
        self._stats.rows += plan.adapted
        return scores

    def snapshot(self):
        return {"bank": asdict(self.bank.snapshot()), "requests": len(self._bindings),
                "work": asdict(self._stats)}

    def audit(self, live, cache):
        state(live.keys() == self._scopes.keys(), "live adapter request mismatch")
        expected = {name for name, item in live.items() if item.request.adapter is not None}
        state(self._bindings.keys() == expected, "missing or stale adapter binding")
        for name, item in live.items():
            caller = item.request.namespace
            binding = self._bindings.get(name)
            scope = binding.namespace(caller) if binding is not None else base_namespace(caller)
            state(scope == self._scopes[name], "request namespace mismatch")
            if name in cache:
                state(cache.namespace(name) == scope, "adapter and cache namespaces differ")
        state(self._stats.workspace_peak <= self.bank.limits.workspace, "adapter workspace overrun")
        self.bank.audit()
