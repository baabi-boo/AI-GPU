# SPDX-License-Identifier: Apache-2.0
"""Compact owner scans compared with rational products and exact admission charges."""

from dataclasses import replace
import os
import unittest

import numpy as np

from aigpu_ccl import CollectiveError, Status, owner

from oracle import IMAGE, LIBRARY, filters, reference


LEGACY = os.environ.get("AIGPU_OWNER_V1_LIBRARY")
OLD_IMAGE = os.environ.get("AIGPU_OWNER_V1_IMAGE")
BASE = owner.Shape(15, 2, 10, 13, 5, 4, 4, "cosine", 7)
TYPES = (np.float32, np.float16, np.uint16, np.int8)
if os.environ.get("AIGPU_TEST_ML_DTYPES") == "1":
    import ml_dtypes as ml

    TYPES += (ml.bfloat16, ml.float8_e4m3fn, ml.float8_e5m2)


def generate(rng, rows, width, dtype):
    raw = rng.bytes(rows * width * np.dtype(dtype).itemsize)
    values = np.frombuffer(raw, dtype=dtype).reshape(rows, width).copy()
    if dtype is np.uint16:
        values[(values & 0x7f80) == 0x7f80] = 1
    elif dtype is not np.int8:
        values[~np.isfinite(values)] = 0
    values[0].fill(0)
    values[2] = values[1]
    if dtype is np.uint16:
        reference_values = (values.astype(np.uint32) << 16).view(np.float32)
    else:
        reference_values = values.astype(np.float32)
    return values, reference_values


