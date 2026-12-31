# SPDX-License-Identifier: Apache-2.0
"""Pack storage words without converting low-precision factors through host arithmetic."""

from __future__ import annotations

import numpy as np

from ..adapters.lower import graph_work
from ..ir import InvalidIR, Tensor
from ..ir.tensor import storage_dtype
from ..reference import evaluate


def _words(tensor):
    t = tensor.type
    raw = np.frombuffer(tensor.data, dtype=storage_dtype(t.dtype))
    return raw.reshape(t.physical_shape).transpose(t.storage_order)


def _matrix(g, weight):
    words = _words(weight)
    if g.transpose:
        words = words.T
    return words.reshape(g.matrix_shape)


def _merged(bank, tables):
    keys = tuple(p.merged for p, t in zip(bank.plan.layers, tables, strict=True) if t.materialized)
    if not keys:
        return None
    return bank.plan.merge.slice(keys)


def _base(table, weight, data):
    if table.materialized:
        data[table.first][0] = _matrix(table.geometry, weight)


def _put(table, position, layer, values, merged, data):
    g = table.geometry
    if table.materialized:
        tensor = merged[layer.merged]
        if not np.isfinite(tensor.array()).all():
            raise InvalidIR(f"{g.weight}: router rejects a nonfinite materialized weight")
        data[table.first][position] = _matrix(g, tensor)
        return
    rank = layer.target.rank
    data[table.first][position, ..., :rank, :] = _words(values[layer.a])
    data[table.second][position, ..., :, :rank] = _words(values[layer.b])
    data[table.scales][position] = layer.target.scale


def pack(plan, banks):
    """Prepare a complete replacement transaction only after preflighting every bank."""
    if tuple(banks) != plan.labels[1:]:
        raise InvalidIR("named adapters differ from the routing plan slots")
    work = sum(t.numel for t in plan.parameters.values())
    for label, bank in banks.items():
        layers = bank.plan.layers
        if bank.plan.original != plan.original or len(layers) != len(plan.tables):
            raise InvalidIR(f"{label}: different frozen source model or selected layers")
        for table, layer in zip(plan.tables, layers, strict=True):
            table.validate(layer)
            if table.materialized and not plan.policy.materialize and layer.target.mode == "parallel":
                raise InvalidIR(f"{label}: parallel factors need explicit permission to materialize")
        graph = _merged(bank, plan.tables)
        if graph is not None:
            plan.policy.limits.check(graph)
            work += graph_work(graph)
        if work > plan.policy.max_pack_work:
            raise InvalidIR("table preparation exceeds work limit")

    data = {k: np.zeros(t.shape, dtype=storage_dtype(t.dtype)) for k, t in plan.parameters.items()}
    for table in plan.tables:
        base = plan.original.values[table.geometry.weight].value
        _base(table, base, data)
    for slot, bank in enumerate(banks.values(), 1):
        graph = _merged(bank, plan.tables)
        merged = {}
        if graph is not None:
            args = {arg.name: bank.values[arg.name] for arg in graph.inputs}
            merged = evaluate(graph, args, limits=plan.policy.limits)
        for table, layer in zip(plan.tables, bank.plan.layers, strict=True):
            _put(table, slot, layer, bank.values, merged, data)
    return {k: Tensor(t, data.pop(k).tobytes()) for k, t in plan.parameters.items()}, work
