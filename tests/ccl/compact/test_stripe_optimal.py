# SPDX-License-Identifier: Apache-2.0
"""Compare exact admission against all contiguous partitions of small striped schedules."""

from functools import lru_cache
import random

import numpy as np

from aigpu_ccl import retrieval as r
from compact_case import Typed


def order(sources):
    return [(rank, values[i]) for i in range(max(map(len, sources)))
            for rank, values in enumerate(sources) if i < len(values)]


def baseline(records, rank, limit, start, end):
    # Three source fixture. The owners can emit 3, 0, 1 candidates
    # respectively. Their row counts include the single padding row.
    n = end - start
    entries = records[start:end]
    local = sum(owner == rank for owner, _ in entries)
    denied = sum(length for _, length in entries)
    scanned = (4, 0, 2)[rank]
    emit = (3, 0, 1)[rank] * n
    return (n <= limit.queries and denied <= limit.exclusions
            and n * scanned * 3 <= limit.products
            and n * 6 + 8 * denied <= limit.links.gather
            and 16 * emit <= limit.links.send
            and 16 * 4 * local <= limit.links.receive)


def partitions(records, limits):
    """Count all admitted paths and collect the minimum number of complete scans."""
    @lru_cache(maxsize=None)
    def best(start):
        if start == len(records):
            return 1, 0
        paths = 0
        minimum = len(records) + 1
        for stop in range(start + 1, len(records) + 1):
            if all(baseline(records, rank, limit, start, stop)
                   for rank, limit in enumerate(limits)):
                count, cost = best(stop)
                paths += count
                minimum = min(minimum, 1 + cost)
        return paths, minimum
    return best(0)


def resources(rng, largest):
    # Every individual query fits, even in the presence of the
    # longest list. Peer lengths and transfer constraints vary.
    links = r.Links(gather=rng.randint(6 + largest * 8, 180),
                    send=48 * rng.randint(1, 7), receive=64 * rng.randint(1, 5))
    return r.Limits(queries=rng.randint(1, 12), exclusions=rng.randint(max(largest, 1), 20),
                    products=12 * rng.randint(1, 12), links=links)


class Oracle(Typed):
    def test_minimum_scans(self):
        rng = random.Random(1751)
        solvers = [r.Packing(r.Batches(self.index_at(rank))) for rank in range(3)]
        explored = 0
        intervals = 0
        for case in range(160):
            sources = [[rng.randint(0, 5) for _ in range(rng.randrange(6))] for _ in solvers]
            if not any(sources):
                sources[case % 3].append(0)
            counts = tuple(map(len, sources))
            lengths = np.array(sum(sources, []), "u4")
            limits = [resources(rng, int(lengths.max())) for _ in solvers]
            striped = order(sources)
            paths, optimum = partitions(striped, limits)
            explored += paths
            first = 0
            rounds = 0
            while first < len(striped):
                accepted = []
                for rank, program in enumerate(solvers):
                    offer = program.propose(rank, counts, lengths=lengths, position=first,
                                            limits=limits[rank])
                    valid = [end for end in range(first + 1, len(striped) + 1)
                             if baseline(striped, rank, limits[rank], first, end)]
                    self.assertEqual(offer.end, max(valid))
                    source = [v for i, v in striped[first:offer.end] if i == rank]
                    self.assertEqual(offer.stop - offer.start, len(source))
                    self.assertEqual(offer.exclusions[rank], sum(source))
                    accepted.append(offer.end)
                    intervals += 1
                rounds += 1
                first = min(accepted)
            self.assertEqual(rounds, optimum)
        self.assertGreater(explored, 1000)
        print("160 schedules", intervals, "local windows,", explored, "feasible partitions")
