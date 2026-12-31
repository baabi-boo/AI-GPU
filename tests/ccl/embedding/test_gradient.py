# SPDX-License-Identifier: Apache-2.0
"""Owner-local sparse gradient contracts, accumulation and capacity guards."""

import unittest

import numpy as np

import aigpu_ccl.embedding as emb
import aigpu_ccl.managed as m


class Rows(unittest.TestCase):
    def test_ownership(self):
        table = emb.Table.split([0, 5, 2], 3).permute([2, 0, 1])
        self.assertEqual(table.rows, 7)
        self.assertEqual([table.owner(i) for i in range(7)], [2]*5+[0]*2)
        self.assertEqual(table.interval(0), (5, 7))
        self.assertEqual(table.interval(1), (0, 0))
        self.assertEqual(table.local(1).names, ())
        with self.assertRaises(ValueError):
            table.owner(7)
        with self.assertRaises(TypeError):
            table.owner(True)
        for field in (m.Field.owner((), "f4", 2), m.Field.balanced((2, 2), "f4", 2, axis=1),
                      m.Field.balanced((5,), "f4", 3)):
            with self.assertRaises(ValueError):
                emb.Table(field)
        with self.assertRaises(TypeError):
            emb.Table.balanced(8, 3, 2, dtype="i4")

    def test_options(self):
        table = emb.Table.balanced(4, 3, 2)
        for args in (dict(pool="median"), dict(pool="mean", weighted=True),
                     dict(pool="max", weighted=True), dict(padding=-1), dict(padding=4),
                     dict(pool=True), dict(frequency=0), dict(average="mean")):
            with self.subTest(args=args), self.assertRaises((TypeError, ValueError)):
                emb.Embedding(table, **args)
        with self.assertRaises(ValueError):
            emb.Limits(tokens=0)

    def test_mutability(self):
        table = emb.Table.balanced(8, 3, 2)
        ids = np.array([4, 7], dtype="i8")
        data = np.arange(6, dtype="f4").reshape(2, 3)
        counts = np.array([8, 2], dtype="i8")
        row = emb.RowGradient(table, 1, ids, data, counts)
        self.assertEqual(row.nbytes, 48)
        ids.fill(5)
        data.fill(10)
        counts.fill(1)
        np.testing.assert_array_equal(row.ids, [4, 7])
        np.testing.assert_array_equal(row.counts, [8, 2])
        np.testing.assert_array_equal(row.values, [[0, 1, 2], [3, 4, 5]])
        for a in (row.ids, row.counts, row.values):
            with self.assertRaises(ValueError):
                a.flags.writeable = True
        row.values.shape = (6,)
        self.assertEqual(row.values.shape, (2, 3))
        local = np.zeros((4, 3), dtype="f4")
        local[0], local[3] = [0, 1, 2], [3, 4, 5]
        np.testing.assert_array_equal(row.dense(), local)
        np.testing.assert_array_equal(row.scaled(-2).dense(), -2*local)
        with self.assertRaises(ValueError):
            row.dense(max_bytes=47)
        with self.assertRaises(ValueError):
            row.scaled(np.inf)
        with self.assertRaises(TypeError):
            row.scaled(False)
        with self.assertRaises(OverflowError):
            row.scaled(1e40)

    def test_coalescing(self):
        table = emb.Table.balanced(8, 2, 2)
        def rows(ids, values):
            return emb.RowGradient(table, 0, np.array(ids, dtype="i4"), np.array(values, dtype="f4"),
                                   np.full(len(ids), 4, "i8"))
        left = rows([0, 1, 3], [[2, 1], [2**80, -3], [1, 5]])
        middle = rows([1], [[3, 2]])
        right = rows([1, 2, 3], [[-2**80, -4], [2, .5], [1, 3]])
        parts = [left, middle, right]
        result = emb.RowGradient.combine(parts)
        np.testing.assert_array_equal(result.counts, [4, 12, 4, 8])
        np.testing.assert_array_equal(result.ids, [0, 1, 2, 3])
        np.testing.assert_array_equal(result.values, [[2, 1], [3, -5], [2, .5], [2, 8]])
        mean = emb.RowGradient.combine(parts, average=True)
        np.testing.assert_array_equal(mean.values, result.values / 3)
        with self.assertRaises(ValueError):
            emb.RowGradient.combine(parts, max_bytes=8)
        with self.assertRaises(ValueError):
            emb.RowGradient.combine([])
        foreign = emb.RowGradient(table, 1, np.array([4]), np.ones((1, 2), "f4"), np.array([1]))
        with self.assertRaises(ValueError):
            emb.RowGradient.combine([left, foreign])

    def test_counts_overflow(self):
        table = emb.Table.balanced(1, 1, 1)
        row = emb.RowGradient(table, 0, np.array([0]), np.ones((1, 1), "f4"),
                              np.array([(1 << 64) - 1], dtype="u8"))
        with self.assertRaises(OverflowError):
            emb.RowGradient.combine([row, row])

    def test_bad_inputs(self):
        table = emb.Table.balanced(4, 3, 2)
        data = np.ones((2, 3), "f4")
        counts = np.array([1, 2])
        for ids in ([0, 0], [-1, 0], [1, 0], [1, 2], [0, 4], [0, 2**63]):
            with self.assertRaises((TypeError, ValueError)):
                emb.RowGradient(table, 0, np.array(ids), data, counts)
        for value in (data.T, data.astype("f8"), data * np.inf):
            with self.assertRaises((TypeError, ValueError)):
                emb.RowGradient(table, 0, np.array([0, 1]), value, counts)
        with self.assertRaises(ValueError):
            emb.RowGradient(table, 0, np.array([0, 1]), data, np.array([0, 1]))
        with self.assertRaises(ValueError):
            emb.RowGradient(table, 0, np.array([0, 1]), data, counts, max_bytes=1)
