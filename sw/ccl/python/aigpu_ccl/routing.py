# SPDX-License-Identifier: Apache-2.0
"""Global expert capacity selection and stable row permutations."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ._util import choice, integer, sequence

_MAX_EXPERTS = 65536
_MAX_ASSIGNMENTS = 1 << 24


def _freeze(array):
    # Back each private vector by immutable bytes. A read-only view of the
    # caller's storage can still be changed through another reference.
    return np.frombuffer(array.tobytes(), dtype=array.dtype)


def _matrix(value, name, types):
    if type(value) is not np.ndarray or value.dtype not in types:
        raise TypeError(f"{name} has an unsupported dtype")
    if value.ndim != 2 or not value.flags.c_contiguous or not value.flags.aligned:
        raise ValueError(f"{name} must be an aligned C-contiguous matrix")
    return value


def _limits(capacity, experts, total):
    if capacity is None:
        return np.full(experts, total, dtype=np.int64)
    if isinstance(capacity, (int, np.integer)):
        n = integer(capacity, "capacity")
        return np.full(experts, min(n, total), dtype=np.int64)
    sizes = sequence(capacity, "capacities", experts, experts)
    return np.array([min(integer(x, "capacity"), total) for x in sizes], dtype=np.int64)


def _validate(inputs, scores, experts, max_assignments):
    total = 0
    for rank, (ids, weights) in enumerate(zip(inputs, scores)):
        _matrix(ids, f"expert IDs on rank {rank}",
                (np.int32, np.int64, np.uint32, np.uint64))
        _matrix(weights, f"gate weights on rank {rank}", (np.float32,))
        if ids.shape != weights.shape or not 1 <= ids.shape[1] <= experts:
            raise ValueError("expected matching [tokens, top_k] IDs and gate weights")
        total += ids.size
        if total > max_assignments:
            raise ValueError("expert assignment budget exceeded")
        if np.any(ids < 0) or np.any(ids >= experts):
            raise ValueError(f"invalid expert ID on rank {rank}")
        if not np.all(np.isfinite(weights)) or np.any(weights < 0):
            raise ValueError("gate weights must be nonnegative and finite")
        if ids.shape[1] > 1:
            ordered = np.sort(ids, axis=1)
            if np.any(ordered[:, 1:] == ordered[:, :-1]):
                raise ValueError(f"repeated expert for one token on rank {rank}")
    return total


def _select(expert, weight, limits, policy):
    """Return surviving source-major slot numbers and per-expert counts."""
    active = np.flatnonzero(weight > 0)
    requested = np.bincount(expert[active], minlength=limits.size)
    if np.all(requested <= limits):
        return active, requested, requested
    # Lexsort is stable, so equal priorities retain source, token, lane order.
    if policy == "score":
        order = np.lexsort((-weight[active], expert[active]))
    else:
        order = np.argsort(expert[active], kind="stable")
    candidates = active[order]
    starts = np.cumsum(requested) - requested
    groups = expert[candidates]
    ordinal = np.arange(candidates.size) - starts[groups]
    winners = candidates[ordinal < limits[groups]]
    return np.sort(winners), requested, np.minimum(requested, limits)


def _ranges(counts):
    start = 0
    for count in counts:
        last = start + int(count)
        yield slice(start, last)
        start = last


@dataclass(frozen=True, slots=True)
class ExpertSlice:
    """The contiguous rows for one expert in a destination's grouped tensor."""
    expert: int
    start: int
    stop: int

    @property
    def rows(self):
        return slice(self.start, self.stop)


@dataclass(frozen=True, slots=True, eq=False)
class Source:
    """Rows in destination-major send order, and their reduction order."""
    tokens: int
    top_k: int
    rows: np.ndarray
    lanes: np.ndarray
    weights: np.ndarray
    reduction_order: np.ndarray
    fanout: np.ndarray


@dataclass(frozen=True, slots=True, eq=False)
class Target:
    """Destination metadata ordered by expert, then source, token and lane."""
    slices: tuple[ExpertSlice, ...]
    source_ranks: np.ndarray
    source_rows: np.ndarray
    source_lanes: np.ndarray
    from_wire: np.ndarray
    to_wire: np.ndarray


