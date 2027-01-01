# SPDX-License-Identifier: Apache-2.0

from dataclasses import replace
import os

import numpy as np

from aigpu_ccl import owner, retrieval as r
from retrieval_case import Retrieval, filters


LIBRARY = os.environ["AIGPU_OWNER_LIBRARY"]


def same(case, first, second):
    for key in ("counts", "ids", "scores"):
        a = getattr(first, key)
        b = getattr(second, key)
        case.assertEqual(a.shape, b.shape)
        case.assertEqual(a.dtype, b.dtype)
        case.assertEqual(a.tobytes(), b.tobytes())
        case.assertFalse(a.flags.writeable)


class Scores(Retrieval):
    def setup(self, **kwargs):
        self.begin(**kwargs)
        self.engines = [self.own(owner.Engine.host(LIBRARY)) for _ in self.groups]

    def plan(self, rank, *, fit=False, verify=True, **opts):
        selection = r.Scorer(self.engines[rank], fit=fit, verify=verify)
        return replace(self.index, scorer=selection, **opts)

    def run_queries(self, queries, blocked=None, *, metric="dot", verify=True):
        def request(i, index):
            deny = filters(blocked[i]) if blocked is not None else None
            return index.search(self.groups[i], self.shards[i], queries[i], exclude=deny,
                                versions=self.shards[i].versions(), context=b"checked")

        baseline = self.run_ranks(lambda i: request(i, replace(self.index, metric=metric)))
        plans = [self.plan(i, verify=verify, metric=metric, block_rows=1+i) for i in range(self.size)]
        actual = self.run_ranks(lambda i: request(i, plans[i]))
        counts = tuple(map(len, queries))
        if blocked is None:
            denied = (0,) * self.size
        else:
            denied = tuple(sum(len(set(row) - {self.index.padding}) for row in group)
                           for group in blocked)
        active = 0
        totals = r.Counters()
        for i, item in enumerate(actual):
            self.receipt(item.receipt, i, 0)
            self.assertEqual(item.context, b"checked")
            same(self, item.matches, baseline[i].matches)
            self.assertIsNone(baseline[i].work.execution)
            work = item.work
            execution = work.execution
            local = execution.local
            totals += local.counters
            active += local.active
            self.assertEqual(execution.forecast, plans[i].forecast(i, counts, exclusions=denied))
            self.assertEqual(execution.forecast.work, replace(work, execution=None))
            self.assertEqual(local.counters.pushes, work.blocks)
            self.assertEqual(local.counters.launches, 0)
            self.assertEqual(local.counters.considered + local.counters.filtered,
                             work.total_queries * work.rows)
            self.assertEqual(local.counters.selected + local.counters.sentinels, work.candidates_sent)
            self.assertEqual(execution.group, actual[0].work.execution.group)
            self.assertEqual(sum(stage.kind == "owner_scans" for stage in item.receipt.stages), 1)
            self.boards[i].audit()
        profile = r.Profile.summarize(item.work for item in actual)
        self.assertEqual(profile, actual[0].work.execution.group)
        self.assertEqual(profile.active, active)
        self.assertEqual(profile.counters, totals)
        self.assertEqual(profile.counters.considered, sum(counts) *
                         (self.table.rows - int(self.index.padding is not None)) - sum(denied))
        self.assertEqual(profile.counters.products, profile.counters.considered * self.table.width)
        self.assertEqual(profile.compared, sum(item.work.candidates_sent for item in actual) if verify else 0)
        return actual


def queries():
    return [np.array([[1, 0, 2], [0, 0, 0]], "f4"), np.array([[0, -1, 1]], "f4"),
            np.empty((0, 3), dtype="f4")]
