# SPDX-License-Identifier: Apache-2.0
"""Static model specialization and separate inference, training and merge entry points."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..ir import Constant, Graph, Input, InvalidIR, Tensor, fingerprint
from ..ir.codec import MAX_DOCUMENT, encode_json, type_record
from ..ir.types import integer
from ..training.state import bind
from .config import Recipe
from .geometry import Projection, projections
from .lower import adapted_graph, graph_work, merge_graph


def _freeze(source, layers, base):
    expected = {p.geometry.weight: p.geometry.base for p in layers if not p.geometry.constant}
    resolved = bind({} if base is None else base, expected, "base weight")
    stored = sum(t.type.nbytes for t in source.constants)+sum(t.nbytes for t in expected.values())
    if stored > MAX_DOCUMENT*3//4:
        raise InvalidIR("frozen weights exceed TensorIR interchange capacity")
    frozen = source.specialize(resolved)
    values = {p.geometry.weight: frozen.values[p.geometry.weight].value for p in layers}
    for name, value in values.items():
        if not np.isfinite(value.array()).all():
            raise InvalidIR(f"{name}: expected a finite projection base")
    return frozen, values


def _summary(graph):
    return {
        "sha256": fingerprint(graph), "nodes": len(graph.nodes), "element_work": graph_work(graph),
        "inputs": {p.name: type_record(p.type) for p in graph.inputs},
        "outputs": {k: type_record(graph.types[k]) for k in graph.outputs},
    }


@dataclass(frozen=True, slots=True, init=False)
class Plan:
    """Pin the parameter values an adapter was initialized and trained against.

    Only targeted graph arguments become constants. Other source inputs
    stay explicit, including any external frozen parameters.
    """

    source: Graph
    recipe: Recipe
    layers: tuple[Projection, ...]
    base: Mapping[str, Tensor]
    original: Graph
    inference: Graph
    training: Graph
    merge: Graph
    digest: str

    def __init__(self, source, recipe, base=None):
        layers = projections(source, recipe)
        original, values = _freeze(source, layers, base)
        policy = recipe.policy
        forward = adapted_graph(original, layers, policy, training=False)
        if any(p.masks for p in layers):
            training = adapted_graph(original, layers, policy, training=True)
        else:
            training = forward
        merge = merge_graph(original, layers, policy)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "recipe", recipe)
        object.__setattr__(self, "layers", layers)
        object.__setattr__(self, "base", MappingProxyType(values))
        object.__setattr__(self, "original", original)
        object.__setattr__(self, "inference", forward)
        object.__setattr__(self, "training", training)
        object.__setattr__(self, "merge", merge)
        digest = hashlib.sha256(encode_json(self.describe())).hexdigest()
        object.__setattr__(self, "digest", digest)

    @classmethod
    def from_checkpoint(cls, source, recipe, path, *, max_bytes=48 << 20):
        """Load an exact checkpoint of the targets that are still source inputs."""
        from ..frontend import read_checkpoint
        layers = projections(source, recipe)
        needed = [p.geometry.weight for p in layers if not p.geometry.constant]
        if not needed:
            raise InvalidIR("all projection targets are already embedded")
        graph = Graph("projection_weights", tuple(Input(k, source.types[k]) for k in needed),
                      (), (), tuple(needed))
        return cls(source, recipe, read_checkpoint(graph, path, max_bytes=max_bytes))

    @property
    def parameters(self):
        return {k: t for p in self.layers for k, t in p.types.items()}

    @property
    def arguments(self):
        return {arg.name: arg.type for arg in self.original.inputs}

    @property
    def keep(self):
        return tuple(mask for p in self.layers for mask in p.masks)

    @property
    def merged_types(self):
        return {p.merged: p.geometry.base for p in self.layers}

    @property
    def parameter_bytes(self):
        return sum(p.parameter_bytes for p in self.layers)

    def layer(self, name):
        for p in self.layers:
            if p.geometry.weight == name:
                return p
        raise InvalidIR(f"{name}: no selected projection")

    def bind(self, parameters):
        from .bank import Bank
        return Bank(self, parameters)

    def initialize(self, *, seed=0):
        from .bank import initialize
        return initialize(self, seed=seed)

    def read(self, path, **options):
        from .bank import Bank
        return Bank.read(self, path, **options)

    def read_masks(self, data):
        return bind(data, {m.name: m.type for m in self.keep}, "adapter keep mask")

    def sample(self, *, seed=0, attempt=0):
        """Draw masks from site-local streams without consuming a global generator."""
        from .bank import generator
        integer(seed, "dropout seed", 0, (1 << 64)-1)
        integer(attempt, "dropout attempt", 0, (1 << 63)-1)
        result = {}
        for mask in self.keep:
            rng = generator(seed, "dropout", mask.site, attempt)
            data = bytearray()
            left = mask.type.numel
            while left:
                size = min(65536, left)
                data.extend((rng.random(size) >= mask.probability).tobytes())
                left -= size
            result[mask.name] = Tensor(mask.type, bytes(data))
        return result

    def batch(self, inputs, *, keep=None, seed=None, attempt=0):
        """Package a source microbatch and explicitly supplied or reproducible dropout decisions."""
        data = bind(inputs, self.arguments, "projection source")
        if keep is not None and seed is not None:
            raise InvalidIR("choose explicit keep masks or a dropout seed")
        if seed is not None:
            if not self.keep:
                raise InvalidIR("a seed requires active adapter dropout")
            masks = self.sample(seed=seed, attempt=attempt)
        else:
            if type(attempt) is not int or attempt != 0:
                raise InvalidIR("a dropout attempt counter requires a seed")
            masks = self.read_masks({} if keep is None else keep)
        return {**data, **masks}

    def program(self, recipe, **settings):
        """Compile an existing optimizer recipe only if it targets precisely the adapter."""
        from ..training import Program, Recipe as OptimizerRecipe
        if type(recipe) is not OptimizerRecipe or set(recipe.parameters) != set(self.parameters):
            raise InvalidIR("training must bind precisely the selected adapter parameters")
        return Program(self.training, recipe, **settings)

    def complete_merge(self, outputs):
        """Check the merge ports, then construct a clean source graph with new frozen weights."""
        values = bind(outputs, self.merged_types, "merge result")
        weights = {}
        for p in self.layers:
            tensor = values[p.merged]
            if not np.isfinite(tensor.array()).all():
                raise InvalidIR(f"{p.geometry.weight}: nonfinite merged parameter")
            weights[p.geometry.weight] = tensor
        constants = tuple(Constant(v.name, weights[v.name]) if v.name in weights else v
                          for v in self.original.constants)
        graph = self.original
        return Graph(graph.name, graph.inputs, constants, graph.nodes, graph.outputs)

    def describe(self):
        return {
            "format": "aigpu.adapters.plan.v1", "recipe": self.recipe.describe(),
            "source_sha256": fingerprint(self.source), "base_sha256": fingerprint(self.original),
            "weights": {k: v.digest() for k, v in self.base.items()},
            "base_bytes": sum(v.type.nbytes for v in self.base.values()),
            "parameter_bytes": self.parameter_bytes, "mask_bytes": sum(m.type.nbytes for m in self.keep),
            "layers": [layer.describe() for layer in self.layers],
            "inference": _summary(self.inference), "training": _summary(self.training),
            "merge": _summary(self.merge),
        }
