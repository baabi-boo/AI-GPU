# SPDX-License-Identifier: Apache-2.0
"""Opt-in model-parallel decoder using an explicit B2 CCL session."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..errors import Conflict, InvalidModel, array, check, integer
from ..geometry import MAX_PAGES
from ..model import Decoder, ModelOptions
from ..parameters import ArrayWeights, SafeWeights, Storage
from .experts import ParallelLayer
from .links import Fabric, Transport
from .mesh import Mesh, bounded
from .pipeline import Pipeline
from .placement import Layout
from .tensor import TensorOps, distributed_topk


@dataclass(frozen=True, slots=True)
class ParallelOptions:
    mesh: Mesh = field(default_factory=Mesh)
    transport: Transport = field(default_factory=Transport)
    microbatches: int = 1
    stage_lengths: tuple[int, ...] | None = None
    layer_costs: tuple[int, ...] | None = None
    observer_bytes: int = 1 << 28
    rank_resident_bytes: int | None = None
    library: Path | None = None

    def __post_init__(self):
        check(isinstance(self.mesh, Mesh), "expected a decoder mesh")
        check(isinstance(self.transport, Transport), "invalid collective transport")
        n = integer(self.microbatches, "microbatches", 1, 128)
        object.__setattr__(self, "microbatches", n)
        check(self.stage_lengths is None or self.layer_costs is None,
              "set either explicit stage lengths or layer costs")
        if self.stage_lengths is not None:
            count = self.mesh.pipeline
            values = bounded(self.stage_lengths, "stage lengths", count, minimum=count)
            lengths = tuple(integer(value, "stage length", 1, 4096) for value in values)
            object.__setattr__(self, "stage_lengths", lengths)
        if self.layer_costs is not None:
            values = bounded(self.layer_costs, "layer costs", 4096)
            object.__setattr__(self, "layer_costs", tuple(integer(x, "layer cost") for x in values))
        object.__setattr__(self, "observer_bytes", integer(self.observer_bytes, "observer bytes", 0, 1 << 50))
        if self.rank_resident_bytes is not None:
            value = integer(self.rank_resident_bytes, "rank resident capacity", 1)
            object.__setattr__(self, "rank_resident_bytes", value)
        if self.library is not None:
            try:
                path = Path(self.library).resolve(strict=True)
            except (OSError, TypeError, ValueError, RuntimeError) as exc:
                raise InvalidModel("cannot resolve CCL library") from exc
            check(path.is_file(), "expected a regular CCL shared library", InvalidModel)
            object.__setattr__(self, "library", path)

    def place(self, config, geometry, pages, *, inventory=None, history=None, latent_cache=False):
        return Layout(config, self.mesh, geometry, pages=pages, stage_lengths=self.stage_lengths,
                      layer_costs=self.layer_costs, history=history, inventory=inventory,
                      per_rank_limit=self.rank_resident_bytes, latent_cache=latent_cache)


class ParallelDecoder(Decoder):
    """One decoder, one logical mesh and a shared transactional KV arena."""

    def __init__(self, weights, *, parallel=ParallelOptions(), pages=None, options=ModelOptions(),
                 attention=None, history=None):
        check(isinstance(parallel, ParallelOptions), "invalid parallel options")
        self.parallel = parallel
        self._pages = None if pages is None else integer(pages, "physical pages", 1, MAX_PAGES)
        self._history = history
        self.fabric = None
        self._running = False
        try:
            super().__init__(weights, options=options, attention=attention)
        except BaseException:
            if self.fabric is not None:
                self.fabric.close()
            raise
        finally:
            self._history = None

    def _build_layers(self):
        count = self._pages or self.geometry.pages_for(self.context)
        self.layout = self.parallel.place(self.config, self.geometry, count,
                                          inventory=self.weights.inventory, history=self._history,
                                          latent_cache=self.options.latent_cache)
        self.fabric = Fabric(self.parallel.mesh, transport=self.parallel.transport,
                             library=self.parallel.library)
        self.tensor = TensorOps(self.weights, self.layout, self.fabric)
        layers = tuple(ParallelLayer(self.tensor, i, self.rotary, self.attention, options=self.options)
                       for i in range(self.config.layers))
        self.pipeline = Pipeline(self.tensor, layers, parts=self.parallel.microbatches,
                                 observer_bytes=self.parallel.observer_bytes)
        return layers

    @classmethod
    def open(cls, path, *, config=None, storage=Storage(), micro_context=None, **kwargs):
        store = SafeWeights.open(path, config=config, storage=storage, micro_context=micro_context)
        try:
            return cls(store, **kwargs)
        except BaseException:
            store.close()
            raise

    @classmethod
    def from_arrays(cls, config, values, *, storage=Storage(), **kwargs):
        store = ArrayWeights(config, values, storage=storage)
        try:
            return cls(store, **kwargs)
        except BaseException:
            store.close()
            raise

    @property
    def cache_page_limit(self):
        return self.layout.pages

    def engine(self, *, pages=None, **kwargs):
        return super().engine(pages=self.cache_page_limit if pages is None else pages, **kwargs)

    def embed(self, batch):
        self._validate(batch)
        return self.tensor.embedding(batch.token_ids)

    def run_layers(self, hidden, batch, *, start=0, stop=None, observe=None):
        self._validate(batch)
        check(observe is None or callable(observe), "expected a layer observer")
        check(not self._running, "nested decoder pipeline", Conflict)
        array(hidden, (batch.count, self.config.hidden), "hidden state", exact_dtype=np.float32)
        self._running = True
        try:
            return self.pipeline.run(hidden, batch, start=start, stop=stop, observe=observe)
        finally:
            self._running = False

    def project(self, normalized, *, start=0, stop=None):
        self._ensure()
        columns = self.tensor.logits(normalized, start=start, stop=stop)
        return self.tensor.assemble(columns)

    def topk(self, normalized, k):
        """Merge local candidates when a caller does not need full logits."""
        self._ensure()
        k = integer(k, "top-k", 1, self.vocab)
        return distributed_topk(self.tensor.logits(normalized), k)

    def counters(self, *, trace=False):
        self._ensure()
        result = {"communication": self.fabric.snapshot(trace=trace), "ranks": self.tensor.snapshot(),
                  "pipeline_runs": self.pipeline.completed, "pipeline_failures": self.pipeline.failures,
                  "layers": {}, "processed_tokens": self.processed, "projected_rows": self.projected}
        if self.pipeline.last:
            result["last_pipeline"] = self.pipeline.last.as_record()
        for item in self.layers:
            if item.ffn.stats is not None:
                result["layers"][str(item.index)] = item.ffn.stats.snapshot(self.parallel.mesh.expert)
        return result

    def expert_history(self):
        self._ensure()
        return {layer.index: tuple(map(int, layer.ffn.stats.counts))
                for layer in self.layers if layer.ffn.stats is not None}

    def close(self):
        if not self._closed:
            check(not self._running, "cannot close a running decoder", Conflict)
            self.fabric.close()
            super().close()
