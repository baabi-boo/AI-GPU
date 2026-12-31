# SPDX-License-Identifier: Apache-2.0
"""Local sparse checkpoints with fused route, dispatch and gated expert kernels."""

from __future__ import annotations

from dataclasses import asdict

import numpy as np

from ..errors import ResourceLimit, array, check, state
from ..layers import finite, gated_mlp
from ..model import Decoder, ModelOptions
from ..parameters import ArrayWeights, SafeWeights, Storage
from ..routing import DispatchStats, sigmoid
from .shape import Network, Operation
from .weights import ExpertOptions, ExpertStore


class RoutedLayer:
    """Keep the router projection and shared branch on the decoder host."""

    def __init__(self, stack, backend, layer, *, chunk):
        self.layer = layer
        self.stack = stack
        self.weights = stack.source
        self.backend = backend
        self.root = f"model.layers.{layer}.mlp"
        self.network = Network.for_model(self.weights.config, layer, alignment=stack.policy.alignment)
        self.spec = self.weights.config.mixture
        self.chunk = chunk

    def operation(self, count):
        return Operation(self.network, count, residual=bool(self.spec.shared_width))

    def _shared(self, hidden):
        name = "shared_expert" if self.spec.shared_gate else "shared_experts"
        value = gated_mlp(self.weights, f"{self.root}.{name}", hidden, self.weights.config.activation)
        if self.spec.shared_gate:
            gate = self.weights.linear(f"{self.root}.shared_expert_gate", hidden)
            value *= sigmoid(gate)
        return finite(value, "shared expert result")

    def _run(self, hidden, parameters):
        op = self.operation(len(hidden))
        extra = {"residual": self._shared(hidden)} if op.residual else {}
        logits = self.weights.linear(self.root + ".gate", hidden)
        result = self.backend.execute(op, input=hidden, logits=logits, **parameters, **extra)
        state(result.load.dropped == result.load.disabled == 0,
              "an expert request was dropped in a lossless decoder")
        return result

    def __call__(self, hidden):
        count = len(hidden)
        check(count > 0, "empty expert input")
        check(count * self.network.outputs * 4 <= self.weights.storage.output_bytes,
              "expert result too large", ResourceLimit)
        array(hidden, (count, self.network.inputs), "hidden states", exact_dtype=np.float32)
        # Even on a cache miss, validate the largest tile before reading
        # the expert stack or executing the first shared/router projection.
        self.backend.requirements(self.operation(min(count, self.chunk)))
        parameters = self.stack.get(self.layer)
        output = np.empty_like(hidden, order="C")
        counts = np.zeros(self.spec.experts, np.int64)
        calls = 0
        for start in range(0, count, self.chunk):
            tile = slice(start, min(start + self.chunk, count))
            result = self._run(hidden[tile], parameters)
            output[tile] = result.y
            counts += result.counts
            calls += 1
            del result
        assignments = count * self.spec.selected
        state(int(counts.sum()) == assignments, "incomplete expert layer")
        peak = int(counts.max())
        ratio = peak * self.spec.experts / assignments
        return output, DispatchStats(count, calls, assignments, int(np.count_nonzero(counts)), peak,
                                     ratio, tuple(int(n) for n in counts))


class ExpertDecoder(Decoder):
    """Attach an exclusive expert provider without taking ownership of attention."""

    def __init__(self, weights, *, experts, options=ModelOptions(), attention=None):
        check(isinstance(experts, ExpertOptions), "expected expert options")
        check(isinstance(options, ModelOptions), "invalid decoder settings")
        self.experts = experts
        self.sparse_layers = experts.layers(weights.config)
        self.expert_backend = experts.open(attention)
        try:
            self.packed = ExpertStore(weights, experts, staging_limit=self.expert_backend.host_bytes)
            super().__init__(weights, options=options, attention=attention)
        except BaseException:
            self.expert_backend.close()
            raise

    def _build_layers(self):
        opts = self.options
        layers = super()._build_layers()
        chunk = self.experts.chunk(self.config, opts, self.weights.storage)
        for index in self.sparse_layers:
            layer = RoutedLayer(self.packed, self.expert_backend, index, chunk=chunk)
            layers[index].ffn = layer
        self.expert_chunk = chunk
        # All sparse layers in one supported checkpoint have equal widths.
        prototype = layers[self.sparse_layers[0]].ffn
        self.tile = self.expert_backend.requirements(prototype.operation(chunk))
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

    def counters(self):
        return {"layers": self.sparse_layers, "chunk": self.expert_chunk,
                "tile": self.tile.as_record(), "native": self.expert_backend.snapshot(),
                "packing": asdict(self.packed.stats())}

    def audit_experts(self):
        self._ensure()
        state(self.expert_backend.on_device == self.experts.on_device, "executor changed")
        state(all(isinstance(self.layers[i].ffn, RoutedLayer) for i in self.sparse_layers),
              "expert layer replaced")
        self.packed.audit()
        return self.counters()

    def close(self):
        if not self._closed:
            self.expert_backend.close()
            self.packed.clear()
            super().close()