class Typed(unittest.TestCase):
    def compare(self, engine, shape, rng, left, right):
        query, a = generate(rng, shape.queries, shape.width, left)
        tile, b = generate(rng, shape.owned, shape.width, right)
        encoding = owner.Encoding.from_dtypes(left, right)
        offsets, excluded = filters(rng, shape)
        shape = replace(shape, encoding=encoding, exclusions=len(excluded))
        ids, scores, considered = reference(shape, b, a, offsets, excluded)
        self.assertTrue(engine.typed)
        self.assertEqual(query.itemsize, encoding.query_bytes)
        self.assertEqual(tile.itemsize, encoding.table_bytes)
        self.assertEqual(encoding.compact, left is not np.float32 or right is not np.float32)
        plan = engine.estimate(shape)
        shared = (query.nbytes, excluded.nbytes, shape.queries * 40, ids.nbytes + scores.nbytes)
        checks = 4 * ids.shape[1]
        if engine.backend == "simx":
            peak = tile[:shape.tile].nbytes
            expected = (sum(shared) + 8 * shape.queries + max(checks, peak, *shared),
                        sum(shared) + peak, sum(shared[:3]) + tile.nbytes, sum(shared[2:]))
        else:
            expected = (sum(shared) + 8 * shape.queries + checks, 0, 0, 0)
        self.assertEqual((plan.host_bytes, plan.device_bytes, plan.upload_bytes, plan.download_bytes),
                         expected)
        with engine.begin(shape, query, offsets=offsets, exclusions=excluded) as scan:
            self.assertEqual(scan.plan, plan)
            query.fill(0)
            for first in range(0, shape.owned, shape.tile):
                scan.push(shape.first + first, tile[first:first + shape.tile])
                tile[first:first + shape.tile].fill(0)
            result = scan.finish()
        np.testing.assert_array_equal(result.rows, ids)
        np.testing.assert_array_equal(result.scores.view(np.uint64), scores.view(np.uint64))
        self.assertEqual(result.receipt.considered, considered)
        self.assertEqual(result.receipt.upload_bytes, plan.upload_bytes)
        self.assertEqual(result.receipt.download_bytes, plan.download_bytes)
        return result.receipt.launches

    def test_all_combinations(self):
        rng = np.random.default_rng(3107)
        with owner.Engine.host(LIBRARY) as engine:
            for left in TYPES:
                for right in TYPES:
                    for metric in ("dot", "cosine"):
                        with self.subTest(left=left, right=right, metric=metric):
                            shape = replace(BASE, metric=metric)
                            self.assertEqual(self.compare(engine, shape, rng, left, right), 0)

    def test_wrong_format_and_nonfinite(self):
        with self.assertRaises(ValueError):
            owner.Encoding("float32", "u8")
        with self.assertRaises(TypeError):
            owner.Encoding.from_dtypes("u1", "i1")
        with self.assertRaises(TypeError):
            replace(BASE, encoding=("f16", "bf16"))
        with owner.Engine.host(LIBRARY) as engine:
            shape = owner.Shape(1, 0, 1, 1, 1, 1, 1, encoding=owner.Encoding("bf16", "f16"))
            half = np.array([[1]], np.float16)
            query = np.array([[0xff80]], np.uint16)
            with self.assertRaises(TypeError):
                engine.begin(shape, half)
            with self.assertRaises(CollectiveError) as issue:
                engine.begin(shape, query)
            self.assertEqual(issue.exception.status, Status.NON_FINITE)
            query[0, 0] = 0xbf00
            with engine.begin(shape, query) as scan:
                with self.assertRaises(TypeError):
                    scan.push(0, query)
                with self.assertRaises(CollectiveError) as issue:
                    scan.push(0, np.array([[np.nan]], np.float16))
                self.assertEqual(issue.exception.status, Status.NON_FINITE)
                self.assertEqual(scan.inspect(), owner.Progress(0, 1, 0, False))
                scan.push(0, half)
                self.assertEqual(scan.finish().scores.item(), -.5)

    def test_savings_admit_smaller_buffers(self):
        encoding = owner.Encoding("i8", "f16")
        shape = replace(BASE, encoding=encoding)
        with owner.Engine.host(LIBRARY) as engine:
            narrow = engine.estimate(shape)
            wide = engine.estimate(BASE)
            self.assertEqual(wide.host_bytes - narrow.host_bytes, BASE.width * BASE.queries * 3)
        with owner.Engine.host(LIBRARY, limits=owner.Limits(narrow.host_bytes, 0)) as engine:
            self.assertEqual(engine.estimate(shape), narrow)
            with self.assertRaises(CollectiveError) as issue:
                engine.estimate(BASE)
            self.assertEqual(issue.exception.status, Status.RESOURCE_LIMIT)

    def test_empty(self):
        with owner.Engine.host(LIBRARY) as engine:
            shape = replace(BASE, queries=0, encoding=owner.Encoding("bf16", "e4m3fn"))
            query = np.empty((0, BASE.width), np.uint16)
            with engine.begin(shape, query) as scan:
                self.assertFalse(scan.plan.host_bytes)
                self.assertEqual(scan.finish().entries.shape, (0, BASE.k))
            shape = replace(shape, owned=0, queries=3)
            query = np.zeros((3, BASE.width), np.uint16)
            with engine.begin(shape, query) as scan:
                self.assertEqual(scan.finish().entries.shape, (3, 0))

    @unittest.skipUnless(IMAGE, "select a SimX image")
    def test_mixed_rv64(self):
        count = 0
        rng = np.random.default_rng(3108)
        with owner.Engine.simx(LIBRARY, IMAGE, block_threads=4) as engine:
            for i, left in enumerate(TYPES):
                right = TYPES[(i + 1) % len(TYPES)]
                with self.subTest(left=left, right=right):
                    count += self.compare(engine, BASE, rng, left, right)
        self.assertEqual(count, len(TYPES) * 3)
        print(f"Owner mixed SimX cosine checks passed for {count} launches")

    @unittest.skipUnless(LEGACY, "supply an original FP32 owner library")
    def test_load_old_host(self):
        with owner.Engine.host(LEGACY) as engine:
            self.assertFalse(engine.typed)
            old = owner.Shape(1, 0, 1, 1, 1, 1, 1)
            values = np.ones((1, 1), np.float32)
            with engine.begin(old, values) as scan:
                scan.push(0, values)
                self.assertEqual(scan.finish().scores.item(), 1.)
            new = replace(old, encoding=owner.Encoding(table="f16"))
            for attempt in (lambda: engine.estimate(new), lambda: engine.begin(new, values)):
                with self.assertRaises(CollectiveError) as issue:
                    attempt()
                self.assertEqual(issue.exception.status, Status.UNSUPPORTED)

    @unittest.skipUnless(IMAGE and OLD_IMAGE, "supply an original FP32 image")
    def test_old_image(self):
        with owner.Engine.simx(LIBRARY, OLD_IMAGE) as engine:
            values = np.ones((1, 1), np.float32)
            shape = owner.Shape(1, 0, 1, 1, 1, 1, 1)
            new = replace(shape, encoding=owner.Encoding(table="f16"))
            with engine.begin(new, values) as scan:
                scan.push(0, values.astype(np.float16))
                with self.assertRaises(CollectiveError) as issue:
                    scan.finish()
                self.assertEqual(issue.exception.status, Status.CORRUPT_MESSAGE)
                self.assertTrue(scan.inspect().aborted)
            with engine.begin(shape, values) as scan:
                scan.push(0, values)
                self.assertEqual(scan.finish().scores.item(), 1.)


if __name__ == "__main__":
    unittest.main(verbosity=2)
