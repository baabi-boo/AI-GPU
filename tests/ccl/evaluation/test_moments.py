# SPDX-License-Identifier: Apache-2.0
"""Histogram moments across ownership boundaries and extreme exposure counts."""

import math
import unittest

import numpy as np

from aigpu_ccl import embedding as emb, evaluation as ev, retrieval as rt
from aigpu_ccl.evaluation import exposure
from evaluation_case import Evaluation, Query


class Catalog(Evaluation):
    def moments(self, lengths):
        data = np.eye(3, dtype="f4")
        self.begin(data=data, lengths=lengths, k=1, padding=None)
        counts = (2, 5, 10)
        items = [Query(data[row], {row: 1}) for row, count in enumerate(counts)
                 for _ in range(count)]
        outputs = self.run_model([items[::2], items[1::2]], ev.Policy((1,)), capacity=4)
        expected = math.fsum(x * math.log(x) for x in counts)
        for result in outputs:
            catalog = result.report[1].catalog
            self.assertEqual(catalog.squared, sum(x * x for x in counts))
            self.assertEqual(catalog.log_sum, expected)
            self.assertEqual(catalog.entropy, math.log(sum(counts)) - expected / sum(counts))

    def test_split_after_first(self):
        self.moments((1, 2))

    def test_split_after_second(self):
        self.moments((2, 1))


class Wire(unittest.TestCase):
    def test_many_owners(self):
        size = 128
        rows = 4096
        table = emb.Table.balanced(rows, 1, size)
        index = rt.Index(table, rows)
        policy = ev.Policy((1, rows))
        totals = []
        hits = []
        for owner in range(size):
            part = exposure.Catalog(index, policy, owner, ev.Resources())
            for row in range(*table.interval(owner)):
                count = (1 << 22) - row
                hits.append(count)
                part.entries[0, row] = [0, count]
            values = part.result()
            exposure.validate_limbs(values[..., 3:])
            totals.append(values)
        combined = np.sum(totals, axis=0)
        exposure.summarize(combined)
        self.assertFalse(combined[0, 0].any())
        self.assertEqual(combined[0, 1, 3], float(sum(n ** 2 for n in hits)))
        self.assertEqual(combined[0, 1, 4], math.fsum(n * math.log(n) for n in hits))

    def test_wire_bounds(self):
        for value in (.25, 1 << 46):
            with self.assertRaises(ValueError):
                exposure.validate_limbs(np.array([value], "f8"))
