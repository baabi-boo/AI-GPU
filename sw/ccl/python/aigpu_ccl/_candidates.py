# SPDX-License-Identifier: Apache-2.0
"""Stable rank-local expert selection with candidate records sent only to owners."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from ._util import choice, integer, sequence
from .routing import (ExpertSlice, Source, Target, _MAX_ASSIGNMENTS, _MAX_EXPERTS,
                      _freeze, _limits, _ranges, _select, _validate)
from .transport import Report

# All fields are little-endian. Candidate rows hold token, top-k lane,
# expert ID and a float32 probability as its four storage bytes.
_INPUT = struct.Struct("<II")
_CONFIG = struct.Struct("<4sIIBB")
_PHASE = struct.Struct("<4sQB")
_POLICIES = ("first", "score")


def phase(sequence_number, stage):
    return _PHASE.pack(b"EXP1", sequence_number, stage)


@dataclass(frozen=True, slots=True)
class Geometry:
    batches: tuple[tuple[int, int], ...]
    report: Report


@dataclass(frozen=True, slots=True, eq=False)
class Configuration:
    owners: np.ndarray
    limits: np.ndarray
    budget: int
    policy: str
    normalize: bool

    @classmethod
    def create(cls, size, placement, capacity, policy, normalize, max_assignments):
        entries = sequence(placement, "expert owners", _MAX_EXPERTS, 1)
        owners = np.array([integer(v, "expert owner", size - 1) for v in entries], dtype=np.int64)
        budget = integer(max_assignments, "max_assignments", _MAX_ASSIGNMENTS)
        limits = _limits(capacity, owners.size, budget)
        choice(policy, _POLICIES, "policy")
        if not isinstance(normalize, bool):
            raise TypeError("normalize must be bool")
        return cls(owners, limits, budget, policy, normalize)

    def serialize(self):
        header = _CONFIG.pack(b"ECF1", self.owners.size, self.budget,
                              _POLICIES.index(self.policy), self.normalize)
        return header + self.owners.astype("u1").tobytes() + self.limits.astype("<u4").tobytes()

    def agree(self, group, comm, ids, weights, call):
        _validate([ids], [weights], self.owners.size, self.budget)
        config = self.serialize()
        local = _INPUT.pack(*ids.shape) + config
        gathered = group.session._gather(comm, local, call)
        batches = []
        total = 0
        for rank, data in enumerate(gathered.records):
            if data[_INPUT.size:] != config:
                raise ValueError(f"rank {rank} uses a different expert configuration")
            tokens, width = _INPUT.unpack_from(data)
            if not 1 <= width <= self.owners.size:
                raise ValueError(f"rank {rank} has an invalid top-k width")
            total += tokens * width
            if total > self.budget:
                raise ValueError("aggregate expert assignment budget exceeded")
            batches.append((tokens, width))
        return Geometry(tuple(batches), gathered.report)


@dataclass(frozen=True, slots=True, eq=False)
class Outbound:
    packets: np.ndarray
    counts: tuple[int, ...]
    order: np.ndarray
    destinations: np.ndarray

    @classmethod
    def create(cls, config, ids, weights, size):
        scores = weights.ravel()
        experts = ids.ravel()
        active = np.flatnonzero(scores > 0)
        owner = config.owners[experts[active]]
        # Sort by destination only. Preserve token-major lane order
        # within each source-destination pair for deterministic ties.
        position = np.argsort(owner, kind="stable")
        order = active[position]
        destinations = owner[position]
        counts = tuple(map(int, np.bincount(destinations, minlength=size)))
        records = np.empty((len(order), 4), dtype="<u4")
        records[:, 0], records[:, 1] = np.divmod(order, ids.shape[1])
        records[:, 2] = experts[order]
        records[:, 3] = scores[order].view("<u4")
        return cls(records.view(np.int8), counts, order, destinations)

    def source(self, weights, mask, normalize):
        if mask.shape != (self.order.size,) or np.any((mask != 0) & (mask != 1)):
            raise ValueError("invalid returned expert acceptance mask")
        selected = mask.astype(bool)
        positions = self.order[selected]
        owners = self.destinations[selected]
        counts = tuple(map(int, np.bincount(owners, minlength=len(self.counts))))
        tokens, width = weights.shape
        rows, lanes = np.divmod(positions, width)
        fanout = np.bincount(rows, minlength=tokens)
        scales = weights.ravel()[positions].astype(np.float64)
        if normalize and rows.size:
            total = np.bincount(rows, weights=scales, minlength=tokens)
            scales /= total[rows]
        combine_order = np.argsort(positions, kind="stable")
        source = Source(tokens, width, _freeze(rows), _freeze(lanes), _freeze(scales),
                        _freeze(combine_order), _freeze(fanout))
        return source, counts


@dataclass(frozen=True, slots=True)
class OwnerLoad:
    expert: int
    requested: int
    accepted: int


def _identity(records, incoming, batches):
    if records.shape != (sum(incoming), 16):
        raise ValueError("incorrect expert candidate packet shape")
    words = records.view("<u4")
    tokens = words[:, 0].astype(np.int64)
    lanes = words[:, 1].astype(np.int64)
    for span, (count, width) in zip(_ranges(incoming), batches, strict=True):
        local = tokens[span]
        lane = lanes[span]
        if np.any(local >= count) or np.any(lane >= width):
            raise ValueError("invalid source row or lane in candidate packet")
        ordinal = local * width + lane
        if np.any(ordinal[1:] <= ordinal[:-1]):
            raise ValueError("expert candidates are out of order")
    return tokens, lanes


def _target(winners, source, tokens, lanes, experts, owned, accepted):
    grouped_order = np.argsort(experts[winners], kind="stable")
    grouped = winners[grouped_order]
    inverse = np.empty_like(grouped_order)
    inverse[grouped_order] = np.arange(grouped_order.size)
    slices = tuple(ExpertSlice(int(index), part.start, part.stop)
                   for index, part in zip(owned, _ranges(accepted[owned]), strict=True))
    return Target(slices, _freeze(source[grouped]), _freeze(tokens[grouped]),
                  _freeze(lanes[grouped]), _freeze(grouped_order), _freeze(inverse))


@dataclass(frozen=True, slots=True, eq=False)
class Decisions:
    target: Target
    loads: tuple[OwnerLoad, ...]
    mask: np.ndarray
    counts: tuple[int, ...]

    @classmethod
    def select(cls, config, layout, rank, records, incoming):
        tokens, lanes = _identity(records, incoming, layout.batches)
        words = records.view("<u4")
        experts = words[:, 2].astype(np.int64)
        weights = words[:, 3].view("<f4")
        if np.any(experts >= config.owners.size) or np.any(config.owners[experts] != rank):
            raise ValueError("candidate reached the wrong expert owner")
        if not np.isfinite(weights).all() or np.any(weights <= 0):
            raise ValueError("invalid candidate probability")
        winners, requested, accepted = _select(experts, weights, config.limits, config.policy)
        owned = np.flatnonzero(config.owners == rank)
        loads = tuple(OwnerLoad(int(i), int(requested[i]), int(accepted[i])) for i in owned)
        sources = np.repeat(np.arange(len(incoming)), incoming)
        target = _target(winners, sources, tokens, lanes, experts, owned, accepted)
        mask = np.zeros(len(records), dtype=np.int8)
        mask[winners] = 1
        counts = tuple(map(int, np.bincount(sources[winners], minlength=len(incoming))))
        return cls(target, loads, mask, counts)
