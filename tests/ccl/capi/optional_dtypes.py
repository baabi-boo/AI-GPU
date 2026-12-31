# SPDX-License-Identifier: Apache-2.0
"""Optional finite-format numerical comparison against ml_dtypes."""

import unittest

import ml_dtypes as ml
import numpy as np

import aigpu_ccl as ccl


class FormatTests(unittest.TestCase):
    def test_finite(self):
        rng = np.random.default_rng(42)
        data = rng.uniform(-120, 120, size=(7, 3, 9)).astype(np.float32)
        for dtype in (ml.bfloat16, ml.float8_e4m3fn, ml.float8_e5m2):
            with self.subTest(dtype=dtype):
                packed = ccl.encode(data, dtype)
                expected = data.astype(dtype)
                np.testing.assert_array_equal(packed, expected)
                np.testing.assert_array_equal(ccl.decode(packed), expected.astype(np.float32))
                results = ccl.all_reduce(packed, "mean")
                truth = np.mean(expected.astype(np.float64), axis=0).astype(dtype)
                for result in results:
                    self.assertEqual(result.dtype, dtype)
                    np.testing.assert_array_equal(result, truth)
                joined = ccl.all_gather(packed, axis=1)
                np.testing.assert_array_equal(joined[1], np.concatenate(expected, axis=1))

    def test_reject_unsupported(self):
        with self.assertRaises(TypeError):
            ccl.encode(np.ones(2, dtype=np.float32), ml.float8_e4m3fnuz)


if __name__ == "__main__":
    unittest.main()
