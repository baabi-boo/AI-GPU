# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
from unittest.mock import patch

import numpy as np

from aigpu_ccl import managed, owner, retrieval as r
from aigpu_ccl.retrieval import packing
from compact_case import Typed
from retrieval_case import filters
from scoring_case import same


def blocked():
    return [[[0, 1, 1, 2, 3, 4], []], [[], [5], [], []], []]


def constraints():
    # Each global round can move one four-filter request on its
    # own, or several mostly empty exclusion lists.
    return r.Limits(links=r.Links(gather=38, upload=0, download=0))


class Packing(Typed):
    def run_batch(self, limits=constraints(), *, detailed=True, extras=None):
        inputs = self.split()
        denied = blocked()
        def ask(rank):
            program = r.Batches(self.index_at(rank))
            if detailed:
                program = r.Packing(program, **(extras or {}))
            cap = limits(rank) if callable(limits) else limits
            return program.search(self.groups[rank], self.shards[rank], inputs[rank],
                                  exclude=filters(denied[rank]), context=b"s1", limits=cap,
                                  versions=self.shards[rank].versions())
        return self.run_ranks(ask)

    def test_exact_lengths_reduce_passes(self):
        baseline = self.run_batch(detailed=False)
        packed = self.run_batch()
        raw_counts = np.array([4, 0, 0, 1, 0, 0], dtype="u4")
        for rank, (original, exact) in enumerate(zip(baseline, packed)):
            self.receipt(exact.receipt, rank, 0)
            self.assertEqual(exact.counts, (2, 4, 0))
            self.assertEqual(exact.exclusions, (4, 1, 0))
            self.assertEqual(exact.context, b"s1")
            self.assertEqual(original.capacity, 1)
            self.assertEqual(len(original.rounds), 6)
            self.assertEqual(exact.passes, 2)
            self.assertEqual(exact.volume.gather, 6 * 6 + 5 * 8)
            self.assertEqual(exact.volume, r.Volume.summarize(original.rounds))
            self.assertEqual(exact.volume.saved_gather, 36)
            self.assertEqual(exact.profile().samples, 2)
            self.assertEqual(exact.profile(group=True).samples, 6)
            self.assertEqual(exact.planning_bytes, self.size * 16 * 3 + 6 * 4)
            self.assertGreaterEqual(exact.probes, 2)
            self.assertGreater(exact.retained, original.proposal.retained)
            same(self, exact.matches, original.matches)
            proposal = r.Packing(r.Batches(self.index_at(rank)))
            for picked, work, position in zip(exact.choices, exact.rounds, (0, 1), strict=True):
                offered = proposal.propose(rank, exact.counts, lengths=raw_counts,
                                           position=position, limits=constraints())
                self.assertEqual(picked.requested, offered)
                self.assertEqual(picked.accepted.forecast, work.execution.forecast)
                self.assertEqual(picked.capacities, (offered.size,) * self.size)
                self.assertEqual(picked.bottlenecks, (0, 1, 2))
                self.assertEqual(picked.accepted.position, position)
                self.assertEqual(picked.accepted.end, 1 if not position else 6)

    def test_one_digest_per_source(self):
        def ask(i):
            selected = self.index_at(i)
            return r.Packing(r.Batches(selected)).search(
                self.groups[i], self.shards[i], self.split()[i])
        packed = self.run_ranks(ask)
        for item in packed:
            self.assertEqual(item.planning_bytes, self.size * 32)
            self.assertEqual(item.passes, 1)
            self.assertEqual(item.probes, 1)
            self.assertEqual(item.exclusions, (0, 0, 0))

    def test_rank_specific_bottleneck(self):
        def ceilings(i):
            # Owner 1 has no rows but receives as many as four local
            # query answers. Each has min(k,4)+min(k,1) = 4 records.
            return r.Limits(links=r.Links(receive=64 if i == 1 else 4096))
        exact = self.run_batch(ceilings)
        self.assertEqual(exact[0].passes, 4)
        for result in exact:
            self.assertEqual(tuple(x.accepted.size for x in result.choices), (3, 1, 1, 1))
            self.assertEqual(result.choices[0].capacities, (6, 3, 6))
            self.assertEqual(result.choices[0].bottlenecks, (1,))
            self.assertEqual(result.choices[-1].bottlenecks, (0, 1, 2))
        self.assertEqual(exact[1].volume.receive, 256)
        self.assertEqual(exact[1].profile().active, 0)
        self.assertEqual(exact[1].volume.send, 0)
        self.assertEqual(exact[2].volume.receive, 0)
        self.assertGreater(exact[2].volume.send, 0)

    def test_empty(self):
        states = [item.state for item in self.state()]
        empty = np.empty((0, 3), "f2")
        def ask(i):
            program = r.Packing(r.Batches(self.index_at(i)))
            return program.search(self.groups[i], states[i], empty)
        answers = self.run_ranks(ask)
        for i, item in enumerate(answers):
            self.assertEqual(item.context, states[i].identity)
            self.assertEqual(item.choices, ())
            self.assertEqual(item.planning_bytes, 16 * self.size)
            self.assertEqual(item.volume, r.Volume())
            self.assertEqual(item.probes, 0)
            self.assertIsNone(item.profile())
            self.assertEqual(item.matches.ids.shape, (0, self.index.k))

    def test_exclusion_cap(self):
        actual = self.run_batch(limits=r.Limits(exclusions=4))
        sizes = tuple(x.accepted.size for x in actual[0].choices)
        self.assertEqual(sizes, (3, 3))
        self.assertEqual(actual[1].choices[0].accepted.counts, (2, 1, 0))
        self.assertEqual(actual[2].choices[1].accepted.exclusions, (0, 1, 0))

    def test_tight_array_budget(self):
        index = self.index_at(0, fit=False, verify=False)
        planner = r.Packing(r.Batches(index))
        original = planner.propose(0, (2, 0, 0))
        # Two source queries, no metadata vector and one retained
        # answer per source query, as in Batches.estimate.
        held = planner.batches.estimate(0, (2, 0, 0)).retained
        cap = original.forecast.work.arrays + held
        exact = planner.propose(0, (2, 0, 0), budget=managed.Budget(arrays=cap))
        self.assertEqual(exact, original)
        less = planner.propose(0, (2, 0, 0), budget=managed.Budget(arrays=cap - 1))
        self.assertEqual(less.size, 1)

    def test_limit_errors(self):
        planner = r.Packing(r.Batches(self.index_at(1)))
        inputs = np.array([1, 0, 1], dtype=np.uint32)
        for bad in (inputs.astype("i4"), inputs[::-1], inputs[:, None], inputs[:2]):
            with self.assertRaises(TypeError):
                planner.propose(1, (1, 1, 1), lengths=bad)
        inputs[2] = self.table.rows
        with self.assertRaises(ValueError):
            planner.propose(1, (1, 1, 1), lengths=inputs)
        with self.assertRaises(ValueError):
            planner.propose(1, (1, 1, 1), position=3)
        with self.assertRaisesRegex(ValueError, "transfer"):
            planner.propose(1, (1, 1, 1), limits=r.Limits(links=r.Links(gather=5)))
        with self.assertRaises(ValueError):
            replace(planner, probes=0)

    def test_payload_counters_reconcile(self):
        work = self.run_batch()[0].rounds[0]
        bad = replace(work.execution.receipt, upload_bytes=4)
        with self.assertRaisesRegex(ValueError, "traffic"):
            _ = replace(work, execution=replace(work.execution, receipt=bad)).volume
        bad_plan = replace(work.execution.forecast.plan, download_bytes=16)
        with self.assertRaisesRegex(ValueError, "traffic"):
            _ = replace(work.execution.forecast, plan=bad_plan).volume
        with self.assertRaises(TypeError):
            r.Volume.summarize((work, 3))

    def test_no_commit_on_late_probe_failure(self):
        # The final query cannot fit. No earlier owner scan is allowed.
        inputs = self.split()
        denied = [[[], []], [[], [], [], [1, 2, 3, 4, 5]], []]
        def request(i):
            program = r.Packing(r.Batches(self.index_at(i)))
            return program.search(self.groups[i], self.shards[i], inputs[i],
                                  limits=constraints(), exclude=filters(denied[i]))
        with patch.object(owner.Engine, "begin", side_effect=AssertionError("early scan")):
            self.reject(request, (ValueError,))

    def test_no_commit_on_mismatched_offer(self):
        def ask(i):
            pack = r.Packing(r.Batches(self.index_at(i)))
            return pack.search(self.groups[i], self.shards[i], self.split()[i])
        original = packing._capacity
        def changed(tx, *args):
            values = list(original(tx, *args))
            values[tx.rank] = 1
            return values
        with patch.object(packing, "_capacity", changed):
            self.reject(ask, (ValueError,))

    def test_bounded_planning(self):
        with self.assertRaisesRegex(ValueError, "probes"):
            self.run_batch(extras={"probes": 1})

    def test_planning_bytes(self):
        with self.assertRaisesRegex(ValueError, "planning bytes"):
            self.run_batch(extras={"planning_bytes": 16 * 3 * 3 + 23})

    def test_heterogeneous_schedule_rejected(self):
        def request(i):
            plan = r.Batches(self.index_at(i))
            if i != 0:
                plan = r.Packing(plan)
            return plan.search(self.groups[i], self.shards[i], self.split()[i])
        self.reject(request, (ValueError,))


class Links(Typed):
    def test_intersection(self):
        from aigpu_ccl import evaluation, ranker
        from aigpu_ccl.ranker.trainer import _evaluation_limits
        one = r.Links(send=20, upload=10)
        two = r.Links(send=21, receive=5, upload=1)
        combined = r.Links(send=20, receive=5, upload=1)
        self.assertEqual(one.intersect(two), combined)
        options = ranker.Resources(search=r.Limits(links=one))
        evals = evaluation.Resources(batch=r.Limits(links=two))
        self.assertEqual(_evaluation_limits(evals, options).batch.links, combined)
        rejected = combined.exceeded(r.Volume(send=21, upload=15))
        self.assertEqual(rejected, (("send", 21, 20), ("upload", 15, 1)))
        with self.assertRaises(TypeError):
            r.Links(upload=True)
        with self.assertRaises(ValueError):
            r.Links(receive=-1)
        with self.assertRaises(TypeError):
            r.Limits(links=0)

    def test_without_engine(self):
        limits = r.Limits(links=r.Links(send=0))
        data = self.split(np.float32)
        self.reject(lambda i: self.index.search(self.groups[i], self.shards[i], data[i],
                                                limits=limits), (ValueError,))
