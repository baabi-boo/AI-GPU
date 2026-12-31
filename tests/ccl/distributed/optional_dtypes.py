# SPDX-License-Identifier: Apache-2.0
"""Exercise optional NumPy storage tags over sockets, including rejection of mixed BF16."""

import unittest

import ml_dtypes as ml
import numpy as np

import aigpu_ccl as ccl
from test_session import run_group


class Formats(unittest.TestCase):
    def test_optional(self):
        values = np.random.default_rng(992).uniform(-10, 10, size=(5, 3, 4))
        small = ccl.ShardMap.split(values.shape, 2, (0, 1, 3))
        wide = ccl.ShardMap.split((4, 5, 3), 1, (3, 1, 1))
        transpose = ccl.Redistribution(small, wide, (2, 0, 1))
        for dtype in (ml.bfloat16, ml.float8_e4m3fn, ml.float8_e5m2):
            full = values.astype(dtype)

            def member(session):
                with ccl.Group(session) as group:
                    rank = group.rank
                    mean = group.all_reduce(full[rank], "mean")
                    expected = np.mean(full[:3].astype("d"), axis=0).astype(dtype)
                    self.assertEqual(mean.output.dtype, dtype)
                    np.testing.assert_array_equal(mean.output, expected)
                    data = small.extract(full, rank)
                    moved = transpose.run(group, data)
                    self.assertEqual(moved.output.dtype, dtype)
                    joined = group.all_gather(moved.output, axis=1)
                    np.testing.assert_array_equal(joined.output, full.transpose(2, 0, 1))

            with self.subTest(dtype=dtype):
                run_group(3, member)

    def test_mixed_bfloat16(self):
        def member(session):
            values = np.zeros((1,), dtype=ml.bfloat16)
            with ccl.Group(session) as group:
                if session.rank == 1:
                    values = values.view(np.uint16)
                with self.assertRaises((ccl.CollectiveError, ValueError)):
                    group.all_gather(values)
                return session.progress.aborted

        self.assertTrue(all(run_group(2, member)))


if __name__ == "__main__":
    unittest.main()
