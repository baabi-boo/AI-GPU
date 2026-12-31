# SPDX-License-Identifier: Apache-2.0
"""Tiled loading and explicit residency of packed routed parameters."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import numpy as np

from ..config import ModelConfig
from ..errors import InvalidModel, ResourceLimit, array, check, integer, readonly, state
from ..native_attention import _trusted_file
from ..parameters import ParameterSource
from .backend import NativeExperts
from .shape import Network, Operation


@dataclass(frozen=True, slots=True)
class ExpertOptions:
    """Omit library to borrow the decoder's active native device session."""

    library: Path | None = None
    cache_bytes: int = 1 << 26
    alignment: int = 1
    host_bytes: int | None = None
    workers: int | None = None

    def __post_init__(self):
        if self.library is not None:
            object.__setattr__(self, "library", _trusted_file(self.library))
        check(self.workers is None or self.library is not None, "workers require an explicit host library")
        object.__setattr__(self, "cache_bytes", integer(self.cache_bytes, "cache_bytes", 0, 1 << 50))
        object.__setattr__(self, "alignment", integer(self.alignment, "alignment", 1, 1 << 20))
        for key, high in (("host_bytes", 1 << 50), ("workers", 65536)):
            value = getattr(self, key)
            if value is not None:
                object.__setattr__(self, key, integer(value, key, 1, high))

    @property
    def on_device(self):
        return self.library is None

    def open(self, attention):
        if self.on_device:
            return NativeExperts(session=attention, host_bytes=self.host_bytes)
        return NativeExperts(library=self.library, workers=self.workers, host_bytes=self.host_bytes)

    def layers(self, config):
        check(isinstance(config, ModelConfig), "expected a model configuration")
        indices = tuple(i for i in range(config.layers) if config.uses_experts(i))
        check(indices, "native experts requested for a dense model", InvalidModel)
        return indices

    def chunk(self, config, options, storage):
        self.layers(config)
        spec = config.mixture
        rows = min(options.expert_chunk, options.max_batch_tokens, options.score_limit // spec.experts)
        width = max(config.hidden, spec.experts, spec.shared_width)
        rows = min(rows, storage.output_bytes // (width * 4))
        check(rows > 0, "cannot process one routed token", ResourceLimit)
        return rows

    def describe(self, config, options, storage, *, host_limit=None):
        indices = self.layers(config)
        chunk = self.chunk(config, options, storage)
        net = Network.for_model(config, indices[0], alignment=self.alignment)
        op = Operation(net, chunk, residual=bool(config.mixture.shared_width))
        limit = self.host_bytes if self.host_bytes is not None else host_limit
        if limit is None:
            limit = 1 << 28
        check(op.host_bytes <= limit, "expert tile cannot fit payload budget", ResourceLimit)
        return {"backend": "native" if self.on_device else "host", "layers": indices,
                "tile": op.as_record(), "host_limit": limit, "cache_limit": self.cache_bytes,
                "resident_layers": min(len(indices), self.cache_bytes // net.weight_bytes),
                "workspace_validated": False}


@dataclass(frozen=True, slots=True)
class PackingStats:
    builds: int
    hits: int
    evictions: int
    reads: int
    expanded_bytes: int
    retained_layers: tuple[int, ...]
    resident_bytes: int
    peak_bytes: int


class ExpertStore:
    """Stack one layer at a time in canonical [expert, output, input] order.

    The retained set has its own LRU. The separate per-call host budget
    includes a complete stack even on a hit, so an uncached layer never
    requires materializing more parameter bytes than were planned.
    """

    def __init__(self, source, policy, *, staging_limit):
        check(isinstance(source, ParameterSource) and not source.closed, "invalid parameter source")
        check(isinstance(policy, ExpertOptions), "expected expert options")
        self.source = source
        self.policy = policy
        self.staging_limit = integer(staging_limit, "expert staging limit", 1)
        self._cache = OrderedDict()
        self._resident = self._peak = self._builds = self._hits = 0
        self._read = self._bytes = self._evictions = 0

    def stats(self):
        return PackingStats(self._builds, self._hits, self._evictions, self._read, self._bytes,
                            tuple(self._cache), self._resident, self._peak)

    def clear(self):
        self._cache.clear()
        self._resident = 0

    def audit(self):
        total = 0
        for layer, stack in self._cache.items():
            expected = Network.for_model(self.source.config, layer, alignment=self.policy.alignment)
            shapes = expected.parameter_shapes()
            state(shapes.keys() == stack.keys(), "missing packed parameter")
            for key, shape in shapes.items():
                value = stack[key]
                state(value.flags.c_contiguous and value.flags.aligned and not value.flags.writeable,
                      "noncanonical expert storage")
                array(value, shape, key, exact_dtype=np.float32)
                total += value.nbytes
        state(total == self._resident <= self._peak <= self.policy.cache_bytes,
              "incorrect packed parameter footprint")
        return self.stats()

    def _copy(self, name, dest):
        position = 0
        for offset, block in self.source.tiles(name):
            stop = offset + len(block)
            state(offset == position and stop <= len(dest) and block.shape[1:] == dest.shape[1:],
                  "incorrect packed parameter tile")
            dest[offset:stop] = block
            self._read += 1
            self._bytes += block.nbytes
            position = stop
        state(position == len(dest), "incomplete packed expert weights")

    def _load(self, layer, network):
        prefix = f"model.layers.{layer}.mlp"
        buffers = {key: np.empty(shape, dtype=np.float32)
                   for key, shape in network.parameter_shapes().items()}
        if network.gate.correction:
            self._copy(prefix + ".gate.e_score_correction_bias", buffers["correction"])
        for index in range(network.gate.experts):
            for projection in ("gate", "up", "down"):
                path = f"{prefix}.experts.{index}.{projection}_proj"
                self._copy(path + ".weight", buffers[projection][index])
                if network.biases:
                    self._copy(path + ".bias", buffers[projection + "_bias"][index])
        state(sum(x.nbytes for x in buffers.values()) == network.weight_bytes,
              "incorrect packed parameter size")
        return MappingProxyType({k: readonly(v) for k, v in buffers.items()})

    def get(self, layer):
        self.source._ensure()
        layer = integer(layer, "layer", 0, self.source.config.layers - 1)
        if layer in self._cache:
            self._hits += 1
            self._cache.move_to_end(layer)
            return self._cache[layer]
        network = Network.for_model(self.source.config, layer, alignment=self.policy.alignment)
        size = network.weight_bytes
        check(size <= self.staging_limit, "packed experts exceed host staging", ResourceLimit)
        try:
            stack = self._load(layer, network)
        except MemoryError as exc:
            raise ResourceLimit("cannot allocate packed expert parameters") from exc
        self._builds += 1
        if size <= self.policy.cache_bytes:
            while self._resident + size > self.policy.cache_bytes:
                _, victim = self._cache.popitem(last=False)
                self._resident -= sum(x.nbytes for x in victim.values())
                self._evictions += 1
            self._cache[layer] = stack
            self._resident += size
            self._peak = max(self._peak, self._resident)
        return stack
