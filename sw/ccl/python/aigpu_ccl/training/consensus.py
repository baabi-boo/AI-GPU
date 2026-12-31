# SPDX-License-Identifier: Apache-2.0
"""Rank-ordered clipping, per-layer trust ratios and synchronous numerical decisions."""

from __future__ import annotations

import math
import struct

from .arithmetic import NumericalIssue, squared
from .progress import Failure


_STAGES = ("input", "pending", "velocity", "first", "second", "direction", "master", "average",
           "weights")
_VOTE = struct.Struct("<HB")
_NORM = struct.Struct("<d")
_LAYER = struct.Struct("<dd")


def _unpack(record, data):
    if len(data) != record.size:
        raise ValueError("optimizer statistic has the wrong size")
    values = record.unpack(data)
    if not all(math.isfinite(x) and x >= 0 for x in values):
        raise ValueError("optimizer statistic must be finite and nonnegative")
    return values


def attempt(tx, layout, stage, operation, *args):
    """Run a private numerical proposal, then share at most one veto per worker."""
    issue = b""
    value = None
    try:
        value = operation(*args)
    except NumericalIssue as error:
        index = layout.placement.names.index(error.name)
        issue = _VOTE.pack(index, _STAGES.index(error.stage))
    failures = []
    for rank, payload in enumerate(tx._gather(stage, issue)):
        if payload:
            if len(payload) != _VOTE.size:
                raise ValueError("invalid optimizer veto length")
            index, reason = _VOTE.unpack(payload)
            if index >= len(layout.placement) or reason >= len(_STAGES):
                raise ValueError("invalid optimizer veto field")
            name = layout.placement.names[index]
            failures.append(Failure(rank, name, _STAGES[reason]))
    return value, tuple(failures)


def gradient_norm(tx, gradients):
    """Each global element contributes exactly once, after reduce-scatter and accumulation."""
    local = math.fsum(squared(value) for value in gradients.values())
    records = tx._gather("gradient_norm", _NORM.pack(local))
    return math.sqrt(math.fsum(_unpack(_NORM, row)[0] for row in records))


def _record(layout, name, prior, directions):
    if name not in directions:
        return _LAYER.pack(0.0, 0.0)
    weight = prior[layout.slots[name]["master"]]
    return _LAYER.pack(squared(weight), squared(directions[name]))


def _ratio(method, pairs):
    parameter = math.fsum(p[0] for p in pairs)
    update = math.fsum(p[1] for p in pairs)
    if not parameter or not update:
        return 1.0
    trust = math.sqrt(parameter) / math.sqrt(update)
    return trust if method.cap is None else min(method.cap, trust)


def layer_ratios(tx, layout, prior, directions):
    """Pack one pair of squared norms per LAMB layer, bounded by metadata limits."""
    if not layout.layers:
        return {}
    limits = tx.group.session.limits
    room = (limits.gathered_bytes - 4 * (tx.size + 1)) // tx.size
    count = min(16 << 10, limits.metadata_bytes, room) // _LAYER.size
    if count < 1:
        raise ValueError("insufficient metadata for a layer norm")
    result = {}
    for start in range(0, len(layout.layers), count):
        names = layout.layers[start:start + count]
        data = b"".join(_record(layout, name, prior, directions) for name in names)
        rows = tx._gather("layer_norms", data)
        if any(len(row) != len(data) for row in rows):
            raise ValueError("unequal optimizer layer statistics")
        for index, name in enumerate(names):
            first = index * _LAYER.size
            part = slice(first, first + _LAYER.size)
            pairs = tuple(_unpack(_LAYER, row[part]) for row in rows)
            result[name] = _ratio(layout.parameters[name].method, pairs)
    return result
