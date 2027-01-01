# SPDX-License-Identifier: Apache-2.0
"""Local decoder-only models backed by the B2 SDK checkpoint reader."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .batch import Batch, Work
from .cache import Cache, check_capacity
from .engine import Engine
from .errors import (Closed, ResourceLimit, array, check, integer, readonly, state, tokens)
from .inventory import EMBEDDINGS, NORM
from .layers import DecoderLayer, Paged, finite, rms_norm
from .latent import LatentPaged
from .parameters import ArrayWeights, ParameterSource, SafeWeights, Storage
from .rotary import Rotary


@dataclass(frozen=True, slots=True)
class ModelOptions:
    page_size: int = 16
    cache_dtype: str = "f32"
    query_tile: int = 32
    attention_splits: int = 1
    score_limit: int = 1 << 22
    expert_chunk: int = 256
    rotary_bytes: int = 1 << 24
    max_batch_tokens: int = 4096
    context: int | None = None
    latent_cache: bool = False

    def __post_init__(self):
        for name, hi in (("page_size", 4096), ("query_tile", 4096), ("attention_splits", 256),
                         ("score_limit", 1 << 32), ("expert_chunk", 1 << 20),
                         ("rotary_bytes", 1 << 34), ("max_batch_tokens", 1 << 20)):
            object.__setattr__(self, name, integer(getattr(self, name), name, 1, hi))
        check(self.cache_dtype in ("f32", "f16", "bf16", "i8"), "unsupported cache format")
        check(type(self.latent_cache) is bool, "latent_cache must be boolean")
        if self.context is not None:
            object.__setattr__(self, "context", integer(self.context, "context", 1, 1 << 30))


@dataclass(frozen=True, slots=True)
class ScoredChunk:
    start: int
    ids: tuple[int, ...]
    logits: np.ndarray

    @property
    def stop(self):
        return self.start + len(self.ids)


class Decoder:
    """A deterministic evaluation-only host implementation of the Predictor API."""

    def __init__(self, weights, *, options=ModelOptions(), attention=None):
        check(isinstance(weights, ParameterSource) and not weights.closed, "expected an open weight source")
        check(isinstance(options, ModelOptions), "invalid model options")
        self.options = options
        self.config = config = weights.config
        self.weights = weights
        self.vocab = config.vocab
        self.context = options.context if options.context is not None else config.context
        check(self.context <= config.context, "requested context exceeds checkpoint limit")
        self.geometry = config.geometry(page_size=options.page_size, dtype=options.cache_dtype,
                                        latent_cache=options.latent_cache)
        self.rotary = Rotary(config.rotary, self.context, byte_limit=options.rotary_bytes)
        if attention is None:
            implementation = LatentPaged if options.latent_cache else Paged
            attention = implementation(query_tile=options.query_tile, split=options.attention_splits,
                                       score_limit=options.score_limit, output_bytes=weights.storage.output_bytes)
        method = "apply_latent" if options.latent_cache else "apply"
        check(callable(getattr(attention, method, None)), f"missing {method} attention implementation")
        self.attention = attention
        self.layers = self._build_layers()
        self.last_stats = ()
        self.calls = self.processed = self.projected = 0
        self._closed = False

    def _build_layers(self):
        return self._layers_for(self.weights, self.attention)

    def _layers_for(self, weights, attention):
        return tuple(DecoderLayer(weights, i, self.rotary, attention,
                                  latent_cache=self.options.latent_cache,
                                  expert_chunk=self.options.expert_chunk,
                                  score_limit=self.options.score_limit)
                     for i in range(self.config.layers))

    @classmethod
    def open(cls, path, *, config=None, options=ModelOptions(), storage=Storage(),
             micro_context=None, attention=None):
        store = SafeWeights.open(path, config=config, storage=storage, micro_context=micro_context)
        try:
            return cls(store, options=options, attention=attention)
        except BaseException:
            store.close()
            raise

    @classmethod
    def from_arrays(cls, config, values, *, options=ModelOptions(), storage=Storage(), attention=None):
        store = ArrayWeights(config, values, storage=storage)
        return cls(store, options=options, attention=attention)

    def _ensure(self):
        check(not self._closed and not self.weights.closed, "decoder closed", Closed)

    def _validate(self, batch):
        self._ensure()
        check(isinstance(batch, Batch) and batch.geometry == self.geometry, "batch geometry mismatch")
        check_capacity(self, batch.kv.physical_pages)
        check(batch.count <= self.options.max_batch_tokens, "too many batch tokens", ResourceLimit)
        check(np.all(batch.positions < self.context), "batch exceeds context")
        check(np.all(batch.token_ids < self.vocab), "token outside vocabulary")
        array_limit = self.weights.storage.output_bytes
        check(batch.count * self.config.hidden * 4 <= array_limit, "hidden state too large", ResourceLimit)

    def embed(self, batch):
        self._validate(batch)
        return self.weights.gather(EMBEDDINGS, batch.token_ids)

    def run_layers(self, hidden, batch, *, start=0, stop=None, observe=None):
        """Execute exactly the requested layer interval on the packed inputs."""
        self._validate(batch)
        start = integer(start, "first layer", 0, self.config.layers)
        stop = self.config.layers if stop is None else integer(stop, "end layer", start, self.config.layers)
        array(hidden, (batch.count, self.config.hidden), "hidden state", exact_dtype=np.float32)
        stats = []
        for layer in self.layers[start:stop]:
            hidden, info = layer(hidden, batch)
            stats.append(info)
            if observe is not None:
                observe(layer.index, readonly(hidden), info)
        return hidden, tuple(stats)

    def normalize(self, hidden):
        self._ensure()
        return rms_norm(hidden, self.weights.get(NORM), self.config.epsilon)

    def project(self, normalized, *, start=0, stop=None):
        """Project normalized hidden states, optionally by vocabulary partition."""
        self._ensure()
        logits = self.weights.linear("lm_head", normalized, start=start, stop=stop)
        return self._finish_logits(logits)

    def _finish_logits(self, logits):
        cap = self.config.logit_cap
        if cap is not None:
            with np.errstate(over="ignore"):
                logits /= cap
            np.tanh(logits, out=logits)
            logits *= cap
        return finite(logits, "output scores")

    def forward(self, batch, *, all_rows=False, observe=None):
        self.last_stats = ()
        hidden = self.embed(batch)
        hidden, stats = self.run_layers(hidden, batch, observe=observe)
        selected = hidden if all_rows else batch.select(hidden)
        logits = self.project(self.normalize(selected))
        self._record_forward(batch, stats, len(selected))
        return logits

    def _record_forward(self, batch, stats, rows):
        self.last_stats = stats
        self.calls += 1
        self.processed += batch.count
        self.projected += rows

    def engine(self, *, pages, **kwargs):
        self._ensure()
        result = Engine(self, pages=pages, **kwargs)
        return result

    def chunks(self, ids, *, chunk=128, byte_limit=1 << 30, observe=None):
        """Score every input position, streaming bounded logit tiles in order."""
        self._ensure()
        seq = tokens(ids, self.vocab, limit=self.context)
        size = min(integer(chunk, "score chunk", 1), self.options.max_batch_tokens)
        size = min(size, self.weights.storage.output_bytes // (self.vocab * 4))
        check(size > 0, "vocabulary projection exceeds output budget", ResourceLimit)
        pages = self.geometry.pages_for(len(seq))
        check_capacity(self, pages)
        with Cache(self.geometry, pages, vocab=self.vocab, context=self.context, byte_limit=byte_limit) as cache:
            cache.create("score")
            for offset in range(0, len(seq), size):
                part = seq[offset:offset + size]
                with cache.begin({"score": part}) as tx:
                    packed = Batch(tx, (Work("score", part, True, True),))
                    values = self.forward(packed, all_rows=True, observe=observe)
                    state(values.shape == (len(part), self.vocab), "logit tile shape mismatch")
                yield ScoredChunk(offset, part, readonly(values))

    def logits(self, ids, *, chunk=128, byte_limit=1 << 30):
        self._ensure()
        seq = tokens(ids, self.vocab, limit=self.context)
        check_capacity(self, self.geometry.pages_for(len(seq)))
        nbytes = len(seq) * self.vocab * 4
        check(nbytes <= self.weights.storage.output_bytes, "full logit result too large", ResourceLimit)
        out = np.empty((len(seq), self.vocab), dtype=np.float32)
        for part in self.chunks(seq, chunk=chunk, byte_limit=byte_limit):
            out[part.start:part.stop] = part.logits
        return out

    def close(self):
        if not self._closed:
            self.weights.close()
            self.rotary.clear()
            self.last_stats = ()
            self._closed = True

    def __enter__(self):
        self._ensure()
        return self

    def __exit__(self, kind, exc, traceback):
        self.close()
