# SPDX-License-Identifier: Apache-2.0
"""Checks on the Python side of the native attention ABI. No driver needed."""

from dataclasses import replace
import ctypes
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from aigpu_serve import Cache, Geometry, InvalidModel, InvalidRequest, Policy, ResourceLimit, StateError
from aigpu_serve.native_attention import NativeAttention, NativePlan, Staging


class NativeLayoutTests(unittest.TestCase):
    def prepare(self, dtype="f32"):
        cache = Cache(Geometry(1, 2, 4, 3, 4, dtype), 4, vocab=56, context=16)
        self.addCleanup(cache.close)
        cache.create("other")
        cache.create("current")

        def append(name, n, start):
            keys = (np.arange(n * 8).reshape(n, 2, 4) + start).astype(np.float32)
            values = (np.arange(n * 6).reshape(n, 2, 3) - start - 1).astype(np.float32)
            with cache.begin({name: [2] * n}) as tx:
                tx.write(name, 0, keys, values)

        append("other", 8, 1234)
        append("current", 8, 10)
        cache.release("other")
        append("current", 2, 80)
        view = cache.view("current")
        self.assertEqual([page.slot for page in view.table(0)], [2, 3, 0])
        return cache, view

    def check_staging(self, dtype, queries, window):
        cache, view = self.prepare(dtype)
        policy = Policy(window=window, softcap=9)
        plan = NativePlan.build(view, queries, 6, policy, partitions=50)
        first = max(0, 10 - queries + 1 - window) if window else 0
        self.assertEqual((plan.keys, plan.first_offset), (10 - first, first % 4))
        self.assertEqual(plan.partitions, 10 - first)
        self.assertEqual(plan.query_shape, (queries, 6, 4))
        self.assertEqual(plan.output_shape, (queries, 6, 3))
        self.assertEqual(plan.scale, .5)
        self.assertEqual(plan.abi().cap, 9.)
        self.assertEqual(ctypes.sizeof(plan.abi()), 13 * 4)
        self.assertEqual(plan.transfer_bytes, (sum(plan.elements) + plan.page_count) * 4)
        staging = Staging.gather(view, 0, plan)
        self.assertEqual(staging.pages.dtype, np.uint32)
        self.assertEqual(staging.pages.tolist(), list(range(1, plan.page_count)) + [0])
        expected = view.materialize(0, start=first)
        for array, values in ((staging.keys, expected.keys), (staging.values, expected.values)):
            self.assertTrue(array.flags.c_contiguous and array.flags.aligned)
            self.assertEqual(array.dtype, np.float32)
            dense = array[staging.pages].reshape((-1,) + array.shape[2:])
            visible = slice(plan.first_offset, plan.first_offset + plan.keys)
            np.testing.assert_array_equal(dense[visible], values)
            self.assertFalse(np.any(dense[:visible.start]))
            self.assertFalse(np.any(dense[visible.stop:]))
        cache.release("current")
        with self.assertRaises(StateError):
            Staging.gather(view, 0, plan)

    def test_sparse_remap(self):
        for dtype in ("f32", "f16", "bf16", "i8"):
            for queries in (1, 2, 4, 8, 10):
                for window in (None, 1, 2, 4, 5, 7, 9):
                    with self.subTest(dtype=dtype, queries=queries, window=window):
                        self.check_staging(dtype, queries, window)

    def test_unsupported(self):
        _, view = self.prepare()
        for policy in (None, Policy(causal=False), Policy(window=2, sink=1), Policy(slopes=(1.,) * 6)):
            with self.assertRaises(InvalidRequest):
                NativePlan.build(view, 1, 6, policy, 3)
        for queries, heads, parts in ((1, 3, 4), (0, 2, 5), (11, 2, 1), (2, 4, 0), (1, 4, True)):
            with self.assertRaises(InvalidRequest):
                NativePlan.build(view, queries, heads, Policy(), parts)

    def test_field_checks(self):
        _, view = self.prepare()
        plan = NativePlan.build(view, 2, 4, Policy(), 3)
        for name, value in (("keys", 1), ("heads", 3), ("page_count", 2), ("page_size", 0),
                            ("scale", 1e-80), ("scale", float("nan")), ("scale", True),
                            ("cap", float("inf")), ("cap", -1), ("cap", 1e-80), ("window", 1 << 35),
                            ("first_offset", 4), ("partitions", 11)):
            with self.assertRaises(InvalidRequest):
                replace(plan, **{name: value})
        with self.assertRaises(ResourceLimit):
            replace(plan, heads=1 << 31)

    def test_artifact_validation_releases_lock(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "not_a_shared_library"
            path.write_bytes(b"invalid")
            for library in (tmp, path, path, path.parent / "absent"):
                with self.assertRaises(InvalidModel):
                    NativeAttention(library, path)
            with self.assertRaises(InvalidRequest):
                NativeAttention(path, path, max_blocks=0)
