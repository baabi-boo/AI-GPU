# SPDX-License-Identifier: Apache-2.0
"""Rank-order aggregation and consistency checks over distributed sufficient statistics."""

from __future__ import annotations

import math

import numpy as np

from ..request import Request
from . import exposure, quality
from .report import At, CatalogStats, GroupReport, Report


def _reduce(tx, policy, local, catalog, reserved):
    count = len(policy.labels) * len(policy.cutoffs)
    width = quality.WIDTH + exposure.WIDTH
    size = count * width * 8
    tx.budget.admit(reserved + catalog.retained + (tx.size + 6) * size)
    packed = np.concatenate((local.result(), catalog.result()), axis=-1).astype("<f8", copy=False)
    row = packed.reshape(1, -1).view(np.int8)
    request = Request("all_gather", np.int8, (tx.size, size), lengths=(1,) * tx.size)
    raw = tx.execute(request, row)
    if raw.shape != request.shape or raw.dtype != np.int8:
        raise ValueError("invalid metric gather shape")
    values = raw.view("<f8").reshape((tx.size, *packed.shape))
    if not np.array_equal(values[tx.rank], packed):
        raise ValueError("local statistics differ from gathered record")
    total = np.empty_like(packed)
    for rank in values:
        if not np.all(np.isfinite(rank)) or np.any(rank < 0):
            raise ValueError("invalid statistic in metric report")
        exposure.validate_limbs(rank[..., quality.WIDTH + 3:])
        impressions = rank[..., quality.WIDTH:quality.WIDTH + 3]
        for counts in (rank[..., :len(quality.COUNTERS)], impressions):
            if np.any(counts != np.floor(counts)) or np.any(counts > 1 << 40):
                raise ValueError("metric counts must be bounded integers")
    for index in np.ndindex(packed.shape):
        partial = values[(slice(None), *index)]
        if index[-1] == quality.WIDTH + 2:
            total[index] = max(partial)
        else:
            total[index] = math.fsum(partial)
    exposure.summarize(total[..., quality.WIDTH:])
    return total[..., :quality.WIDTH + exposure.SUMMARY]


def _exposure(values, items, queries, returned):
    positions, unique, peak = map(int, values[:3])
    squared, log_sum = map(float, values[3:])
    if positions != returned:
        raise ValueError("owner exposure total differs from source ranking total")
    if (unique > min(items, positions) or peak > min(queries, positions)
            or unique * peak < positions or peak + max(0, unique - 1) > positions):
        raise ValueError("invalid catalog coverage or peak")
    if not positions:
        if squared or log_sum:
            raise ValueError("unexpected exposure on an empty ranking")
    else:
        # One item reaches peak and the remaining unique items each
        # receive at least one position. Convexity gives lower bounds
        # by spreading the rest uniformly over those remaining items.
        tail = positions - peak
        mean = tail / (unique - 1) if unique > 1 else 1.0
        least_squared = peak * peak + mean * tail
        if not least_squared * (1 - 1e-8) <= squared <= positions * peak * (1 + 1e-8):
            raise ValueError("inconsistent squared exposure")
        minimum = peak * math.log(peak) + tail * math.log(mean)
        maximum = positions * math.log(peak)
        if not minimum * (1 - 1e-12) <= log_sum <= maximum * (1 + 1e-12):
            raise ValueError("inconsistent entropy sum")
    return CatalogStats(items, positions, unique, peak, squared, log_sum)


def _summarize(policy, name, matrix, items):
    head = matrix[0]
    queries, empty, zero_weight, used, positives, dropped = map(int, head[:6])
    weight = float(head[len(quality.COUNTERS)])
    if max(empty, zero_weight) > queries or used > queries - zero_weight:
        raise ValueError("inconsistent metric query counts")
    if policy.empty == "error" and empty:
        raise ValueError("unexpected query without a positive label")
    if policy.empty == "skip":
        if not queries - empty - zero_weight <= used <= queries - empty:
            raise ValueError("invalid number of skipped queries")
    elif used != queries - zero_weight:
        raise ValueError("invalid number of zero-weight queries")
    if bool(used) != bool(weight) or weight > used * 1e12 * (1 + 1e-12):
        raise ValueError("invalid contributing weight")
    if positives > used * items or (policy.filtered != "drop" and dropped):
        raise ValueError("invalid accounting of judged rows")
    results = []
    for k, row in zip(policy.cutoffs, matrix):
        if np.any(row[:6] != head[:6]) or row[len(quality.COUNTERS)] != weight:
            raise ValueError("inconsistent query totals between cutoffs")
        returned, hits, slots = map(int, row[6:9])
        if hits > min(slots, positives) or slots > min(returned, used * k):
            raise ValueError("invalid hit or slot count")
        if returned > queries * min(k, items):
            raise ValueError("ranking exceeds available catalog slots")
        scores = []
        for value in row[len(quality.COUNTERS) + 1:quality.WIDTH]:
            if value > weight * (1 + 1e-9):
                raise ValueError("metric exceeds total query weight")
            scores.append(min(1.0, float(value) / weight) if weight else 0.0)
        catalog = _exposure(row[quality.WIDTH:], items, queries, returned)
        if results:
            previous = results[-1]
            if (previous.hits > hits or previous.slots > slots
                    or previous.catalog.positions > returned
                    or previous.catalog.unique > catalog.unique
                    or previous.catalog.maximum > catalog.maximum):
                raise ValueError("a rank prefix lost positions at a deeper cutoff")
        results.append(At(k, hits, slots, positives, *scores, catalog))
    return GroupReport(name, queries, used, empty, zero_weight, weight, positives, dropped,
                       tuple(results))


def gather(tx, policy, index, schedule, local, catalog, reserved):
    """Combine rank-local query totals and owner-local histogram statistics."""
    matrix = _reduce(tx, policy, local, catalog, reserved)
    if policy.cohorts:
        # Each query belongs to exactly one cohort. Per-row unique
        # counts, maxima, and nonlinear moments cannot be added here.
        expected = matrix[1:, :, :len(quality.COUNTERS)].sum(axis=0)
        if not np.array_equal(expected, matrix[0, :, :len(quality.COUNTERS)]):
            raise ValueError("cohort totals do not partition all ranked queries")
    items = index.table.rows - int(index.padding is not None)
    groups = tuple(_summarize(policy, name, totals, items)
                   for name, totals in zip(policy.labels, matrix))
    if groups[0].queries != schedule.total:
        raise ValueError("evaluated query count differs from the agreed schedule")
    return Report(policy, index.metric, items, groups)