def _sources(inputs, selected, counts, local, weights, normalize):
    result = []
    for ids, span in zip(inputs, _ranges(counts.sum(axis=1))):
        indices = selected[span]
        tokens, k = ids.shape
        rows = local[indices] // k
        lanes = local[indices] % k
        coeff = weights[indices].astype(np.float64)
        if normalize and rows.size:
            denominators = np.bincount(rows, weights=coeff, minlength=tokens)
            coeff /= denominators[rows]
        fanout = np.bincount(rows, minlength=tokens)
        order = np.argsort(local[indices], kind="stable")
        result.append(Source(tokens, k, _freeze(rows), _freeze(lanes), _freeze(coeff),
                             _freeze(order), _freeze(fanout)))
    return tuple(result)


def _targets(owners, selected, counts, expert, accepted, source, local, top_k):
    result = []
    for rank, span in enumerate(_ranges(counts.sum(axis=0))):
        wire = selected[span]
        from_wire = np.argsort(expert[wire], kind="stable")
        to_wire = np.empty_like(from_wire)
        to_wire[from_wire] = np.arange(from_wire.size)
        grouped = wire[from_wire]
        ranks = source[grouped]
        rows = local[grouped] // top_k[ranks]
        lanes = local[grouped] % top_k[ranks]
        owned = np.flatnonzero(owners == rank)
        chunks = tuple(ExpertSlice(int(index), part.start, part.stop)
                       for index, part in zip(owned, _ranges(accepted[owned])))
        result.append(Target(chunks, _freeze(ranks), _freeze(rows), _freeze(lanes),
                             _freeze(from_wire), _freeze(to_wire)))
    return tuple(result)


class ExpertRouting:
    """Map global expert IDs to logical ranks and apply one global capacity.

    Inputs are one pair of integer expert IDs and float32 gate weights
    per rank, each with shape [tokens, top_k]. Different ranks may have
    different batch sizes and top_k values. Zero weight suppresses a slot.
    """

    __slots__ = ("_owners", "_sources", "_targets", "_counts", "_requested", "_accepted")

    def __init__(self, owners, expert_ids, weights, *, capacity=None, policy="score",
                 normalize=False, max_assignments=1 << 20):
        inputs = sequence(expert_ids, "expert IDs", minimum=1)
        ranks = len(inputs)
        scores = sequence(weights, "gate weights", ranks, ranks)
        entries = sequence(owners, "expert owners", _MAX_EXPERTS, 1)
        self._owners = tuple(integer(x, "expert owner", ranks - 1) for x in entries)
        placement = np.array(self._owners, dtype=np.int64)
        budget = integer(max_assignments, "assignment limit", _MAX_ASSIGNMENTS)
        total = _validate(inputs, scores, placement.size, budget)
        choice(policy, ("score", "first"), "capacity policy")
        if not isinstance(normalize, bool):
            raise TypeError("normalize must be bool")
        limits = _limits(capacity, placement.size, total)
        expert = np.concatenate([ids.ravel().astype(np.int64) for ids in inputs])
        weight = np.concatenate([values.ravel() for values in scores])
        winners, requested, accepted = _select(expert, weight, limits, policy)
        shares = np.array([ids.size for ids in inputs], dtype=np.int64)
        top_k = np.array([ids.shape[1] for ids in inputs], dtype=np.int64)
        source = np.repeat(np.arange(ranks), shares)
        local = np.arange(total) - (np.cumsum(shares) - shares)[source]
        destination = placement[expert[winners]]
        origin = source[winners]
        counts = np.bincount(origin * ranks + destination, minlength=ranks * ranks)
        matrix = counts.reshape(ranks, ranks)
        # Receivers recover the same source-major wire order using only
        # the agreed matrix. Within a pair, retain original token order.
        outgoing = winners[np.lexsort((destination, origin))]
        incoming = winners[np.lexsort((origin, destination))]
        self._sources = _sources(inputs, outgoing, matrix, local, weight, normalize)
        self._targets = _targets(placement, incoming, matrix, expert, accepted, source, local, top_k)
        self._counts = tuple(tuple(map(int, row)) for row in matrix)
        self._requested = tuple(map(int, requested))
        self._accepted = tuple(map(int, accepted))

    @property
    def owners(self):
        return self._owners

    @property
    def counts(self):
        """Source-major matrix. The return transfer uses its transpose."""
        return self._counts

    @property
    def requested(self):
        """Positive-weight assignments per expert before capacity selection."""
        return self._requested

    @property
    def accepted(self):
        return self._accepted

    @property
    def dropped(self):
        return sum(self.requested) - sum(self.accepted)

    @property
    def sources(self):
        return self._sources

    @property
    def targets(self):
        return self._targets

    @property
    def ranks(self):
        return len(self._sources)
