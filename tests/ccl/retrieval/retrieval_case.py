# SPDX-License-Identifier: Apache-2.0
"""Ragged distributed search compared to complete host-side score arrays."""

import numpy as np

import aigpu_ccl as c
import aigpu_ccl.embedding as e
import aigpu_ccl.retrieval as r
import aigpu_ccl.sparse as s
from managed_case import Case


def filters(rows):
    offsets = np.cumsum([0, *map(len, rows)], dtype="u8")
    ids = np.asarray([row for part in rows for row in part], dtype="i4")
    return offsets, ids


def reference(values, vector, index, denied):
    q = vector.astype("f8")
    matrix = values.astype("f8")
    if index.metric == "l2":
        scores = -np.sum((matrix - q)**2, axis=1)
    else:
        scores = matrix @ q
        if index.metric == "cosine":
            norm = np.linalg.norm(q) * np.linalg.norm(matrix, axis=1)
            scores = np.divide(scores, norm, out=np.zeros_like(scores), where=norm != 0)
    permitted = [i for i in range(len(matrix)) if i not in denied and i != index.padding]
    selected = sorted(permitted, key=lambda i: (-scores[i], i))[:index.k]
    return selected, scores[selected]


class Retrieval(Case):
    def begin(self, *, data=None, lengths=(2, 0, 4), padding=0, k=3):
        if data is None:
            data = np.array([[100, 1, -1], [1, 1, 2], [0, -2, 1],
                             [0, 0, 0], [1, 1, 2], [1, 0, -2]], "f4")
        self.data = data
        table = e.Table.split(lengths, data.shape[1], dtype=data.dtype)
        self.table = table.permute(tuple(reversed(range(table.size))))
        self.start(table.size)
        self.shards = self.distribute(self.table.placement, {self.table.name: data})
        self.index = r.Index(self.table, k, padding=padding, block_rows=2)
        self.optimizer = s.Optimizer(self.table, s.Policy(s.SGD(), rate=.125), padding=padding)

    def state(self):
        return self.run_ranks(lambda i: self.optimizer.initialize(self.groups[i], self.shards[i],
                                                                   self.leases[i]))

    def execute(self, queries, *, index=None, blocked=None):
        plan = index or self.index
        def search(i):
            denied = filters(blocked[i]) if blocked is not None else None
            return plan.search(self.groups[i], self.shards[i], queries[i], exclude=denied,
                               versions=self.shards[i].versions(), context=b"v0", call=c.Call(25))
        results = self.run_ranks(search)
        self.assertEqual(sum(x.work.candidates_sent for x in results),
                         sum(x.work.candidates_received for x in results))
        for i, item in enumerate(results):
            self.receipt(item.receipt, i, 25)
            self.boards[i].audit()
            self.assertEqual(item.context, b"v0")
            count = sum(map(len, queries))
            self.assertEqual(item.work.total_queries, count)
            self.assertEqual(item.work.local_queries, len(queries[i]))
            self.assertEqual(item.work.products, item.work.rows * plan.table.width * count)
            self.assertEqual(item.work.reply_bytes, 16 * item.work.candidates_sent)
            self.assertEqual(item.work.query_bytes,
                             count * 4 * plan.table.width + item.work.exclusions * 8)
            actual = item.matches
            self.assertEqual(actual.ids.shape, (len(queries[i]), plan.k))
            targets = np.full(len(queries[i]), 1 if plan.table.rows > 1 else 0, dtype="u8")
            ranks = actual.ranks(targets)
            packed = []
            for j, query in enumerate(queries[i]):
                skip = [] if blocked is None else blocked[i][j]
                rows, scores = reference(self.data, query, plan, skip)
                n = len(rows)
                packed.append(rows)
                self.assertEqual(actual.counts[j], n)
                np.testing.assert_array_equal(actual.ids[j, :n], rows)
                np.testing.assert_allclose(actual.scores[j, :n], scores, rtol=1e-12, atol=1e-14)
                np.testing.assert_array_equal(actual.ids[j, n:], -1)
                np.testing.assert_array_equal(actual.scores[j, n:], -np.inf)
                self.assertEqual(ranks[j], rows.index(targets[j]) + 1 if targets[j] in rows else 0)
            offsets, ids = actual.packed()
            expected, ordered = filters(packed)
            np.testing.assert_array_equal(offsets, expected)
            np.testing.assert_array_equal(ids, ordered)
        return results
