# SPDX-License-Identifier: Apache-2.0
"""Read source and per-client safetensors without interpreting tensor layout as route metadata."""

from __future__ import annotations

from collections.abc import Mapping

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, check_name, integer
from ..training.data import signature
from .batch import Batcher, _resize
from .resident import Model


def read_request(model, source, routes, *, max_bytes=256 << 20):
    """Load exactly one fixed-size invocation. Route controls are always supplied separately."""
    if type(model) is not Model:
        raise InvalidIR("expected a checked resident model")
    integer(max_bytes, "routed source read bytes", 1, MAX_ADDRESS)
    plan = model.plan
    if plan.request_bytes > max_bytes:
        raise InvalidIR("routed request exceeds the input byte limit")
    if not plan.arguments:
        if source is not None:
            raise InvalidIR("this deployment has no external source arguments")
        return model.request({}, routes)
    if source is None:
        raise InvalidIR("provide a source argument checkpoint")
    from ..frontend import read_checkpoint
    return model.request(read_checkpoint(plan.original, source, max_bytes=max_bytes), routes)


def read_clients(batcher, paths, assignments, *, max_bytes=256 << 20):
    """Preflight every client's leading dimension and aggregate bytes before reading payloads."""
    from ..frontend import checkpoint_types, read_checkpoint

    if type(batcher) is not Batcher or not isinstance(paths, Mapping) or not isinstance(assignments, Mapping):
        raise InvalidIR("expected a batcher, client checkpoint paths and named route assignments")
    integer(max_bytes, "client input bytes", 1, MAX_ADDRESS)
    integer(len(paths), "number of clients", 1, 65536)
    if set(paths) != set(assignments):
        raise InvalidIR("client labels differ between checkpoints and route assignments")
    proof = batcher.proof
    arguments = {k: batcher.arguments[k] for k in proof.batched}
    witness = signature(arguments)
    staged = []
    total = 0
    index_bytes = sum(c.type.nbytes for c in batcher.plan.controls)//proof.capacity
    for name, path in paths.items():
        check_name(name, "client")
        shapes = checkpoint_types(witness, path)
        first = shapes[proof.batched[0]]
        if not first.rank:
            raise InvalidIR("client leading dimension is absent")
        count = integer(first.shape[0], "client rows", 1, proof.capacity)
        for key, spec in arguments.items():
            if shapes[key] != _resize(spec, count):
                raise InvalidIR(f"{name}: incorrect per-client shape for {key}")
        total += count*index_bytes+sum(spec.nbytes for spec in shapes.values())
        if total > max_bytes:
            raise InvalidIR("aggregate client bytes exceed the input limit")
        staged.append((name, path, count))
    result = []
    for name, path, count in staged:
        graph = signature({k: _resize(t, count) for k, t in arguments.items()})
        args = read_checkpoint(graph, path, max_bytes=max_bytes)
        result.append(batcher.item(name, args, assignments[name]))
    return tuple(result)
