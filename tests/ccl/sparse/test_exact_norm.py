# SPDX-License-Identifier: Apache-2.0
"""Owner placement and packet size invariance of global sparse clipping."""

from fractions import Fraction
import math
import unittest

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import embedding as emb, sparse as sp
from aigpu_ccl.embedding import norm
from sparse_case import Sparse


# Three exactly representable FP32 values whose first two squares, when
# rounded as a subtotal, can move the final norm by one binary64 ulp.
VALUES = np.array([-0.08384213596582413, -0.036329034715890884, -0.7464088201522827],
                  dtype="f4")


def reference(values):
    return sum(Fraction(float(x)) ** 2 for x in values)


class Exact(unittest.TestCase):
    def test_small(self):
        exact = float(reference(VALUES))
        self.assertEqual(norm.finish(norm.squares(VALUES)), math.sqrt(exact))
        table = emb.Table.balanced(3, 1, 1)
        row = emb.RowGradient(table, 0, np.arange(3), VALUES[:, None], np.ones(3, dtype="i4"))
        self.assertEqual(row.norm(), math.sqrt(exact))

    def test_representable_range(self):
        generator = np.random.default_rng(419)
        words = generator.integers(0, 1 << 32, size=2407, dtype="u4")
        finite = words[((words >> 23) & 255) != 255]
        extremes = np.array([0, 1, 0x80000000, 0x80000001, 0x7fffff, 0x800000, 0xff7fffff], "u4")
        vector = np.concatenate((finite, extremes)).view("f4")
        units = norm.squares(vector)
        self.assertEqual(Fraction(units, 1 << 298), reference(vector))
        for parts in (1, 4, 17, 24, 128):
            self.assertEqual(units, sum(norm.squares(piece) for piece in np.array_split(vector, parts)))
        self.assertEqual(norm.squares(extremes[:2].view("f4")), 1)
        self.assertEqual(norm.squares(np.empty((0, 8), "f4")), 0)

    def test_full_tile(self):
        vector = np.full(2 * (1 << 15) + 7, -np.finfo("f4").max, "f4")
        expected = len(vector) * Fraction(float(vector[0])) ** 2
        units = norm.squares(vector)
        self.assertEqual(Fraction(units, 1 << 298), expected)
        self.assertEqual(norm.finish(units), math.sqrt(expected))
        self.assertEqual(units, len(vector) * norm.MAX_SQUARE)

    def test_invalid(self):
        with self.assertRaises(TypeError):
            norm.squares(VALUES[::2])
        with self.assertRaises(TypeError):
            norm.squares(VALUES.astype("f8"))
        for value in (np.nan, np.inf, -np.inf):
            for size in (1, 300):
                with self.assertRaises(ValueError):
                    norm.squares(np.full(size, value, "f4"))


class Clipping(Sparse):
    def compare(self, lengths, frames):
        table = emb.Table.split(lengths, 1)
        initial = self.begin(sp.SGD(), rate=1, table=table, clip=.25, padding=None)
        forward = self.lookup(initial, [[2], [0, 1], []])
        output = self.step(initial, forward, [VALUES[2:, None], VALUES[:2, None],
                                              np.empty((0, 1), "f4")])
        expected = math.sqrt(reference(VALUES))
        for result in output:
            self.assertEqual(result.observation.norm, expected)
            self.assertEqual(result.observation.factor, .25 / expected)
            self.assertEqual(sum(stage.kind == "norm" for stage in result.receipt.stages), frames)
        wanted = self.data.astype("f8") - VALUES[:, None].astype("f8") * (.25 / expected)
        np.testing.assert_array_equal(self.model(output), wanted.astype("f4"))

    def test_together(self):
        self.compare((3, 0, 0), 1)

    def test_split(self):
        self.compare((1, 1, 1), 1)


class Framed(Clipping):
    def start(self, size):
        super().start(size, limits=c.Limits(metadata_bytes=31))

    def test_together(self):
        self.compare((0, 3, 0), 3)

    def test_split(self):
        self.compare((1, 0, 2), 3)
