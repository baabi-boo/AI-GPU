# SPDX-License-Identifier: Apache-2.0
"""Multi-head latent attention with one shared vector pair per cached position."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np

from .attention import AttentionCost, attend
from .blocks import View
from .errors import (InvalidModel, NumericalError, ResourceLimit, array, check,
                     integer, readonly, state)
from .geometry import Geometry
from .masks import Policy


@dataclass(frozen=True, slots=True)
class LatentStorage:
    positions: int
    expanded: int
    compressed: int

    @classmethod
    def measure(cls, config, length, *, page_size, dtype):
        length = integer(length, "sequence length", 1, config.context)
        expanded = config.geometry(page_size=page_size, dtype=dtype)
        compressed = config.geometry(page_size=page_size, dtype=dtype, latent_cache=True)
        pages = expanded.pages_for(length)
        return cls(length, expanded.resident(pages), compressed.resident(pages))

    @property
    def saved(self):
        return self.expanded - self.compressed

    @property
    def fraction(self):
        return self.compressed / self.expanded

    def as_record(self):
        return {"positions": self.positions, "expanded_bytes": self.expanded,
                "latent_bytes": self.compressed, "saved_bytes": self.saved,
                "fraction_of_original": self.fraction}


@dataclass(frozen=True, slots=True)
class LatentCost:
    attention: AttentionCost
    projection_tiles: int
    transformed_queries: int
    query_macs: int
    value_macs: int
    latent_width: int

    @property
    def projection_macs(self):
        return self.query_macs + self.value_macs


@dataclass(frozen=True, slots=True)
class HeadBlock:
    start: int
    stop: int
    keys: np.ndarray
    values: np.ndarray

    @property
    def slice(self):
        return slice(self.start, self.stop)

    @property
    def count(self):
        return self.stop - self.start

    def queries(self, original):
        # Move W_k to the query side: q (W_k z) = (q W_k) z.
        n, heads, width = original.shape
        output = np.empty((n, heads, self.keys.shape[2] + width - self.keys.shape[1]), np.float64)
        rank = self.keys.shape[2]
        content = self.keys.shape[1]
        np.einsum("thc,hcr->thr", original[:, :, :content], self.keys, dtype=np.float64,
                  out=output[:, :, :rank])
        output[:, :, rank:] = original[:, :, content:]
        return output

    def project(self, latent, dest):
        # The shared z vectors were averaged under different head-specific
        # probabilities. Expanding just those averages avoids a full V cache.
        with np.errstate(over="ignore", invalid="ignore"):
            np.einsum("thr,hdr->thd", latent, self.values, out=dest,
                      casting="unsafe", dtype=np.float64)
        check(np.isfinite(dest).all(), "nonfinite latent output", NumericalError)


class Projection:
    """Tiled access to the unfused K and V row ranges of kv_b_proj."""

    def __init__(self, weights, layer):
        config = weights.config
        self.spec = config.latent
        check(self.spec is not None, "latent projection requires a latent model", InvalidModel)
        self.weights = weights
        self.layer = integer(layer, "layer", 0, config.layers - 1)
        self.heads = config.heads
        self.name = f"model.layers.{self.layer}.self_attn.kv_b_proj.weight"
        self.rows = self.spec.content_width + self.spec.value_width
        check(weights.inventory[self.name].shape == (self.rows * self.heads, self.spec.kv_rank),
              "invalid latent projection matrix", InvalidModel)
        self.head_bytes = 4 * self.rows * self.spec.kv_rank

    @property
    def size(self):
        return self.heads * self.head_bytes

    def validate(self, query, batch, policy):
        check(isinstance(policy, Policy), "expected latent attention policy")
        spec = self.spec
        array(query, (batch.count, self.heads, spec.key_width), "latent queries", exact_dtype=np.float32)
        geo = batch.geometry
        state(geo.heads == 1 and geo.key_width == spec.kv_rank and
              geo.value_width == spec.rotary_width, "expected a normalized latent and rotated key cache")
        if policy.scale is None:
            policy = replace(policy, scale=1 / math.sqrt(spec.key_width))
        if policy.slopes is not None:
            check(len(policy.slopes) == self.heads, "latent head bias count mismatch")
        return policy

    def matrix(self, start=0, stop=None, *, byte_limit=None):
        """Return requested head groups in [head, content + value, rank] order."""
        start = integer(start, "head start", 0, self.heads - 1)
        stop = self.heads if stop is None else integer(stop, "head stop", start + 1, self.heads)
        size = self.head_bytes * (stop - start)
        maximum = self.weights.storage.output_bytes
        if byte_limit is not None:
            maximum = min(maximum, integer(byte_limit, "projection limit", 1))
        check(size <= maximum, "latent head group exceeds projection budget", ResourceLimit)
        first = start * self.rows
        last = stop * self.rows
        shape = stop - start, self.rows, self.spec.kv_rank
        if self.weights.tile_rows(self.name) >= last - first:
            _, tile = next(self.weights.tiles(self.name, first, last))
            return np.require(tile, requirements=("C", "A")).reshape(shape)
        result = np.empty((last - first, self.spec.kv_rank), dtype=np.float32)
        for lo, tile in self.weights.tiles(self.name, first, last):
            result[lo - first:lo - first + len(tile)] = tile
        return readonly(result.reshape(shape))

    def blocks(self, heads):
        heads = integer(heads, "head block size", 1, self.heads)
        cut = self.spec.content_width
        for start in range(0, self.heads, heads):
            stop = min(self.heads, start + heads)
            matrix = self.matrix(start, stop)
            yield HeadBlock(start, stop, matrix[:, :cut], matrix[:, cut:])


class _LatentSource:
    """Expose [z, PE] as keys and z as values only for each requested tile."""

    def __init__(self, pool):
        g = pool.geometry
        self._pool = pool
        self.geometry = Geometry(g.layers, 1, g.key_width + g.value_width, g.key_width,
                                 g.page_size, "f32")

    def read(self, page, layer, start, stop):
        content, position = self._pool.read(page, layer, start, stop)
        return readonly(np.concatenate((content, position), axis=-1)), content


def absorbed_view(view, layer):
    """Reuse the paged online softmax with a lazy concatenating page source."""
    source = _LatentSource(view.pool)
    return View(source, view.table(layer), view.length, view.table)


class _Accounting:
    def __init__(self):
        self.tiles = self.queries = self.visits = self.keys = 0
        self.evaluated = self.visible = self.peak = 0

    def observe(self, cost):
        self.tiles += 1
        self.queries += cost.query_tiles
        self.visits += cost.page_visits
        self.keys += cost.key_vectors
        self.evaluated += cost.evaluated_pairs
        self.visible += cost.visible_pairs
        self.peak = max(self.peak, cost.largest_score_tile)

    def finish(self, projection, count):
        attention = AttentionCost(self.queries, self.visits, self.keys, self.evaluated, self.visible, self.peak)
        spec = projection.spec
        rows = count * projection.heads
        q = rows * spec.content_width * spec.kv_rank
        v = rows * spec.value_width * spec.kv_rank
        return LatentCost(attention, self.tiles, rows, q, v, spec.kv_rank)


class LatentPaged:
    """Page-local host MLA. Never expand all keys or values over the context."""

    def __init__(self, *, query_tile=32, split=1, score_limit=1 << 22, output_bytes=1 << 28,
                 head_tile=16):
        self.query_tile = integer(query_tile, "query tile", 1, 4096)
        self.split = integer(split, "attention splits", 1, 256)
        self.score_limit = integer(score_limit, "score budget", 1)
        self.output_bytes = integer(output_bytes, "output byte limit", 1)
        self.head_tile = integer(head_tile, "head tile", 1, 65536)

    def _block_size(self, batch, projection):
        spec = projection.spec
        available = min(self.output_bytes, projection.weights.storage.output_bytes)
        bytes_per_head = batch.count * (spec.kv_rank + spec.rotary_width) * 8
        chunk = max(min(batch.geometry.page_size, batch.kv.view(span.work.name).length)
                    for span in batch.spans)
        heads = min(projection.heads, self.head_tile, self.score_limit // chunk,
                    available // bytes_per_head, available // projection.head_bytes)
        check(heads > 0, "one latent head exceeds the workspace limit", ResourceLimit)
        return heads

    def apply_latent(self, query, batch, projection, policy):
        policy = projection.validate(query, batch, policy)
        spec = projection.spec
        size = batch.count * projection.heads * spec.value_width * 4
        check(size <= self.output_bytes, "latent result exceeds byte limit", ResourceLimit)
        heads = self._block_size(batch, projection)
        cache = {}
        counters = {}
        for span in batch.spans:
            name = span.work.name
            cache[name] = absorbed_view(batch.kv.view(name), projection.layer)
            counters[name] = _Accounting()
        output = np.empty((batch.count, projection.heads, spec.value_width), np.float32)
        for block in projection.blocks(heads):
            transformed = block.queries(query[:, block.slice, :])
            local = policy
            if policy.slopes is not None:
                local = replace(policy, slopes=policy.slopes[block.slice])
            for span in batch.spans:
                name = span.work.name
                rows = span.token_slice
                result = attend(transformed[rows], cache[name], projection.layer,
                                positions=batch.positions[rows], policy=local, query_tile=self.query_tile,
                                split=self.split, score_limit=self.score_limit, output_limit=self.output_bytes)
                block.project(result.output, output[rows, block.slice, :])
                counters[name].observe(result.cost)
        return output, {s.work.name: counters[s.work.name].finish(projection, len(s.work.ids))
                        for s in batch.spans}
