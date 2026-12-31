# SPDX-License-Identifier: Apache-2.0
"""Owner permutations, tie handling, bounded blocks and independent scoring."""

import numpy as np

import aigpu_ccl.retrieval as r
from retrieval_case import Retrieval


def rows():
    return [np.array([[1, 0, 2], [0, 0, 0]], "f4"),
            np.array([[0, -1, 1]], "f4"), np.empty((0, 3), "f4")]


class Search(Retrieval):
    def test_metrics(self):
        self.begin()
        for metric in ("dot", "cosine", "l2"):
            for block in (1, 2, 10):
                index = r.Index(self.table, 4, metric, padding=0, block_rows=block)
                output = self.execute(rows(), index=index)
                self.assertEqual(output[0].work.blocks, (4 + block - 1) // block)
                self.assertEqual(output[1].work.blocks, 0)

    def test_exclusions(self):
        self.begin()
        skip = [[[1, 0, 2, 2, 1], [3, 0, 5, 2, 4]], [[0, 1, 2, 3, 4, 5]], []]
        output = self.execute(rows(), blocked=skip)
        self.assertEqual(output[0].work.exclusions, 11)
        np.testing.assert_array_equal(output[1].matches.counts, 0)
        self.assertFalse(output[1].matches.ids.flags.writeable)

    def test_no_queries(self):
        self.begin()
        output = self.execute([np.empty((0, 3), "f4")] * 3)
        self.assertFalse(any(x.work.blocks for x in output))

    def test_only_padding(self):
        self.begin(data=np.ones((1, 3), "f4"), lengths=(0, 1, 0), k=1)
        output = self.execute(rows())
        self.assertFalse(any(x.work.candidates_sent for x in output))
        self.assertFalse(any(x.work.blocks for x in output))

    def test_random_fp16(self):
        rng = np.random.default_rng(499)
        self.begin(data=rng.normal(size=(37, 7)).astype("f2"), lengths=(1, 22, 14), padding=29)
        queries = [rng.normal(size=(i + 4, 7)).astype("f4") for i in range(self.size)]
        blocked = [[rng.integers(0, 37, size=7) for _ in batch] for batch in queries]
        for mode in ("dot", "l2", "cosine"):
            index = r.Index(self.table, 11, mode, padding=29, block_rows=6)
            self.execute(queries, index=index, blocked=blocked)

    def test_precise_dot(self):
        self.begin(data=np.asarray([[2**90, 1, -2**90], [0, 0, 0]], "f4"),
                   lengths=(1, 1), k=2, padding=None)
        x = np.ones((1, 3), dtype="f4")
        actual = self.run_ranks(lambda i: self.index.search(self.groups[i], self.shards[i], x))
        for item in actual:
            np.testing.assert_array_equal(item.matches.scores, [[1, 0]])

    def test_frozen(self):
        self.begin()
        expected = self.execute(rows())
        self.shards = [self.own(shard.freeze()) for shard in self.shards]
        actual = self.execute(rows())
        for a, b in zip(actual, expected):
            np.testing.assert_array_equal(a.matches.scores, b.matches.scores)
