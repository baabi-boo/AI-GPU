# SPDX-License-Identifier: Apache-2.0
"""Check packed owner results against exact Python rational reductions."""

from concurrent.futures import ThreadPoolExecutor
import copy
from dataclasses import replace
from fractions import Fraction
import gc
import math
import os
from pathlib import Path
import pickle
import unittest
import weakref

import numpy as np

from aigpu_ccl import CollectiveError, Status
from aigpu_ccl.owner import Engine, Limits, Progress, Scan, Shape


LIBRARY = Path(os.environ["AIGPU_OWNER_LIBRARY"])
IMAGE = os.environ.get("AIGPU_OWNER_IMAGE")
BASE = Shape(9, 3, 5, 4, 3, 2, 2)


def dot(left, right):
    return float(sum(Fraction(float(a)) * Fraction(float(b))
                     for a, b in zip(left, right, strict=True)))


def score(metric, left, right):
    value = dot(left, right)
    if metric == "dot":
        return value
    scale = math.sqrt(dot(left, left)) * math.sqrt(dot(right, right))
    if not scale:
        return 0.0
    return min(max(value / scale, -1.0), 1.0)


def reference(shape, table, vectors, offsets, excluded):
    padding = shape.padding
    active = sum(shape.first + i != padding for i in range(shape.owned))
    capacity = min(shape.k, active)
    scores = np.full((shape.queries, capacity), -math.inf)
    ids = np.full(scores.shape, -1, dtype=np.int64)
    considered = 0
    for i, query in enumerate(vectors):
        omitted = set(excluded[offsets[i]:offsets[i + 1]])
        options = []
        for j, row in enumerate(table, shape.first):
            if j != padding and j not in omitted:
                options.append((-score(shape.metric, row, query), j))
        considered += len(options)
        for j, (value, row) in enumerate(sorted(options)[:capacity]):
            scores[i, j] = -value
            ids[i, j] = row
    return ids, scores, considered


def values(rng, rows, width):
    # Arbitrary finite bit patterns with forced zero/tied/smallest
    # subnormal rows, including values outside normal training ranges.
    data = rng.integers(0, 1 << 32, (rows, width), dtype=np.uint32)
    array = data.view(np.float32)
    data[~np.isfinite(array)] = 1
    if len(array):
        data[0] = 0x80000000
    if len(array) > 3:
        data[2] = data[1]
        data[3] = 1
    return array


def filters(rng, shape):
    offsets = [0]
    excluded = []
    for i in range(shape.queries):
        for row in range(shape.rows):
            if row != shape.padding and (i == 2 or rng.integers(4) == 0):
                excluded.append(row)
        offsets.append(len(excluded))
    return np.array(offsets, np.uint64), np.array(excluded, np.uint32)


