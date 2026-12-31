# SPDX-License-Identifier: Apache-2.0
"""Immutable adapter weights with reproducible initialization and checkpoint provenance."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.codec import encode_json
from ..ir.types import integer
from ..reference import evaluate
from ..training.data import signature
from ..training.state import bind
from .plan import Plan


FORMAT = "aigpu.adapters.bank.v1"


def generator(seed, role, name, attempt):
    """Separate streams by address so adding another projection does not perturb a draw."""
    key = encode_json([seed, role, name, attempt])
    words = np.frombuffer(hashlib.sha256(key).digest(), dtype="<u4")
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(words)))


def initialize(plan, *, seed=0):
    """Use uniform fan-in initialization for A and zeros for B."""
    integer(seed, "factor seed", 0, (1 << 64)-1)
    if type(plan) is not Plan:
        raise InvalidIR("expected an adapter plan")
    values = {}
    for layer in plan.layers:
        types = layer.types
        site = layer.geometry
        rng = generator(seed, "fan-in", site.weight, 0)
        span = site.features**-.5
        a = rng.uniform(-span, span, size=types[layer.a].shape)
        values[layer.a] = Tensor.from_array(a, types[layer.a])
        values[layer.b] = Tensor.splat(types[layer.b], 0.)
        if layer.magnitude is not None:
            original = site.canonical(plan.base[site.weight])
            lengths = np.linalg.norm(original.astype(np.float64), axis=-1)
            initial = np.maximum(lengths, layer.target.floor)
            values[layer.magnitude] = Tensor.from_array(initial, types[layer.magnitude])
    return Bank(plan, values)


def _validate_program(plan, program):
    from ..training import Program
    if (type(program) is not Program or program.source != plan.training
            or program.parameter_types != plan.parameters):
        raise InvalidIR("training program differs from the selected adapter graph")


@dataclass(frozen=True, slots=True, init=False)
class Bank:
    plan: Plan = field(repr=False)
    values: Mapping[str, Tensor]
    digest: str

    def __init__(self, plan, parameters):
        if type(plan) is not Plan:
            raise InvalidIR("expected an adapter plan")
        data = bind(parameters, plan.parameters, "adapter bank")
        records = {}
        for name, value in data.items():
            if not np.isfinite(value.array()).all():
                raise InvalidIR(f"{name}: nonfinite adapter weight")
            records[name] = value.digest()
        identity = {"format": FORMAT, "plan": plan.digest, "parameters": records}
        object.__setattr__(self, "plan", plan)
        object.__setattr__(self, "values", MappingProxyType(data))
        object.__setattr__(self, "digest", hashlib.sha256(encode_json(identity)).hexdigest())

    @classmethod
    def from_state(cls, plan, program, state):
        """Extract the accepted factor weights without any incomplete gradient window."""
        from ..training import State
        if type(plan) is not Plan:
            raise InvalidIR("expected an adapter plan")
        _validate_program(plan, program)
        if type(state) is not State or state.program_sha256 != program.digest:
            raise InvalidIR("training state disagrees with its recipe")
        return cls(plan, state.parameters)

    def initial(self, program):
        _validate_program(self.plan, program)
        return program.initial(self.values)

    def inference_inputs(self, arguments):
        return {**bind(arguments, self.plan.arguments, "projection source"), **self.values}

    def training_inputs(self, arguments, **sampling):
        return {**self.plan.batch(arguments, **sampling), **self.values}

    def inference_graph(self):
        """Bind the factors and remove training masks while preserving a parallel path."""
        return self.plan.inference.specialize(self.values)

    def merge_reference(self):
        results = evaluate(self.plan.merge, self.values, limits=self.plan.recipe.policy.limits)
        return self.plan.complete_merge(results)

    def reference(self, inputs):
        return evaluate(self.plan.inference, self.inference_inputs(inputs),
                        limits=self.plan.recipe.policy.limits)

    def describe(self):
        return {
            "plan_sha256": self.plan.digest, "bank_sha256": self.digest,
            "parameters": {name: tensor.digest() for name, tensor in self.values.items()},
            "parameter_bytes": self.plan.parameter_bytes,
        }

    def _metadata(self):
        return {"format": FORMAT, "plan_sha256": self.plan.digest, "bank_sha256": self.digest}

    def write(self, directory, *, max_shard_bytes=2 << 30):
        from ..frontend import write_checkpoint
        return write_checkpoint(directory, self.values, metadata=self._metadata(),
                                max_shard_bytes=max_shard_bytes)

    @classmethod
    def read(cls, plan, directory, *, expected_sha256=None):
        from aigpu_sdk.weights import open_weights
        from ..frontend import load_bindings
        if type(plan) is not Plan:
            raise InvalidIR("expected an adapter plan")
        with open_weights(directory) as archive:
            meta = dict(archive.metadata)
            if (set(meta) != {"format", "plan_sha256", "bank_sha256"}
                    or meta["format"] != FORMAT or meta["plan_sha256"] != plan.digest):
                raise InvalidIR("adapter checkpoint is for another model or recipe")
            if expected_sha256 is not None and meta["bank_sha256"] != expected_sha256:
                raise InvalidIR("adapter checkpoint differs from pinned identity")
            for name in archive:
                if dict(archive.shard_metadata(name)) != meta:
                    raise InvalidIR("inconsistent adapter metadata across shards")
            values = load_bindings(signature(plan.parameters), archive, exact=True,
                                   max_bytes=plan.parameter_bytes)
        result = cls(plan, values)
        if meta != result._metadata():
            raise InvalidIR("adapter payload differs from the specified bank")
        return result