class Oracle(unittest.TestCase):
    def compare(self, engine, shape, rng):
        data = values(rng, shape.owned, shape.width)
        vectors = values(rng, shape.queries, shape.width)
        offsets, excluded = filters(rng, shape)
        shape = replace(shape, exclusions=len(excluded))
        ids, scores, count = reference(shape, data, vectors, offsets, excluded)
        plan = engine.estimate(shape)
        self.assertEqual(plan.pairs, ids.size)
        cursor = shape.first
        pushes = 0
        with engine.begin(shape, vectors, offsets=offsets, exclusions=excluded) as scan:
            self.assertEqual(scan.plan, plan)
            self.assertEqual(scan.shape, shape)
            offsets.fill(0)
            excluded.fill(0)
            vectors.fill(np.nan)
            while cursor < shape.first + plan.scan_rows:
                stop = min(shape.first + shape.owned, cursor + shape.tile)
                self.assertEqual(scan.inspect(), Progress(cursor, shape.first + shape.owned - cursor,
                                                          pushes, False))
                block = data[cursor - shape.first:stop - shape.first]
                scan.push(cursor, block)
                block.fill(np.nan)
                cursor = stop
                pushes += 1
            self.assertEqual(scan.inspect().remaining, 0)
            result = scan.finish()
            self.assertTrue(scan.closed)
        np.testing.assert_array_equal(result.rows, ids)
        np.testing.assert_array_equal(result.scores.view(np.uint64), scores.view(np.uint64))
        info = result.receipt
        self.assertEqual(info.backend, engine.backend)
        self.assertEqual(info.selected, np.count_nonzero(ids >= 0))
        self.assertEqual(info.sentinels, np.count_nonzero(ids < 0))
        self.assertEqual(info.considered, count)
        self.assertEqual(info.filtered, shape.owned * shape.queries - count)
        self.assertEqual(info.products, count * shape.width)
        norms = (count + shape.queries) * shape.width if shape.metric == "cosine" and plan.pairs else 0
        self.assertEqual(info.norm_products, norms)
        self.assertEqual(info.upload_bytes, plan.upload_bytes)
        self.assertEqual(info.download_bytes, plan.download_bytes)
        self.assertEqual(info.pushes, pushes)
        self.assertEqual(info.launches, pushes if engine.backend == "simx" else 0)
        self.assertGreaterEqual(info.execution_ns, 0)
        return info

    def test_integer_and_cosine_oracle(self):
        rng = np.random.default_rng(53)
        with Engine.host(LIBRARY) as engine:
            for metric in ("dot", "cosine"):
                for width in (1, 2, 3, 5, 8, 19, 57):
                    for k in (1, 5, 12):
                        with self.subTest(metric=metric, width=width, k=k):
                            shape = Shape(17, 2, 11, width, 6, k, width % 6 + 1, metric, 7)
                            self.compare(engine, shape, rng)

    def test_empty_owners(self):
        rng = np.random.default_rng(4321)
        with Engine.host(LIBRARY) as engine:
            for shape in (replace(BASE, owned=0, first=9), replace(BASE, queries=0),
                          replace(BASE, padding=3, owned=1, metric="cosine")):
                with self.subTest(shape=shape):
                    plan = engine.estimate(shape)
                    self.assertEqual(plan.host_bytes, 0)
                    self.assertEqual(plan.maximum_tile, 0)
                    self.assertEqual(plan.minimum_pushes, 0)
                    self.compare(engine, shape, rng)

    def test_cancel_and_retry(self):
        with Engine.host(LIBRARY) as engine:
            values = np.ones((3, 4), np.float32)
            with engine.begin(BASE, values) as first:
                first.push(3, values[:2])
                for attempt in (lambda: first.push(3, values[:1]), first.finish,
                                lambda: engine.begin(BASE, values)):
                    with self.assertRaises(CollectiveError) as exc:
                        attempt()
                    self.assertEqual(exc.exception.status, Status.INVALID_ORDER)
                with self.assertRaises(CollectiveError) as exc:
                    first.push(5, np.full((2, 4), np.inf, np.float32))
                self.assertEqual(exc.exception.status, Status.NON_FINITE)
                self.assertEqual(first.inspect(), Progress(5, 3, 1, False))
            self.assertTrue(first.closed)
            with self.assertRaises(CollectiveError):
                first.inspect()
            with engine.begin(BASE, values) as second:
                first.close()
                self.assertEqual(second.inspect().remaining, 5)
                second.push(3, values[:2])
                engine.close()
                self.assertTrue(second.closed)
                with self.assertRaises(CollectiveError):
                    second.push(5, values[:2])
        with self.assertRaises(CollectiveError):
            engine.estimate(BASE)

    def test_unique_owners_and_cleanup(self):
        self.assertRaises(TypeError, Engine)
        self.assertRaises(TypeError, Scan)
        values = np.ones((3, 4), np.float32)
        with Engine.host(LIBRARY) as engine:
            scan = engine.begin(BASE, values)
            for obj in (engine, scan):
                for action in (copy.copy, copy.deepcopy, pickle.dumps):
                    with self.assertRaises(TypeError):
                        action(obj)
            del obj
            ref = weakref.ref(scan)
            del scan
            gc.collect()
            self.assertIsNone(ref())
            with engine.begin(BASE, values) as scan:
                self.assertFalse(scan.closed)

    def test_reject_forked_engine(self):
        with Engine.host(LIBRARY) as engine:
            pid = os.fork()
            if pid == 0:
                try:
                    engine.estimate(BASE)
                except RuntimeError:
                    os._exit(0 if engine.closed else 2)
                except BaseException:
                    os._exit(3)
                os._exit(1)
            self.assertEqual(os.waitpid(pid, 0)[1], 0)
            self.assertEqual(engine.estimate(BASE).capacity, 2)

    def test_invalid_shapes_and_paths(self):
        for kwargs in (dict(rows=True), dict(owned=7), dict(k=0), dict(padding=9),
                       dict(metric="l2"), dict(exclusions=28), dict(width=1 << 32)):
            with self.subTest(kwargs=kwargs), self.assertRaises((TypeError, ValueError)):
                replace(BASE, **kwargs)
        with self.assertRaises(ValueError):
            Engine.host(LIBRARY, limits=Limits())
        with self.assertRaises(TypeError):
            Engine.host(None)
        with self.assertRaises(ValueError):
            Engine.host(LIBRARY.parent)
        with self.assertRaises(FileNotFoundError):
            Engine.simx(LIBRARY, LIBRARY.parent / "missing-owner-file.vxbin")
        if not IMAGE:
            with self.assertRaises(CollectiveError) as exc:
                Engine.simx(LIBRARY, Path(__file__))
            self.assertEqual(exc.exception.status, Status.UNSUPPORTED)

    def test_product_and_host_limits(self):
        limits = Limits(products=59, device_bytes=0)
        with Engine.host(LIBRARY, limits=limits) as engine:
            with self.assertRaises(CollectiveError) as exc:
                engine.estimate(BASE)
            self.assertEqual(exc.exception.status, Status.RESOURCE_LIMIT)
        with Engine.host(LIBRARY) as engine:
            budget = engine.estimate(BASE).host_bytes
        with Engine.host(LIBRARY, limits=Limits(host_bytes=budget, device_bytes=0)) as engine:
            self.assertEqual(engine.estimate(BASE).host_bytes, budget)
            with self.assertRaises(CollectiveError):
                engine.estimate(replace(BASE, exclusions=1))

    def test_reject_arrays(self):
        vectors = np.ones((BASE.queries, BASE.width), "f4")
        offsets = np.array([0, 1, 3, 3], "u8")
        rows = np.array([3, 0, 8], "u4")
        shape = replace(BASE, exclusions=3, padding=5)
        with Engine.host(LIBRARY) as engine:
            for wrong in (vectors[::-1], vectors.astype("f8"), vectors[:, :1], vectors.T,
                          vectors.tolist(), vectors.astype(">f4"), vectors.view(np.int32)):
                with self.assertRaises((ValueError, TypeError)):
                    engine.begin(BASE, wrong)
            with self.assertRaises(TypeError):
                engine.begin(shape, vectors, offsets=offsets.view("i8"), exclusions=rows)
            with self.assertRaises(TypeError):
                engine.begin(shape, vectors)
            with self.assertRaises(ValueError):
                engine.begin(shape, vectors, offsets=offsets, exclusions=rows[::-1])
            for bad_offsets, bad_rows in (([0, 2, 1, 3], rows), ([0, 1, 3, 4], rows),
                                           ([0, 1, 2**64 - 1, 3], rows),
                                           (offsets, [9, 0, 8]), (offsets, [3, 1, 1]),
                                           (offsets, [5, 0, 8]), (offsets, [3, 4, 3])):
                with self.assertRaises(CollectiveError) as exc:
                    engine.begin(shape, vectors, offsets=np.asarray(bad_offsets, "u8"),
                                 exclusions=np.asarray(bad_rows, "u4"))
                self.assertEqual(exc.exception.status, Status.INVALID_ARGUMENT)
            with engine.begin(shape, vectors, offsets=offsets, exclusions=rows) as scan:
                for wrong in (vectors, vectors[:0], vectors[0], vectors[:1, :2], vectors[::-1]):
                    with self.assertRaises(ValueError):
                        scan.push(3, wrong)
                self.assertEqual(scan.inspect().next, 3)

    def test_concurrent_finish(self):
        values = np.ones((3, 4), np.float32)
        with Engine.host(LIBRARY) as engine, engine.begin(BASE, values) as scan:
            scan.push(3, values[:1])
            scan.push(4, values[:2])
            scan.push(6, values[:2])

            def collect(_):
                try:
                    return scan.finish()
                except CollectiveError as exc:
                    self.assertEqual(exc.status, Status.INVALID_HANDLE)
                    return None

            with ThreadPoolExecutor(4) as pool:
                done = [item for item in pool.map(collect, range(30)) if item is not None]
            self.assertEqual(len(done), 1)
            np.testing.assert_array_equal(done[0].rows, [[3, 4]] * 3)

    @unittest.skipUnless(IMAGE, "explicit SimX image required")
    def test_simx(self):
        rng = np.random.default_rng(901)
        with Engine.simx(LIBRARY, IMAGE, block_threads=4) as engine:
            self.assertEqual(engine.image, Path(IMAGE).resolve())
            self.assertEqual(engine.block_threads, 4)
            self.assertEqual(engine.library, LIBRARY.resolve())
            with self.assertRaises(CollectiveError) as exc:
                Engine.simx(LIBRARY, IMAGE)
            self.assertEqual(exc.exception.status, Status.INVALID_ORDER)
            for metric in ("dot", "cosine"):
                shape = Shape(19, 2, 9, 5, 5, 4, 5, metric, 6)
                info = self.compare(engine, shape, rng)
                self.assertEqual(info.issued_threads, 16)
                self.assertEqual(info.launches, 2)
                self.assertGreater(info.download_bytes, 0)
                self.assertGreater(info.upload_bytes, 0)


if __name__ == "__main__":
    unittest.main()
